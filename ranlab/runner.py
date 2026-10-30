from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from datetime import datetime, timezone
import fcntl
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import threading
import time
import uuid
from statistics import median

from .config import (ROOT, VENDOR, REVISION, E2_REVISION, FLEXRIC_REVISION,
                     E2_CONTROL_REVISION, load_config)
from .deployment import (CORE, SERVICES, dump_json, render, sha256,
                         ue_service_names, traffic_service_name,
                         ul_receiver_address, ul_receiver_service_names,
                         RFSIM_CONTROLLER_IMAGE, GNB_CONTROLLER_IMAGE,
                         E2_GNB_IMAGE, FLEXRIC_IMAGE, e2_patch_fingerprints)
from .doctor import doctor
from .metrics import build_v2_records, parse_metrics, ue_rnti_mapping
from .dataset import active_config_snapshot, summarize_trial
from .e2_kpm import (latest_completed_action_chunk, latest_indication_ue_count, parse_flexric_log,
                     parse_neural_control_log, parse_rc_control_log)

STATE = ROOT / ".ranlab"
UL_MAX_CONCURRENT_FLOWS = 2


class TrialError(RuntimeError):
    pass


def validate_e2_image_labels(gnb_labels, ric_labels, patch_digests):
    """Reject stale images before starting an E2 experiment."""
    expected_gnb = {"org.ranlab.oai.revision": E2_REVISION,
                    "org.ranlab.e2.control.revision": E2_CONTROL_REVISION,
                    "org.ranlab.e2ap.version": "E2AP_V3", "org.ranlab.kpm.version": "KPM_V3_00",
                    "org.ranlab.e2.patch.digest": patch_digests["oai"]}
    expected_ric = {"org.ranlab.flexric.revision": FLEXRIC_REVISION,
                    "org.ranlab.e2.control.revision": E2_CONTROL_REVISION,
                    "org.ranlab.e2.patch.digest": patch_digests["flexric"]}
    if any(gnb_labels.get(key) != value for key, value in expected_gnb.items()) or any(
            ric_labels.get(key) != value for key, value in expected_ric.items()):
        raise TrialError("E2 images do not match pinned revisions, service-model versions, and current patch digests; run scripts/build-e2-images.sh")


def offered_rate_mbps(control, ue_index):
    """Return the static offered rate for a one-based logical UE index."""
    per_ue = control.get("per_ue_offered_rate_mbps")
    return control["offered_rate_mbps"] if per_ue is None else per_ue[ue_index - 1]


def configuration_for_action(config, action):
    """Return the effective configuration after an acknowledged MAC snapshot."""
    effective = deepcopy(config)
    effective.setdefault("link_adaptation", {})
    for direction in ("dl", "ul"):
        effective["mcs"][f"{direction}_max"] = action[f"{direction}_max_mcs"]
        effective["link_adaptation"][f"{direction}_mcs_max"] = action[f"{direction}_max_mcs"]
        effective["harq"][f"{direction}_max_rounds"] = action[f"{direction}_harq_round_max"]
    effective["scheduler"]["min_grant_prb"] = action["min_grant_prb"]
    return effective


def apply_rfsim_impairment(rt, ue_name, effective_channel):
    """Apply one acknowledged RFsim epoch to a custom UE image.

    The model name is fixed by the renderer. Numeric values originate in the
    validated profile and are formatted here rather than passed through a
    shell from user input. The RFsim patch prints the marker only after its
    queued command has found and changed the connected channel model.
    """
    path_loss = float(effective_channel["path_loss_db"])
    noise = float(effective_channel["noise_power_db"])
    marker = (f"RFSIM_IMPAIRMENT_APPLIED model=rfsimu_channel_enB0 "
              f"path_loss_dB={path_loss:.3f} noise_power_dBFS={noise:.3f}")
    command = ("exec 3<>/dev/tcp/127.0.0.1/9090; "
               f"printf 'rfsimu setimpairment rfsimu_channel_enB0 {path_loss:.6f} {noise:.6f}\\n' >&3; "
               "sleep 1")
    reply = rt.execute(ue_name, "bash", "-lc", command, check=False)
    log = rt.logs(ue_name)
    if reply.returncode or marker not in log:
        raise TrialError(f"RFsim controller did not acknowledge {ue_name}: "
                         f"exit={reply.returncode}; marker={marker!r}; stderr={reply.stderr[-1000:]}")
    return marker


def schedule_channel_profile(rt, ue_names, config, project, phase, phase_start, events, lock,
                             cancel_event=None):
    """Run one phase-relative RFsim profile and record only acknowledged epochs."""
    points = [point for point in config["channel"]["profile"] if point["phase"] == phase]
    failures = []
    for point in points:
        target = phase_start + point["at_seconds"]
        delay = max(0.0, target - time.time())
        if cancel_event is not None:
            if cancel_event.wait(delay):
                return
        else:
            time.sleep(delay)
        requested_at = time.time()
        with ThreadPoolExecutor(max_workers=len(ue_names), thread_name_prefix="rfsim-impairment") as pool:
            futures = {pool.submit(apply_rfsim_impairment, rt, name, point["effective_channel"]): name
                       for name in ue_names}
            acknowledgements = {}
            for future in as_completed(futures):
                name = futures[future]
                try:
                    acknowledgements[name] = future.result()
                except (OSError, TrialError, subprocess.SubprocessError) as exc:
                    failures.append(f"{name}: {exc}")
        applied_at = time.time()
        if failures:
            break
        with lock:
            events.append({"schema_version": 1, "record_type": "channel_impairment_applied",
                           "trial_id": project, "phase": phase,
                           "requested_phase_time_s": point["at_seconds"],
                           "requested_at": requested_at, "applied_at": applied_at,
                           "actual_phase_time_s": applied_at - phase_start,
                           "controller": "rfsim_telnet", "model": "rfsimu_channel_enB0",
                           "effective_channel": point["effective_channel"],
                           "ue_services": sorted(acknowledgements)})
    if failures:
        raise TrialError("RFsim channel profile failed: " + "; ".join(failures))


def traffic_workers(direction, ue_count):
    """Return the number of simultaneous per-UE traffic flows for a phase.

    Each flow has a dedicated iperf3 server port.  The six-UE RFsim host can
    sustain two simultaneous UL flows, but loses the iperf control sessions
    when all six run at once.  Bound UL to that validated parallelism while
    retaining concurrent UL windows and receiver-side accounting.
    """
    if direction not in ("dl", "ul"):
        raise ValueError(f"Unknown traffic direction: {direction}")
    if ue_count < 1:
        raise ValueError("ue_count must be positive")
    return ue_count if direction == "dl" else min(UL_MAX_CONCURRENT_FLOWS, ue_count)


@contextmanager
def exclusive():
    STATE.mkdir(exist_ok=True)
    with (STATE / "lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise TrialError("Another ranlab command is active") from exc
        yield


class Runtime:
    def __init__(self, directory, project, config):
        self.directory = Path(directory)
        self.project = project
        self.config = config
        self.prefix = ["docker", "compose", "-p", project, "-f", str(self.directory / "compose.yaml")]

    def call(self, args, *, timeout=None, check=True):
        start = time.time()
        timeout = timeout or self.config["timeouts"]["command_seconds"]
        try:
            result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            stdout = exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            stderr = exc.stderr.decode(errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            detail = "\n".join(part for part in (stderr[-2000:], stdout[-1000:]) if part)
            suffix = f"\n{detail}" if detail else ""
            raise TrialError(f"Command timed out after {timeout}s: {' '.join(args)}{suffix}") from exc
        with (self.directory / "commands.jsonl").open("a") as stream:
            stream.write(json.dumps({"started": start, "elapsed": time.time() - start, "argv": args,
                                     "returncode": result.returncode, "stderr": result.stderr[-8000:]}) + "\n")
        if check and result.returncode:
            raise TrialError(f"Command failed ({result.returncode}): {' '.join(args)}\n{result.stderr[-4000:]}\n{result.stdout[-2000:]}")
        return result

    def compose(self, *args, **kwargs):
        return self.call(self.prefix + list(args), **kwargs)

    def execute(self, service, *args, **kwargs):
        return self.compose("exec", "-T", service, *args, **kwargs)

    def logs(self, service):
        return self.compose("logs", "--no-color", "--no-log-prefix", "--timestamps", service).stdout

    def assert_running(self, services):
        raw = self.compose("ps", "-a", "--format", "json").stdout.strip()
        # Compose releases emit either an array or newline-delimited objects.
        rows = json.loads(raw) if raw.startswith("[") else [json.loads(line) for line in raw.splitlines() if line]
        by_service = {row["Service"]: row for row in rows}
        for service in services:
            state = by_service.get(service, {})
            if state.get("State") != "running":
                tail = self.logs(service)[-5000:]
                raise TrialError(f"{service} is {state.get('State', 'missing')} "
                                 f"(exit {state.get('ExitCode', 'unknown')}); recent log:\n{tail}")

    def wait(self, description, probe, services=(), progress=None):
        deadline = time.monotonic() + self.config["timeouts"]["startup_seconds"]
        last = None
        last_progress = time.monotonic()
        previous = object()
        while time.monotonic() < deadline:
            if services:
                self.assert_running(services)
            last = probe()
            if last:
                return last
            if progress is not None:
                current = progress()
                if current != previous:
                    previous = current
                    last_progress = time.monotonic()
                elif time.monotonic() - last_progress >= self.config["timeouts"]["progress_seconds"]:
                    raise TrialError(f"No progress waiting for {description} for "
                                     f"{self.config['timeouts']['progress_seconds']}s; last result: {last}")
            time.sleep(2)
        raise TrialError(f"Timed out waiting for {description}; last result: {last}")

    def up(self, *services):
        seconds = self.config["timeouts"]["startup_seconds"]
        self.compose("up", "-d", "--wait", "--wait-timeout", str(seconds), *services, timeout=seconds + 30)

    def cleanup(self):
        self.compose("down", "--volumes", "--remove-orphans", "--timeout", "15", timeout=120)


def traffic_summary(raw):
    data = json.loads(raw)
    if data.get("error"):
        raise TrialError(f"iperf3: {data['error']}")
    end = data.get("end", {})
    server = data.get("server_output_json", {})
    if not isinstance(server, dict):
        server = {}
    received = end.get("sum_received")
    if received is None:
        # Older iperf3 exposes UDP receiver results under sum or streams[].udp.
        choices = [end.get("sum", {})] + [s.get("udp", {}) for s in end.get("streams", [])]
        # In 3.9, an UL client's sum is marked sender=true. Request JSON on
        # the server too and use its explicit receiver result, never sender bytes.
        server_end = server.get("end", {})
        choices += [server_end.get("sum_received", {}), server_end.get("sum", {})]
        choices += [s.get("udp", {}) for s in server_end.get("streams", [])]
        received = next((s for s in choices if s.get("sender") is False), None)
    mode = "end_summary"
    if not received or received.get("bytes", 0) <= 0:
        # This pinned 3.9 image emits zero bytes in the server's UDP end.sum,
        # despite nonzero receiver interval counters (verified by loopback).
        # Aggregate those explicit receiver intervals, including the final partial
        # interval. Do not infer delivered bytes from the client's sender summary.
        intervals = [i["sum"] for i in server.get("intervals", [])
                     if i.get("sum", {}).get("sender") is False and not i["sum"].get("omitted", False)]
        count = sum(i.get("bytes", 0) for i in intervals)
        seconds = sum(i.get("seconds", 0) for i in intervals)
        if count <= 0 or seconds <= 0:
            raise TrialError("iperf3 did not report positive receiver bytes")
        received = {**(received or {}), "bytes": count, "seconds": seconds, "bits_per_second": count * 8 / seconds}
        mode = "server_receiver_intervals"
    return {"receiver_bytes": received["bytes"], "receiver_bps": received.get("bits_per_second"),
            "lost_percent": received.get("lost_percent"), "jitter_ms": received.get("jitter_ms"),
            "source": "iperf3_receiver", "aggregation": mode,
            "receiver_duration_seconds": received.get("seconds")}


def attach_server_output(client_raw, server_raw):
    """Attach a one-shot iperf server JSON report to its client JSON report.

    Fetching a long server report through iperf3's ``--get-server-output``
    control connection closes concurrent six-UE UL measurements on the pinned
    image.  The per-receiver server logfile contains the same receiver-side
    report without using that shared control path.
    """
    client = json.loads(client_raw)
    client["server_output_json"] = json.loads(server_raw)
    return json.dumps(client)


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _percentile(values, percentile):
    values = sorted(values)
    if not values:
        return None
    index = (len(values) - 1) * percentile
    low, high = int(index), min(int(index) + 1, len(values) - 1)
    return values[low] + (values[high] - values[low]) * (index - low)


def _metric(value, reason=None):
    return {"value": value, "available": value is not None,
            "reason": None if value is not None else (reason or "source_unavailable")}


def derived_kpis(traffic, ue_records, cell_records, config):
    """Build a versioned multi-UE measurement summary without changing raw streams."""
    ue_count = config["scenario"]["ue_count"]
    output = {"schema_version": 1, "record_type": "derived_kpis",
              "ue_count": ue_count, "directions": {}}
    for direction in ("dl", "ul"):
        phase = f"{direction}_measurement"
        offered_per_ue = [offered_rate_mbps(config["traffic"][direction], index) * 1_000_000
                          for index in range(1, ue_count + 1)]
        per_ue = []
        for index in range(1, ue_count + 1):
            label = f"{direction}_measurement" if ue_count == 1 else f"ue{index}_{direction}_measurement"
            summary = traffic.get(label)
            receiver = _number((summary or {}).get("receiver_bps"))
            loss = _number((summary or {}).get("lost_percent"))
            jitter = _number((summary or {}).get("jitter_ms"))
            offered = offered_per_ue[index - 1]
            ratio = None if receiver is None or offered <= 0 else receiver / offered
            per_ue.append({"logical_id": f"ue{index}", "receiver_bps": receiver,
                           "offered_bps": offered, "delivery_ratio": ratio,
                           "lost_percent": loss, "jitter_ms": jitter,
                           "availability": {"traffic": receiver is not None,
                                            "reason": None if receiver is not None else "traffic_summary_unavailable"}})
        receivers = [item["receiver_bps"] for item in per_ue if item["receiver_bps"] is not None]
        ratios = [item["delivery_ratio"] for item in per_ue if item["delivery_ratio"] is not None]
        losses = [item["lost_percent"] for item in per_ue if item["lost_percent"] is not None]
        jitters = [item["jitter_ms"] for item in per_ue if item["jitter_ms"] is not None]
        complete = len(receivers) == ue_count
        total_receiver = sum(receivers) if complete else None
        fairness = None
        if complete and sum(x * x for x in receivers):
            fairness = sum(receivers) ** 2 / (ue_count * sum(x * x for x in receivers))

        phase_ues = [record for record in ue_records if record.get("phase") == phase]
        phase_cells = [record for record in cell_records if record.get("phase") == phase]
        blers = [_number((record.get(direction) or {}).get("bler")) for record in phase_ues]
        goodputs = [_number((record.get("mac_goodput_mbps") or {}).get(direction)) for record in phase_ues]
        retransmissions, harq_totals = [], []
        for record in phase_ues:
            delta = (record.get(direction) or {}).get("harq_rounds_delta")
            if isinstance(delta, list) and delta and all(isinstance(value, int) and value >= 0 for value in delta):
                harq_totals.append(sum(delta))
                retransmissions.append(sum(delta[1:]))
        utilization_key = f"{direction}_prb_utilization"
        utilizations = [_number((record.get("scheduler") or {}).get(utilization_key)) for record in phase_cells]
        output["directions"][direction] = {
            "phase": phase, "offered_bps": sum(offered_per_ue),
            "per_ue": per_ue,
            "metrics": {
                "receiver_bps": _metric(total_receiver, "incomplete_per_ue_traffic"),
                "delivery_ratio": _metric(None if total_receiver is None or not sum(offered_per_ue) else total_receiver / sum(offered_per_ue), "incomplete_per_ue_traffic_or_zero_offered_rate"),
                "jain_fairness": _metric(fairness, "incomplete_or_zero_per_ue_traffic"),
                "minimum_delivery_ratio": _metric(min(ratios) if complete else None, "incomplete_per_ue_traffic"),
                "mean_lost_percent": _metric(sum(losses) / len(losses) if len(losses) == ue_count else None, "incomplete_per_ue_loss"),
                "p95_jitter_ms": _metric(_percentile(jitters, .95) if len(jitters) == ue_count else None, "incomplete_per_ue_jitter"),
                "median_bler": _metric(median([x for x in blers if x is not None]) if any(x is not None for x in blers) else None),
                "median_mac_goodput_mbps": _metric(median([x for x in goodputs if x is not None]) if any(x is not None for x in goodputs) else None),
                "harq_retransmission_ratio": _metric(sum(retransmissions) / sum(harq_totals) if sum(harq_totals) else None, "no_valid_harq_deltas"),
                "median_prb_utilization": _metric(median([x for x in utilizations if x is not None]) if any(x is not None for x in utilizations) else None),
            },
        }
    return output


def collect(rt, trial_id, windows, services=None, config_events=None):
    services = services or (*SERVICES, "ue-traffic")
    for service in services:
        result = rt.compose("logs", "--no-color", "--no-log-prefix", "--timestamps", service, check=False)
        (rt.directory / f"{service}.log").write_text(result.stdout)
        if result.stderr:
            (rt.directory / f"{service}.logs.stderr").write_text(result.stderr)
    gnb_text = (rt.directory / "oai-gnb.log").read_text()
    records = parse_metrics(gnb_text, trial_id, windows)
    with (rt.directory / "kpis.jsonl").open("w") as stream:
        for record in records:
            stream.write(json.dumps(record) + "\n")
    ue_services = tuple(dict.fromkeys(service for service in services
                                    if service == "oai-nr-ue" or service.startswith("oai-nr-ue")))
    logs = {service: (rt.directory / f"{service}.log").read_text()
            for service in ue_services if (rt.directory / f"{service}.log").exists()}
    mapping = ue_rnti_mapping(logs, ue_services)
    ue_records, cell_records = build_v2_records(
        records, trial_id, windows, mapping, rt.config["radio"]["bandwidth_rb"])
    for filename, output in (("ue-kpis.jsonl", ue_records), ("cell-kpis.jsonl", cell_records)):
        with (rt.directory / filename).open("w") as stream:
            for record in output:
                stream.write(json.dumps(record) + "\n")
    if rt.config["e2"]["enabled"]:
        xapp_log = (rt.directory / "kpm-xapp.log").read_text()
        rc_events, rc_windows = parse_rc_control_log(xapp_log, trial_id)
        control = rt.config["e2"]["control"]
        neural_mode = control["mode"] == "neural"
        bridge_mode = control["mode"] == "bridge"
        neural_events = parse_neural_control_log(xapp_log) if neural_mode else []
        if neural_mode:
            if len(neural_events) != len(rc_events):
                raise TrialError("Neural recommendations and E2SM-RC acknowledgements are not one-to-one")
            for recommendation, event in zip(neural_events, rc_events):
                if (recommendation["request_id"] != event["epoch_id"]
                        or recommendation["action"] != event["requested"]
                        or recommendation["model_version"] != "ranlab-kpi-control-mlp-v1"):
                    raise TrialError("Neural recommendation does not match its acknowledged RC request")
        if control["schedule"]:
            expected = control["schedule"]
            if len(rc_events) != len(expected):
                raise TrialError(f"E2 RC schedule acknowledgements incomplete: expected {len(expected)}, got {len(rc_events)}")
            expected_ids = [epoch["epoch_id"] for epoch in expected]
            if [event["epoch_id"] for event in rc_events] != expected_ids:
                raise TrialError("E2 RC action acknowledgements are missing, reordered, or do not match the requested schedule")
            if any(event["status"] != 0 or event["requested"] != event["effective"] for event in rc_events):
                raise TrialError("E2 RC action status/readback differed from the requested snapshot")
        if control["schedule"] or neural_mode or bridge_mode:
            if neural_mode or bridge_mode:
                if not rc_events:
                    raise TrialError("Online xApp produced no acknowledged E2SM-RC action")
                if any(event["status"] != 0 or event["requested"] != event["effective"] for event in rc_events):
                    raise TrialError("Neural RC action status/readback differed from the model recommendation")
            if config_events is not None:
                config_events[:] = [event for event in config_events
                                    if event.get("record_type") != "e2_control_epoch"]
                for event in rc_events:
                    effective = configuration_for_action(rt.config, event["effective"])
                    config_events.append({**event,
                        "applied_configuration": active_config_snapshot(effective, "dl"),
                        "config": active_config_snapshot(effective, "dl"),
                        "traffic_mode": "simultaneous_dl_ul"})
            with (rt.directory / "e2-control-events.jsonl").open("w") as stream:
                for event in rc_events:
                    stream.write(json.dumps(event) + "\n")
            windows = rc_windows
        for filename, output in (("gnb-ue-kpis.jsonl", ue_records),
                                 ("gnb-cell-kpis.jsonl", cell_records)):
            with (rt.directory / filename).open("w") as stream:
                for record in output:
                    stream.write(json.dumps(record) + "\n")
        model = {"e2ap_version": "E2AP_V3", "kpm_version": "KPM_V3_00",
                 "oai_revision": E2_REVISION, "flexric_revision": FLEXRIC_REVISION,
                 "control_extension_revision": E2_CONTROL_REVISION}
        indications, e2_ue, e2_cell = parse_flexric_log(
            xapp_log, trial_id, rt.config["radio"]["bandwidth_rb"], model, windows)
        for filename, output in (("e2-indications.jsonl", indications),
                                 ("ue-kpis.jsonl", e2_ue),
                                 ("cell-kpis.jsonl", e2_cell)):
            with (rt.directory / filename).open("w") as stream:
                for record in output:
                    stream.write(json.dumps(record) + "\n")
        dump_json(rt.directory / "e2-subscription.json", {
            "schema_version": 1, "record_type": "e2_kpm_subscription",
            "trial_id": trial_id, "ran_function_id": 2,
            "service_model": "E2SM-KPM", "e2ap_version": "E2AP_V3",
            "kpm_version": "KPM_V3_00", "report_interval_ms": 1000,
            "report_style_selection": "all styles advertised by the E2 node",
            "xapp": "FlexRIC combined KPM/RC xapp_kpm_moni",
            "connected_e2_nodes": "Connected E2 nodes" in xapp_log,
            "indications_observed": len(indications),
            "rc_control_action": "Ranlab Style 2 Action 65000" if rc_events else None,
            "rc_actions_acknowledged": len(rc_events),
        })
    return records


def verify_runtime_config(directory, config):
    ue_names = ue_service_names(config["scenario"]["ue_count"])
    logs = {name: (Path(directory) / f"{name}.log").read_text()
            for name in ("oai-gnb", *ue_names)}
    controller_revision_evidence = None
    gnb_controller_revision_evidence = None
    if config["channel"]["controller"] == "rfsim_telnet":
        try:
            inspected = json.loads((Path(directory) / "image-inspect.json").read_text())
            labels = inspected["rfsim_controller_ue"]["Config"].get("Labels") or {}
            if labels.get("org.opencontainers.image.revision") == REVISION:
                controller_revision_evidence = "custom UE OCI revision label"
        except (OSError, KeyError, TypeError, json.JSONDecodeError):
            pass
    if config["e2"]["enabled"]:
        try:
            inspected = json.loads((Path(directory) / "image-inspect.json").read_text())
            labels = inspected["e2_gnb"]["Config"].get("Labels") or {}
            if labels.get("org.ranlab.oai.revision") == E2_REVISION:
                gnb_controller_revision_evidence = "pinned E2 gNB OCI revision label"
        except (OSError, KeyError, TypeError, json.JSONDecodeError):
            pass
    elif config["online_controller"]["enabled"]:
        try:
            inspected = json.loads((Path(directory) / "image-inspect.json").read_text())
            labels = inspected["gnb_controller"]["Config"].get("Labels") or {}
            if labels.get("org.opencontainers.image.revision") == REVISION:
                gnb_controller_revision_evidence = "custom gNB OCI revision label"
        except (OSError, KeyError, TypeError, json.JSONDecodeError):
            pass
    for name, log in logs.items():
        expected_revision = E2_REVISION if name == "oai-gnb" and config["e2"]["enabled"] else REVISION
        runtime_revision = any("Version:" in line and expected_revision in line for line in log.splitlines())
        image_evidence = ((name in ue_names and controller_revision_evidence)
                          or (name == "oai-gnb" and gnb_controller_revision_evidence))
        if not runtime_revision and not image_evidence:
            raise TrialError(f"{name} runtime version does not confirm the pinned source revision")
    gnb = logs["oai-gnb"]
    harq = re.search(r"HARQ feedback enabled, num DLHARQ:(\d+), num ULHARQ:(\d+)", gnb)
    expected_harq = (config["harq"]["dl_processes"], config["harq"]["ul_processes"])
    if not harq or tuple(map(int, harq.groups())) != expected_harq:
        raise TrialError("gNB runtime HARQ process counts differ from requested settings")
    scs = re.search(r"fp->scs=(\d+)", gnb)
    if not scs or int(scs[1]) != config["radio"]["scs_khz"] * 1000:
        raise TrialError("gNB runtime subcarrier spacing differs from requested settings")
    pattern = r"NR_TDD_UL_DL_Pattern is (\d+) DL slots, (\d+) UL slots, (\d+) DL symbols, (\d+) UL symbols"
    tdd = config["radio"]["tdd"]
    period = re.search(r"TDD period index = .*?Total = ([\d.]+) ms", gnb)
    if not period or float(period[1]) != tdd["period_ms"]:
        raise TrialError("gNB runtime TDD period differs from requested settings")
    expected_tdd = tuple(tdd[k] for k in ("dl_slots", "ul_slots", "dl_symbols", "ul_symbols"))
    for name, log in logs.items():
        found = re.search(pattern, log)
        if not found or tuple(map(int, found.groups())) != expected_tdd:
            raise TrialError(f"{name} runtime TDD pattern differs from requested settings")
    evidence = {"source_revision": REVISION,
                "gnb_source_revision": E2_REVISION if config["e2"]["enabled"] else REVISION,
                "dl_harq_processes": expected_harq[0],
                "ul_harq_processes": expected_harq[1], "scs_khz": int(scs[1]) // 1000,
                "tdd": tdd,
                "source": "gNB and UE startup logs" if not (controller_revision_evidence or gnb_controller_revision_evidence)
                else f"OCI revision labels: gNB={gnb_controller_revision_evidence}, UE={controller_revision_evidence}"}
    dump_json(Path(directory) / "runtime-config.json", evidence)
    return evidence


def _run(config, directory, project, manifest):
    rt = Runtime(directory, project, config)
    ue_names = ue_service_names(config["scenario"]["ue_count"])
    ul_receivers = ul_receiver_service_names(config["scenario"]["ue_count"])
    windows = []
    config_events = []
    channel_events = []
    channel_event_lock = threading.Lock()
    traffic = {}
    started = False
    result = {"trial_id": project, "status": "failed", "artifacts": str(directory)}
    measurement_config = config
    try:
        report = doctor()
        dump_json(directory / "doctor.json", report)
        if not report["ok"]:
            raise TrialError("Host preflight failed; see doctor.json and scripts/setup-host.sh")
        rt.compose("config", "--quiet")
        # The controller image is intentionally a local build. Do not let
        # Compose replace it by trying to pull a tag that is not published.
        # Locally built controller images must never be pulled from a registry.
        # Pull all public dependencies explicitly and inspect local images below.
        local_ue = config["channel"]["controller"] == "rfsim_telnet"
        local_gnb = config["online_controller"]["enabled"] or config["e2"]["enabled"]
        if local_ue or local_gnb:
            pull_services = list(CORE)
            if not local_gnb:
                pull_services.append("oai-gnb")
            if config["e2"]["enabled"] and not local_ue:
                pull_services.append("oai-nr-ue")
            rt.compose("pull", *pull_services, timeout=config["timeouts"]["pull_seconds"])
        else:
            rt.compose("pull", timeout=config["timeouts"]["pull_seconds"])
        inspected = {}
        for name, entry in manifest["image_lock"]["images"].items():
            if name == "oai-nr-ue" and local_ue:
                continue
            if name == "oai-gnb" and local_gnb:
                continue
            inspected[name] = json.loads(rt.call(["docker", "image", "inspect", entry["reference"]]).stdout)[0]
        if config["channel"]["controller"] == "rfsim_telnet":
            controller_image = config["channel"]["controller_image"] or RFSIM_CONTROLLER_IMAGE
            inspected["rfsim_controller_ue"] = json.loads(
                rt.call(["docker", "image", "inspect", controller_image]).stdout)[0]
        if local_gnb and config["e2"]["enabled"]:
            inspected["e2_gnb"] = json.loads(rt.call(["docker", "image", "inspect", E2_GNB_IMAGE]).stdout)[0]
            inspected["flexric"] = json.loads(rt.call(["docker", "image", "inspect", FLEXRIC_IMAGE]).stdout)[0]
            gnb_labels = inspected["e2_gnb"].get("Config", {}).get("Labels") or {}
            ric_labels = inspected["flexric"].get("Config", {}).get("Labels") or {}
            patch_digests = e2_patch_fingerprints()
            validate_e2_image_labels(gnb_labels, ric_labels, patch_digests)
            if config["e2"]["control"]["mode"] in ("neural", "bridge"):
                inspected["neural_sidecar"] = json.loads(
                    rt.call(["docker", "image", "inspect", "ranlab-neural-sidecar:torch-cpu-v1"]).stdout)[0]
                sidecar_labels = inspected["neural_sidecar"].get("Config", {}).get("Labels") or {}
                if sidecar_labels.get("org.ranlab.neural.model-runtime") != "torch-2.14.1-cpu":
                    raise TrialError("Neural sidecar image is missing its pinned PyTorch runtime label; run scripts/build-e2-images.sh")
        elif local_gnb:
            controller_image = config["online_controller"]["image"] or GNB_CONTROLLER_IMAGE
            inspected["gnb_controller"] = json.loads(
                rt.call(["docker", "image", "inspect", controller_image]).stdout)[0]
            labels = inspected["gnb_controller"].get("Config", {}).get("Labels") or {}
            if labels.get("org.opencontainers.image.revision") != REVISION:
                raise TrialError("gNB controller image does not confirm the pinned source revision")
        dump_json(directory / "image-inspect.json", inspected)
        started = True
        dump_json(STATE / "active.json", {"project": project, "directory": str(directory), "config": config})
        rt.up("mysql")
        rt.up(*CORE[1:])
        rt.up(*ul_receivers)
        if config["e2"]["enabled"]:
            rt.up("near-rt-ric")
        rt.up("oai-gnb")
        # UE registration and PDU traffic below also prove successful NG setup.
        rt.assert_running(CORE + (*ul_receivers, "oai-gnb"))
        traffic_names = tuple(traffic_service_name(i) for i in range(1, len(ue_names) + 1))
        all_services = (*CORE, *ul_receivers, "oai-gnb", *ue_names)

        def attached(service):
            logs = rt.logs(service)
            registered = re.search(r"registration[ _-]*(accept|complete|successful)|registered.*normal.service", logs, re.I)
            pdu = re.search(r"pdu[ _-]*session.*(accept|establish)|oaitun_ue", logs, re.I)
            addresses = rt.execute(service, "ip", "-j", "-4", "addr", "show", "dev", "oaitun_ue1", check=False)
            if addresses.returncode or not registered or not pdu:
                return None
            for device in json.loads(addresses.stdout):
                for address in device.get("addr_info", []):
                    ip = address.get("local", "")
                    if ipaddress.ip_address(ip) in ipaddress.ip_network("12.1.1.0/24"):
                        return ip
            return None

        def attachment_progress(service):
            # A live-but-stuck UE otherwise consumes the full startup timeout.
            # Count protocol milestones instead of comparing raw log text:
            # RFsim retry loops add timestamps and counters on every pass.
            log = rt.logs(service)
            milestones = (
                "Initial sync successful", "Received NR_RRCSetup",
                "State = NR_RRC_CONNECTED", "Registration Accept",
                "PDU Session Establishment Accept", "oaitun_ue1 successfully configured",
            )
            return tuple(log.count(marker) for marker in milestones)

        ue_ips = {}
        if config["scenario"]["sequential_attach"]:
            started_ues = []
            for index, ue_name in enumerate(ue_names, 1):
                rt.up(ue_name)
                started_ues.append(ue_name)
                live = (*CORE, *ul_receivers, "oai-gnb", *started_ues)
                ue_ips[ue_name] = rt.wait(f"{ue_name} registration, PDU session, and tunnel address",
                                          lambda name=ue_name: attached(name), live,
                                          progress=lambda name=ue_name: attachment_progress(name))
                if any(config["traffic"][direction].get("enabled", True) for direction in ("dl", "ul")):
                    traffic_name = traffic_service_name(index)
                    rt.up(traffic_name)
                    address = ue_ips[ue_name]
                    rt.wait(f"{ue_name} bidirectional data path",
                            lambda name=traffic_name, ip=address: rt.execute(
                                name, "ping", "-I", ip, "-c", "1", "-W", "2",
                                "192.168.72.135", check=False).returncode == 0,
                            (*live, traffic_name))
        else:
            rt.up(*ue_names)
            rt.assert_running(all_services)
            for ue_name in ue_names:
                ue_ips[ue_name] = rt.wait(f"{ue_name} registration, PDU session, and tunnel address",
                                          lambda name=ue_name: attached(name), all_services,
                                          progress=lambda name=ue_name: attachment_progress(name))
        result["ue_ips"] = ue_ips
        if (config["e2"]["enabled"] and not config["e2"]["control"]["schedule"]
                and config["e2"]["control"]["mode"] not in ("neural", "bridge")):
            rt.up("kpm-xapp")
        if len(ue_names) == 1:
            result["ue_ip"] = next(iter(ue_ips.values()))
        # A standalone online-enabled trial is also a controller smoke: apply
        # the complete nominal snapshot and require its independent readback
        # before allowing any traffic to start.
        if config["online_controller"]["enabled"]:
            from .online import action_snapshot, apply as apply_mac_action
            nominal_action = action_snapshot(config)
            nominal_epoch = {
                "epoch_id": "nominal",
                "requested": nominal_action,
                "requested_at": datetime.now(timezone.utc).isoformat(),
            }
            nominal_epoch["acknowledgement"] = apply_mac_action(rt, "nominal", nominal_action)
            nominal_epoch["applied_at"] = datetime.now(timezone.utc).isoformat()
            result["online_controller"] = {**nominal_epoch, "epochs": [nominal_epoch]}
            post_attach_action = config["online_controller"]["post_attach_action"]
            if post_attach_action is not None:
                requested_at = datetime.now(timezone.utc).isoformat()
                epoch_id = "post_attach"
                acknowledgement = apply_mac_action(rt, epoch_id, post_attach_action)
                measurement_config = deepcopy(config)
                measurement_config["mcs"]["dl_max"] = post_attach_action["dl_max_mcs"]
                measurement_config["mcs"]["ul_max"] = post_attach_action["ul_max_mcs"]
                measurement_config["link_adaptation"]["dl_mcs_max"] = post_attach_action["dl_max_mcs"]
                measurement_config["link_adaptation"]["ul_mcs_max"] = post_attach_action["ul_max_mcs"]
                measurement_config["harq"]["dl_max_rounds"] = post_attach_action["dl_harq_round_max"]
                measurement_config["harq"]["ul_max_rounds"] = post_attach_action["ul_harq_round_max"]
                measurement_config["scheduler"]["min_grant_prb"] = post_attach_action["min_grant_prb"]
                time.sleep(config["online_controller"]["settle_seconds"])
                post_attach_epoch = {"epoch_id": epoch_id, "requested": post_attach_action,
                                     "requested_at": requested_at, "acknowledgement": acknowledgement,
                                     "applied_at": datetime.now(timezone.utc).isoformat()}
                result["online_controller"]["post_attach_epoch"] = post_attach_epoch
                result["online_controller"]["epochs"].append(post_attach_epoch)
        has_traffic = any(config["traffic"][direction].get("enabled", True) for direction in ("dl", "ul"))
        traffic_containers = {}
        if has_traffic:
            for traffic_name in traffic_names:
                rt.up(traffic_name)
                rt.execute(traffic_name, "iperf3", "--version")
                container_id = rt.compose("ps", "-q", traffic_name).stdout.strip().splitlines()
                if not container_id:
                    raise TrialError(f"Could not resolve running container for {traffic_name}")
                traffic_containers[traffic_name] = container_id[0]
            for index, (ue_name, traffic_name, ul_receiver) in enumerate(zip(ue_names, traffic_names, ul_receivers), 1):
                ue_ip = ue_ips[ue_name]
                rt.execute(traffic_name, "ping", "-I", ue_ip, "-c", "3", "-W", "3", "192.168.72.135")
                rt.execute("oai-ext-dn", "ping", "-c", "3", "-W", "3", ue_ip)
                receiver_ip = ul_receiver_address(index)
                rt.execute(traffic_name, "ping", "-I", ue_ip, "-c", "3", "-W", "3", receiver_ip)
                rt.execute(ul_receiver, "ping", "-c", "3", "-W", "3", ue_ip)
        def run_flow(ue_index, ue_name, traffic_name, direction, phase, duration, control):
            port = 5200 + ue_index
            label = f"{direction}_{phase}" if len(ue_names) == 1 else f"ue{ue_index}_{direction}_{phase}"
            receiver_ip = "192.168.72.135" if direction == "dl" else ul_receiver_address(ue_index)
            receiver = "oai-ext-dn" if direction == "dl" else ul_receivers[ue_index - 1]
            server_log = f"/tmp/ranlab-iperf-{direction}-{phase}-{ue_index}.log"
            rate = offered_rate_mbps(control, ue_index)
            args = ["iperf3", "-c", receiver_ip, "-B", ue_ips[ue_name], "-p", str(port),
                    "-u", "-b", f"{rate}M", "-t", str(duration), "-J"]
            if control.get("packet_size_bytes"):
                args[args.index("-u"):args.index("-u")] = ["-l", str(control["packet_size_bytes"])]
            if direction == "dl":
                args += ["-R"]
            started = time.time()
            # Long client runs need transport grace beyond the client test
            # duration. A host suspend/resume can delay Docker exec completion
            # even after the scheduled control epochs have finished. Preserve
            # the normal timeout for ordinary traffic phases.
            command_timeout = duration + config["timeouts"]["command_seconds"]
            if phase == "continuous":
                command_timeout += duration
            reply = rt.call(["docker", "exec", traffic_containers[traffic_name], *args],
                            timeout=command_timeout, check=False)
            return {"ue_index": ue_index, "label": label, "stdout": reply.stdout, "stderr": reply.stderr,
                    "returncode": reply.returncode, "start": started, "end": time.time(),
                    "receiver": receiver, "server_log": server_log,
                    "summary": None if reply.returncode else None}

        if has_traffic:
            e2_schedule = config["e2"]["control"]["schedule"]
            e2_neural = config["e2"]["control"]["mode"] == "neural"
            e2_bridge = config["e2"]["control"]["mode"] == "bridge"
            schedule = config["online_controller"]["schedule"]
            if e2_schedule or e2_neural or e2_bridge:
                if e2_neural:
                    total_seconds = config["e2"]["control"]["neural"]["duration_seconds"] + 10
                elif e2_bridge:
                    total_seconds = config["e2"]["control"]["bridge"]["duration_seconds"] + 10
                else:
                    total_seconds = sum(config["e2"]["control"]["settle_seconds"] +
                                        config["e2"]["control"]["measurement_seconds"]
                                        for _ in e2_schedule) + 10
                    chunk_size = config["e2"]["control"]["action_chunk_size"]
                    if chunk_size:
                        chunk_count = (len(e2_schedule) + chunk_size - 1) // chunk_size
                        total_seconds += max(0, chunk_count - 1) * (
                            5 if config["e2"]["control"]["separate_action_client"] else 75)
                for ue_index in range(1, len(ue_names) + 1):
                    port = 5200 + ue_index
                    rt.execute("oai-ext-dn", "iperf3", "-s", "--one-off", "-D", "-J",
                               "-p", str(port), "--logfile",
                               f"/tmp/ranlab-iperf-dl-measurement-{ue_index}.log")
                    rt.execute(ul_receivers[ue_index - 1], "iperf3", "-s", "--one-off", "-D", "-J",
                               "-p", str(port), "--logfile",
                               f"/tmp/ranlab-iperf-ul-measurement-{ue_index}.log")
                channel_failure = []
                channel_thread = None
                channel_cancel = threading.Event()
                phase_start = time.time()
                if config["channel"]["controller"] == "rfsim_telnet":
                    def run_e2_profile():
                        try:
                            schedule_channel_profile(rt, ue_names, config, project, "dl_measurement",
                                                     phase_start, channel_events, channel_event_lock,
                                                     cancel_event=channel_cancel)
                        except TrialError as exc:
                            channel_failure.append(exc)
                    channel_thread = threading.Thread(target=run_e2_profile,
                                                     name="rfsim-profile-e2-continuous")
                    channel_thread.start()
                health_stop = threading.Event()
                health_failure = []
                health_thread = None
                chunk_size = config["e2"]["control"]["action_chunk_size"]
                chunk_count = ((len(e2_schedule) + chunk_size - 1) // chunk_size
                               if chunk_size else 0)
                with ThreadPoolExecutor(max_workers=2 * len(ue_names), thread_name_prefix="iperf-e2-continuous") as pool:
                    futures = []
                    for index, (ue_name, traffic_name) in enumerate(zip(ue_names, traffic_names), 1):
                        futures.append(pool.submit(run_flow, index, ue_name, traffic_name, "dl", "measurement",
                                                   total_seconds, config["traffic"]["dl"]))
                        futures.append(pool.submit(run_flow, index, ue_name, traffic_name, "ul", "measurement",
                                                   total_seconds, config["traffic"]["ul"]))
                    # Start inference and the KPM/RC xApp after continuous
                    # bidirectional traffic clients have launched.
                    if e2_neural or e2_bridge:
                        rt.up("neural-sidecar")
                    rt.up("kpm-xapp")
                    def watch_e2_runtime():
                        watched = (*ue_names, "oai-gnb", "near-rt-ric", "kpm-xapp")
                        last_restarted_chunk = 0
                        while not health_stop.wait(5):
                            try:
                                rt.assert_running(watched)
                                recent_kpm = rt.compose("logs", "--since", "30s", "--no-color",
                                                        "--no-log-prefix", "--timestamps", "kpm-xapp").stdout
                                completed_chunk = latest_completed_action_chunk(recent_kpm)
                                if (chunk_size and completed_chunk is not None and
                                        completed_chunk > last_restarted_chunk):
                                    last_restarted_chunk = completed_chunk
                                    if (completed_chunk < chunk_count and not
                                            config["e2"]["control"]["separate_action_client"]):
                                        # FlexRIC's synchronous RC client keeps stale E2AP
                                        # procedure state across process restarts. Recreate
                                        # the RIC before the supervisor reconnects the next
                                        # bounded xApp action session; UE traffic stays live.
                                        rt.compose("restart", "near-rt-ric")
                                        rt.compose("up", "-d", "--wait", "--wait-timeout", "120",
                                                   "near-rt-ric")
                                reported_ues = latest_indication_ue_count(recent_kpm)
                                if reported_ues is not None and reported_ues != len(ue_names):
                                    raise TrialError(f"latest E2 KPM indication contains {reported_ues} UEs; "
                                                     f"expected {len(ue_names)}")
                            except (OSError, TrialError, subprocess.SubprocessError) as exc:
                                health_failure.append(exc)
                                # End client flows and stop the action schedule
                                # promptly; a partial six-UE trace is not a
                                # valid campaign repetition.
                                rt.compose("stop", "--timeout", "2", *traffic_names,
                                           "kpm-xapp", check=False)
                                return
                    health_thread = threading.Thread(target=watch_e2_runtime,
                                                     name="e2-continuous-health")
                    health_thread.start()
                    flow_results = [future.result() for future in futures]
                    health_stop.set()
                    health_thread.join()
                if channel_thread is not None:
                    channel_cancel.set()
                    channel_thread.join()
                if health_failure:
                    raise TrialError(f"Continuous E2 runtime lost a required service: {health_failure[0]}")
                if channel_failure:
                    raise channel_failure[0]
                for flow_result in sorted(flow_results, key=lambda item: item["label"]):
                    label = flow_result["label"]
                    if flow_result["label"].split("_")[1] == "ul" and not flow_result["returncode"]:
                        server = rt.execute(flow_result["receiver"], "cat", flow_result["server_log"], check=False)
                        if server.returncode:
                            raise TrialError(f"{label} receiver log unavailable: {server.stderr}")
                        try:
                            flow_result["stdout"] = attach_server_output(flow_result["stdout"], server.stdout)
                        except (json.JSONDecodeError, TypeError) as exc:
                            raise TrialError(f"{label} receiver log is not valid JSON") from exc
                        (directory / f"traffic-{label}.server.json").write_text(server.stdout)
                    (directory / f"traffic-{label}.json").write_text(flow_result["stdout"])
                    (directory / f"traffic-{label}.stderr").write_text(flow_result["stderr"])
                    if flow_result["returncode"]:
                        raise TrialError(f"{label} iperf3 failed: {flow_result['stderr']}")
                    traffic[label] = traffic_summary(flow_result["stdout"])
                rt.assert_running(all_services)
            elif schedule:
                if config["traffic"]["ul"].get("enabled", True):
                    raise TrialError("online_controller.schedule currently supports continuous DL-only traffic")
                # Keep exactly one client and one receiver per UE alive while
                # control epochs change.  The MAC-statistics windows below are
                # the only measurement boundaries; no iperf warm-up/cooldown
                # jobs are created for a continuous schedule.
                # Controller verification performs two short protocol waits;
                # provision that overhead so the single iperf flow cannot end
                # before the final measurement window closes.
                total_seconds = len(schedule) * (config["online_controller"]["settle_seconds"] +
                                                 config["online_controller"]["measurement_seconds"] + 4)
                for ue_index in range(1, len(ue_names) + 1):
                    rt.execute("oai-ext-dn", "iperf3", "-s", "--one-off", "-D", "-J",
                               "-p", str(5200 + ue_index), "--logfile",
                               f"/tmp/ranlab-iperf-dl-continuous-{ue_index}.log")
                with ThreadPoolExecutor(max_workers=len(ue_names), thread_name_prefix="iperf-dl-continuous") as pool:
                    futures = [pool.submit(run_flow, index, ue_name, traffic_name, "dl", "continuous",
                                           total_seconds, config["traffic"]["dl"])
                               for index, (ue_name, traffic_name) in enumerate(zip(ue_names, traffic_names), 1)]
                    phase_start = time.time()
                    if config["channel"]["controller"] == "rfsim_telnet":
                        # The continuous profile has one zero-offset point to
                        # move from attach-safe SNR to the fixed active state.
                        schedule_channel_profile(rt, ue_names, config, project, "dl_measurement", phase_start,
                                                 channel_events, channel_event_lock)
                    from .online import apply as apply_mac_action
                    for item in schedule:
                        epoch_id, action = item["epoch_id"], item["action"]
                        requested_at = datetime.now(timezone.utc).isoformat()
                        acknowledgement = apply_mac_action(rt, epoch_id, action)
                        applied_at = datetime.now(timezone.utc).isoformat()
                        settle_start = time.time()
                        time.sleep(config["online_controller"]["settle_seconds"])
                        start = time.time()
                        effective = configuration_for_action(config, action)
                        window = {"phase": "dl_measurement", "start": start,
                                  "end": start + config["online_controller"]["measurement_seconds"],
                                  "epoch_id": epoch_id}
                        windows.append(window)
                        config_events.append({"schema_version": 1, "record_type": "online_control_epoch",
                                              "trial_id": project, "phase": "dl_measurement",
                                              "phase_kind": "continuous_measurement", "epoch_id": epoch_id,
                                              "settle_start": settle_start, "settle_end": start,
                                              "requested": action, "requested_at": requested_at,
                                              "acknowledgement": acknowledgement, "applied_at": applied_at,
                                              "start": start, "end": window["end"], "direction": "dl",
                                              "applied_configuration": active_config_snapshot(effective, "dl"),
                                              "config": active_config_snapshot(effective, "dl")})
                        time.sleep(max(0.0, window["end"] - time.time()))
                    flow_results = [future.result() for future in futures]
                for flow_result in sorted(flow_results, key=lambda item: item["label"]):
                    label = flow_result["label"]
                    (directory / f"traffic-{label}.json").write_text(flow_result["stdout"])
                    (directory / f"traffic-{label}.stderr").write_text(flow_result["stderr"])
                    if flow_result["returncode"]:
                        raise TrialError(f"{label} iperf3 failed: {flow_result['stderr']}")
                    traffic[label] = traffic_summary(flow_result["stdout"])
                rt.assert_running(all_services)
            # E2 action schedules already own one continuous, bidirectional
            # traffic phase; do not append the legacy warmup/measurement runs.
            for direction in (() if (schedule or config["e2"]["control"]["schedule"]
                                    or config["e2"]["control"]["mode"] in ("neural", "bridge"))
                              else ("dl", "ul")):
                control = config["traffic"][direction]
                if not control.get("enabled", True):
                    continue
                for phase, duration in (("warmup", config["traffic"]["warmup_seconds"]),
                                        ("measurement", config["traffic"]["measurement_seconds"])):
                    # Use a separate one-shot server for every UE and phase.
                    # This prevents persistent iperf3 daemons from retaining
                    # a prior flow or serializing a later concurrent client.
                    for ue_index in range(1, len(ue_names) + 1):
                        port = 5200 + ue_index
                        receiver = "oai-ext-dn" if direction == "dl" else ul_receivers[ue_index - 1]
                        rt.execute(receiver, "iperf3", "-s", "--one-off", "-D", "-J",
                                   "-p", str(port), "--logfile",
                                   f"/tmp/ranlab-iperf-{direction}-{phase}-{ue_index}.log")
                    phase_start = time.time()
                    phase_name = f"{direction}_{phase}"
                    controller_failure = []
                    controller_thread = None
                    if config["channel"]["controller"] == "rfsim_telnet":
                        def run_profile():
                            try:
                                schedule_channel_profile(rt, ue_names, config, project, phase_name,
                                                         phase_start, channel_events, channel_event_lock)
                            except TrialError as exc:
                                controller_failure.append(exc)
                        controller_thread = threading.Thread(target=run_profile,
                                                             name=f"rfsim-profile-{phase_name}")
                        controller_thread.start()
                    futures = {}
                    # Every UE uses a distinct iperf3 server port.  DL uses
                    # one shared window; UL is dispatched in bounded
                    # concurrent groups on this RFsim host.
                    workers = traffic_workers(direction, len(ue_names))
                    with ThreadPoolExecutor(max_workers=workers,
                                            thread_name_prefix=f"iperf-{direction}-{phase}") as pool:
                        for ue_index, (ue_name, traffic_name) in enumerate(zip(ue_names, traffic_names), 1):
                            future = pool.submit(run_flow, ue_index, ue_name, traffic_name,
                                                 direction, phase, duration, control)
                            futures[future] = ue_index
                        flow_results = [future.result() for future in as_completed(futures)]
                    if controller_thread is not None:
                        controller_thread.join()
                    if controller_failure:
                        raise controller_failure[0]
                    phase_end = time.time()
                    # One shared phase window makes all concurrent UE records
                    # comparable. Traffic result files retain per-UE labels.
                    window = {"phase": phase_name, "start": phase_start, "end": phase_end}
                    windows.append(window)
                    config_events.append({"schema_version": 1, "record_type": "config_activation",
                                          "trial_id": project, **window, "direction": direction,
                                          "epoch_id": "post_attach" if "post_attach_epoch" in result.get("online_controller", {}) else "nominal",
                                          "phase_kind": phase_name,
                                          "applied_configuration": active_config_snapshot(measurement_config, direction),
                                          "config": active_config_snapshot(measurement_config, direction)})
                    for flow_result in sorted(flow_results, key=lambda item: item["label"]):
                        label = flow_result["label"]
                        if not flow_result["returncode"] and direction == "ul":
                            server = rt.execute(flow_result["receiver"], "cat", flow_result["server_log"], check=False)
                            if server.returncode:
                                raise TrialError(f"{label} receiver log unavailable: {server.stderr}")
                            try:
                                flow_result["stdout"] = attach_server_output(flow_result["stdout"], server.stdout)
                            except (json.JSONDecodeError, TypeError) as exc:
                                raise TrialError(f"{label} receiver log is not valid JSON") from exc
                            (directory / f"traffic-{label}.server.json").write_text(server.stdout)
                        (directory / f"traffic-{label}.json").write_text(flow_result["stdout"])
                        (directory / f"traffic-{label}.stderr").write_text(flow_result["stderr"])
                        if flow_result["returncode"]:
                            raise TrialError(f"{label} iperf3 failed: {flow_result['stderr']}")
                        traffic[label] = traffic_summary(flow_result["stdout"])
                    rt.assert_running(all_services)
        # The KPM xApp otherwise keeps issuing neural actions while the
        # runner exports logs and KPI records. End its control loop at the
        # continuous traffic boundary; Compose retains logs from stopped
        # containers, so collection remains complete.
        if config["e2"]["control"]["mode"] in ("neural", "bridge"):
            rt.compose("stop", "--timeout", "2", "kpm-xapp")
        e2_services = (("near-rt-ric", "kpm-xapp") +
                       (("neural-sidecar",) if config["e2"]["control"]["mode"] in ("neural", "bridge") else ())
                       if config["e2"]["enabled"] else ())
        records = collect(rt, project, windows, (*SERVICES, *ue_names, *traffic_names, *e2_services), config_events)
        ue_path, cell_path = directory / "ue-kpis.jsonl", directory / "cell-kpis.jsonl"
        ue_kpis = [json.loads(line) for line in ue_path.read_text().splitlines() if line] if ue_path.exists() else []
        cell_kpis = [json.loads(line) for line in cell_path.read_text().splitlines() if line] if cell_path.exists() else []
        if config["e2"]["enabled"]:
            xapp_log = (directory / "kpm-xapp.log").read_text()
            neural_events = (parse_neural_control_log(xapp_log)
                             if config["e2"]["control"]["mode"] in ("neural", "bridge") else [])
            indication_path = directory / "e2-indications.jsonl"
            e2_count = sum(1 for line in indication_path.read_text().splitlines() if line) if indication_path.exists() else 0
            if "Connected E2 nodes" not in xapp_log or e2_count == 0:
                raise TrialError("KPM xApp did not produce indications; see kpm-xapp.log and near-rt-ric.log")
            if not ue_kpis:
                raise TrialError("KPM xApp produced no UE KPI records")
            result["e2_kpm"] = {"status": "collected", "indications": e2_count,
                "ue_records": len(ue_kpis), "cell_records": len(cell_kpis),
                "e2ap_version": "E2AP_V3", "kpm_version": "KPM_V3_00",
                "oai_revision": E2_REVISION, "flexric_revision": FLEXRIC_REVISION,
                "control_extension_revision": E2_CONTROL_REVISION}
            if (config["e2"]["control"]["schedule"] or
                    config["e2"]["control"]["mode"] in ("neural", "bridge")):
                control_events = [json.loads(line) for line in (directory / "e2-control-events.jsonl").read_text().splitlines() if line]
                result["e2_control"] = {"status": "applied", "action": "Ranlab Style 2 Action 65000",
                    "epochs": control_events, "axes": ["dl_max_mcs", "ul_max_mcs",
                    "dl_harq_round_max", "ul_harq_round_max", "min_grant_prb"],
                    **({"controller": "neural-sidecar", "model_version": "ranlab-kpi-control-mlp-v1"}
                       if config["e2"]["control"]["mode"] == "neural" else
                       ({"controller": "external-python-bridge"}
                        if config["e2"]["control"]["mode"] == "bridge" else {}))}
                if config["e2"]["control"]["mode"] == "neural":
                    result["e2_control"]["model_recommendations_consumed"] = neural_events
        derived_ue, derived_cell = ue_kpis, cell_kpis
        if config["e2"]["enabled"]:
            derived_ue = [json.loads(line) for line in (directory / "gnb-ue-kpis.jsonl").read_text().splitlines() if line]
            derived_cell = [json.loads(line) for line in (directory / "gnb-cell-kpis.jsonl").read_text().splitlines() if line]
        dump_json(directory / "derived-kpis.json", derived_kpis(traffic, derived_ue, derived_cell, config))
        result["runtime_config"] = verify_runtime_config(directory, config)
        observations = {}
        if has_traffic:
            if config["e2"]["enabled"]:
                for ue_index, ue_name in enumerate(ue_names, 1):
                    logical_id = f"ue{ue_index}"
                    observations[ue_name] = {}
                    for direction in ("dl", "ul"):
                        if not config["traffic"][direction].get("enabled", True):
                            continue
                        selected = [item for item in ue_kpis
                                    if item["ue"]["logical_id"] == logical_id
                                    and item["phase"].endswith("measurement")
                                    and item["mac_goodput_mbps"][direction] is not None]
                        if len(selected) < 2:
                            raise TrialError(f"Fewer than two E2 {ue_name} {direction} measurement KPI records")
                        observations[ue_name][direction] = {
                            "measurement_records": len(selected),
                            "mean_goodput_mbps": sum(item["mac_goodput_mbps"][direction]
                                                      for item in selected) / len(selected)}
            else:
                for ue_index, ue_name in enumerate(ue_names, 1):
                  observations[ue_name] = {}
                  for direction in ("dl", "ul"):
                    if not config["traffic"][direction].get("enabled", True):
                        continue
                    phase = f"{direction}_measurement"
                    selected = [r for r in records if r["phase"] == phase and r[direction] is not None]
                    if len(selected) < 2:
                        raise TrialError(f"Fewer than two {ue_name} {direction} measurement KPI records")
                    if not config["online_controller"]["schedule"]:
                        if not all(r[direction]["mcs"] <= measurement_config["mcs"][f"{direction}_max"] for r in selected):
                            raise TrialError(f"Observed {direction} MCS exceeds the requested cap")
                        if not all(len(r[direction]["harq_rounds"]) == measurement_config["harq"][f"{direction}_max_rounds"] for r in selected):
                            raise TrialError(f"Observed {direction} HARQ round count differs from configuration")
                    observations[ue_name][direction] = {"measurement_records": len(selected),
                                                        "min_observed_mcs": min(r[direction]["mcs"] for r in selected),
                                                        "max_observed_mcs": max(r[direction]["mcs"] for r in selected)}
        else:
            observations = {name: {"handshake": True} for name in ue_names}
        result.update(status="passed", kpi_records=len(records), validated_kpi_records=len(records),
                      traffic=traffic, observations=observations)
    except KeyboardInterrupt:
        if os.environ.get("RANLAB_MANAGED_RUNNER") == "1":
            result.update(status="stopped", error="Trial stopped by managed environment request")
        else:
            result["error"] = "Trial interrupted; diagnostics and cleanup attempted"
    except (OSError, ValueError, TrialError, subprocess.SubprocessError) as exc:
        result["error"] = str(exc)
    finally:
        dump_json(directory / "phases.json", windows)
        with (directory / "config-events.jsonl").open("w") as stream:
            for event in config_events:
                stream.write(json.dumps(event) + "\n")
        with (directory / "channel-events.jsonl").open("w") as stream:
            for event in channel_events:
                stream.write(json.dumps(event) + "\n")
        dump_json(directory / "traffic-summary.json", traffic)
        if started:
            try:
                ue_names = ue_service_names(config["scenario"]["ue_count"])
                ul_receivers = ul_receiver_service_names(config["scenario"]["ue_count"])
                traffic_names = tuple(traffic_service_name(i) for i in range(1, len(ue_names) + 1))
                e2_services = ("near-rt-ric", "kpm-xapp") if config["e2"]["enabled"] else ()
                final_records = collect(rt, project, windows,
                                        (*SERVICES, *ul_receivers, *ue_names, *traffic_names, *e2_services), config_events)
                result["kpi_records"] = len(final_records)
                (directory / "compose-ps.json").write_text(rt.compose("ps", "-a", "--format", "json", check=False).stdout)
                for service in ("oai-gnb", *ue_names):
                    target = "/opt/oai-gnb/etc/gnb.yaml" if service == "oai-gnb" else "/opt/oai-nr-ue/etc/nr-ue.yaml"
                    expected = directory / ("gnb.yaml" if service == "oai-gnb" else ("ue.yaml" if service == "oai-nr-ue" else f"ue-{service[9:]}.yaml"))
                    snapshot = rt.execute(service, "cat", target, check=False)
                    (directory / f"{service}-mounted.yaml").write_text(snapshot.stdout)
                    if result["status"] == "passed" and snapshot.returncode:
                        result.update(status="failed", error=f"{service} exited while capturing mounted configuration (exit {snapshot.returncode})")
                    elif result["status"] == "passed" and snapshot.stdout != expected.read_text():
                        result.update(status="failed", error=f"Mounted {service} configuration differs from rendered input")
            except (OSError, TrialError) as exc:
                result["diagnostic_error"] = str(exc)
                if result["status"] == "passed":
                    result.update(status="failed", error="Failed to capture final configuration/diagnostic evidence")
            try:
                rt.cleanup()
                (STATE / "active.json").unlink(missing_ok=True)
            except (OSError, TrialError) as exc:
                result.update(status="failed", cleanup_error=str(exc))
        result["finished_at"] = datetime.now(timezone.utc).isoformat()
        dump_json(directory / "result.json", result)
        try:
            summarize_trial(directory)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            result["analysis_error"] = str(exc)
            dump_json(directory / "result.json", result)
    return result


def run_trial(config):
    """Execute a trial; return status/artifact path. Invalid input raises ValueError."""
    config = load_config(config)
    with exclusive():
        if (STATE / "active.json").exists():
            raise TrialError("Previous deployment requires cleanup: python -m ranlab down")
        project = "ranlab-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8]
        directory = ROOT / "artifacts" / project
        directory.mkdir(parents=True)
        dump_json(directory / "requested.json", config)
        manifest = render(config, directory)
        manifest.update(trial_id=project, started_at=datetime.now(timezone.utc).isoformat(), config=config,
                        config_sha256=sha256(directory / "requested.json"),
                        vendor_hashes={p.name: sha256(p) for p in VENDOR.iterdir() if p.is_file()},
                        channel=config["channel"])
        dump_json(directory / "manifest.json", manifest)
        return _run(config, directory, project, manifest)


def replay_trial(source_directory):
    """Repeat a trial from its recorded normalized config and link provenance.

    This reproduces the declared experiment inputs, not the nondeterministic
    RF, protocol, scheduling, or host timing state of the original execution.
    """
    source = Path(source_directory).expanduser().resolve()
    artifact_root = (ROOT / "artifacts").resolve()
    if source == artifact_root or artifact_root not in source.parents:
        raise ValueError("replay source must be a trial directory under artifacts/")
    try:
        manifest = json.loads((source / "manifest.json").read_text())
        requested_path = source / "requested.json"
        requested_bytes = requested_path.read_bytes()
        requested = json.loads(requested_bytes)
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"replay source is missing valid manifest/config data: {exc}") from exc
    recorded_hash = manifest.get("config_sha256")
    actual_hash = hashlib.sha256(requested_bytes).hexdigest()
    if not isinstance(recorded_hash, str) or recorded_hash != actual_hash:
        raise ValueError("replay source requested.json does not match its manifest config_sha256")
    if not isinstance(manifest.get("trial_id"), str) or not isinstance(manifest.get("config"), dict):
        raise ValueError("replay source manifest lacks trial_id or normalized config")
    if requested != manifest["config"]:
        raise ValueError("replay source requested.json differs from the normalized manifest config")

    replay_config = deepcopy(requested)
    migrations = []
    profile = replay_config.get("channel", {}).get("profile", [])
    if isinstance(profile, list) and any(
            isinstance(point, dict) and "effective_channel" in point for point in profile):
        migrated_profile = []
        for index, point in enumerate(profile):
            effective = point.get("effective_channel") if isinstance(point, dict) else None
            if (not isinstance(effective, dict) or
                    set(point) != {"phase", "at_seconds", "effective_channel"} or
                    not {"snr_db", "path_loss_db"} <= set(effective)):
                raise ValueError(f"replay source channel.profile[{index}] uses an unsupported legacy shape")
            migrated_profile.append({"phase": point["phase"], "at_seconds": point["at_seconds"],
                                     "snr_db": effective["snr_db"],
                                     "path_loss_db": effective["path_loss_db"]})
        replay_config["channel"]["profile"] = migrated_profile
        migrations.append("channel.profile effective_channel to snr_db/path_loss_db (v1 to v2)")
    normalized_replay = load_config(replay_config)
    source_normalized = deepcopy(manifest["config"])
    if migrations:
        for old, new in zip(source_normalized["channel"]["profile"],
                            normalized_replay["channel"]["profile"]):
            old["effective_channel"] = new["effective_channel"]
    if source_normalized != normalized_replay:
        raise ValueError("replay migration changed experiment inputs beyond the supported schema mapping")

    result = run_trial(replay_config)
    replay_directory = Path(result["artifacts"]).resolve()
    replay_record = {
        "schema_version": 1,
        "source_trial_id": manifest["trial_id"],
        "source_artifact": str(source),
        "source_config_sha256": recorded_hash,
        "replay_trial_id": result.get("trial_id"),
        "replay_config_sha256": sha256(replay_directory / "requested.json"),
        "normalized_inputs_match": True,
        "source_schema_migrations": migrations,
        "deterministic_radio_replay": False,
        "nondeterministic_components": [
            "RFsim and radio protocol state",
            "UE attach scheduling and scheduler decisions",
            "host and container timing",
            "traffic-generator timing and packet outcomes",
        ],
    }
    dump_json(replay_directory / "replay.json", replay_record)
    result["replay"] = replay_record
    return result


def down():
    with exclusive():
        path = STATE / "active.json"
        if not path.exists():
            return {"status": "no_active_deployment"}
        active = json.loads(path.read_text())
        directory = Path(active["directory"]).resolve()
        if directory.parent != (ROOT / "artifacts").resolve() or not active["project"].startswith("ranlab-"):
            raise TrialError("Invalid active deployment record")
        Runtime(directory, active["project"], active["config"]).cleanup()
        path.unlink()
        return {"status": "stopped", "project": active["project"]}
