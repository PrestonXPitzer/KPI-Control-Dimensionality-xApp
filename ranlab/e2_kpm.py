"""Normalize FlexRIC's KPM monitor output to Ranlab's schema-v2 KPI streams."""
from datetime import datetime, timezone
import re
import json
from .research_intervals import ResearchIntervalTracker


TIMESTAMP = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d))\s+(.*)$")
UE_ID = re.compile(r"ran_ue_id\s*=\s*(?:0x)?([0-9a-fA-F]+)")
MEASUREMENT = re.compile(r"^([A-Za-z0-9_.-]+(?:\[[^]]+\])?)\s*=\s*(-?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(.*)$")
CONTROL_KV = re.compile(r"([A-Za-z0-9_.+-]+)=([^\s]+)")
RESEARCH_MEASUREMENTS = {
    "RANLAB.Rnti": "rnti",
    "RANLAB.UeGeneration": "ue_generation",
    "RANLAB.DlOpportunities": "dl_opportunities_total",
    "RANLAB.DlEligible": "dl_eligible_total",
    "RANLAB.UlOpportunities": "ul_opportunities_total",
    "RANLAB.UlEligible": "ul_eligible_total",
    "RANLAB.DlRlcHolUs": "dl_rlc_hol_us",
    "RANLAB.RlcBearerGeneration": "rlc_bearer_generation",
    "RANLAB.DlRlcBufferBytes": "dl_rlc_buffer_bytes",
    "RANLAB.DlRlcArrivalBytes": "dl_rlc_arrival_bytes_total",
    "RANLAB.DlRlcDeliveredBytes": "dl_rlc_delivered_bytes_total",
    "RANLAB.DlQueueBytes": "dl_queue_bytes",
    "RANLAB.UlBsrEstimateBytes": "ul_bsr_estimate_bytes",
    "RANLAB.UlBsrAgeMs": "ul_bsr_age_ms",
    "RANLAB.DlOutstandingTbBytes": "dl_outstanding_tb_bytes",
    "RANLAB.UlScheduledBytes": "ul_scheduled_bytes",
    "RANLAB.DlNewPrbs": "dl_new_prbs_total",
    "RANLAB.DlRetxPrbs": "dl_retx_prbs_total",
    "RANLAB.UlNewPrbs": "ul_new_prbs_total",
    "RANLAB.UlRetxPrbs": "ul_retx_prbs_total",
    "RANLAB.DlErrors": "dl_errors_total",
    "RANLAB.UlErrors": "ul_errors_total",
    "RANLAB.DlLastMcs": "dl_last_mcs",
    "RANLAB.UlLastMcs": "ul_last_mcs",
    "RANLAB.DlLastMcsTable": "dl_last_mcs_table",
    "RANLAB.UlLastMcsTable": "ul_last_mcs_table",
    **{f"RANLAB.{direction}{kind}PrbSymbols": f"{direction.lower()}_{kind.lower()}_prb_symbols_total"
       for direction in ("Dl", "Ul") for kind in ("New", "Retx")},
    **{f"RANLAB.{direction}{kind}TbBytes": f"{direction.lower()}_{kind.lower()}_tb_bytes_total"
       for direction in ("Dl", "Ul") for kind in ("New", "Retx")},
    "RANLAB.DlFeedbackSuccess": "dl_feedback_success_total",
    "RANLAB.DlFeedbackFailure": "dl_feedback_failure_total",
    "RANLAB.DlFeedbackTimeout": "dl_feedback_timeout_total",
    "RANLAB.DlFinalFailure": "dl_final_failure_total",
    "RANLAB.DlAck": "dl_ack_total",
    "RANLAB.DlNack": "dl_nack_total",
    "RANLAB.DlDtx": "dl_dtx_total",
    "RANLAB.DlFeedbackUnreliable": "dl_feedback_unreliable_total",
    "RANLAB.DlInitialSuccess": "dl_initial_success_total",
    "RANLAB.DlInitialFailure": "dl_initial_failure_total",
    "RANLAB.UlCrcPass": "ul_crc_pass_total",
    "RANLAB.UlCrcFail": "ul_crc_fail_total",
    "RANLAB.UlInitialPass": "ul_initial_pass_total",
    "RANLAB.UlInitialFail": "ul_initial_fail_total",
    "RANLAB.UlFeedbackMissing": "ul_feedback_missing_total",
    "RANLAB.UlFinalFailure": "ul_final_failure_total",
    **{f"RANLAB.{direction}Round{index}": f"{direction.lower()}_round_{index}_total"
       for direction in ("Dl", "Ul") for index in range(4)},
    **{f"RANLAB.{direction}Mcs{index:02d}": f"{direction.lower()}_mcs_{index:02d}_total"
       for direction in ("Dl", "Ul") for index in range(32)},
    **{f"RANLAB.DlRlcDelayBin{index:02d}": f"dl_rlc_delay_bin_{index:02d}_total"
       for index in range(12)},
}
NEURAL_CONSUMED = re.compile(
    r"RANLAB_NEURAL_CONSUMED request_id=(\S+) model_version=(\S+) "
    r"input_timestamp=(\S+) action=(\{[^\n]+\})")
ACTION_CHUNK_COMPLETE = re.compile(r"RANLAB_XAPP_CHUNK_COMPLETE chunk=(\d+) rows=(\d+)")


def latest_completed_action_chunk(text):
    """Return the newest completed bounded-action xApp chunk, if present."""
    chunks = [int(match.group(1)) for match in ACTION_CHUNK_COMPLETE.finditer(text)]
    return max(chunks) if chunks else None


def parse_neural_control_log(text):
    """Return recommendations that the C xApp confirms it consumed."""
    events = []
    for line in text.splitlines():
        match = NEURAL_CONSUMED.search(line)
        if not match:
            continue
        request_id, model_version, timestamp, action = match.groups()
        try:
            action = json.loads(action)
        except json.JSONDecodeError:
            continue
        if set(action) != {"dl_max_mcs", "ul_max_mcs", "dl_harq_round_max",
                           "ul_harq_round_max", "min_grant_prb"}:
            continue
        events.append({"request_id": request_id, "model_version": model_version,
                       "input_timestamp": timestamp, "action": action})
    return events


def parse_rc_control_log(text, trial_id):
    """Read xApp action/readback/window evidence and make timestamped joins."""
    requests, acknowledgements, windows = {}, {}, []
    for line in text.splitlines():
        for marker, target in (("RANLAB_RC_ACTION ", requests), ("RANLAB_RC_ACK ", acknowledgements)):
            at = line.find(marker)
            if at >= 0:
                values = dict(CONTROL_KV.findall(line[at + len(marker):]))
                if "epoch" in values:
                    target[values["epoch"]] = values
        at = line.find("RANLAB_RC_WINDOW ")
        if at >= 0:
            values = dict(CONTROL_KV.findall(line[at + len("RANLAB_RC_WINDOW "):]))
            if {"epoch", "measurement_start", "end", "settle_start", "settle_end"} <= values.keys():
                windows.append(values)
    events = []
    time_windows = []
    for window in windows:
        epoch_id = window["epoch"]
        request = requests.get(epoch_id, {})
        ack = acknowledgements.get(epoch_id, {})
        try:
            start, end = _unix(window["measurement_start"]), _unix(window["end"])
            settle_start, settle_end = _unix(window["settle_start"]), _unix(window["settle_end"])
        except (KeyError, ValueError):
            continue
        effective = {"dl_max_mcs": int(ack["effective_dl_mcs"]),
                     "ul_max_mcs": int(ack["effective_ul_mcs"]),
                     "dl_harq_round_max": int(ack["effective_dl_harq"]),
                     "ul_harq_round_max": int(ack["effective_ul_harq"]),
                     "min_grant_prb": int(ack["effective_min_grant_prb"])}
        requested = {"dl_max_mcs": int(request["dl_max_mcs"]),
                     "ul_max_mcs": int(request["ul_max_mcs"]),
                     "dl_harq_round_max": int(request["dl_harq_round_max"]),
                     "ul_harq_round_max": int(request["ul_harq_round_max"]),
                     "min_grant_prb": int(request["min_grant_prb"])}
        events.append({"schema_version": 1, "record_type": "e2_rc_control_epoch",
                       "trial_id": trial_id, "epoch_id": epoch_id, "phase": "dl_measurement",
                       "requested": requested, "effective": effective,
                       "requested_at": request.get("requested_at"),
                       "acknowledged_at": ack.get("acknowledged_at"),
                       "applied_at": ack.get("applied_at"), "status": int(ack["status"]),
                       "settle_start": settle_start, "settle_end": settle_end,
                       "start": start, "end": end})
        time_windows.append({"phase": "dl_measurement", "start": start, "end": end,
                             "epoch_id": epoch_id})
    return events, time_windows


def _time(value):
    if not value:
        return datetime.now(timezone.utc).isoformat()
    return datetime.fromisoformat(value.replace("Z", "+00:00")).isoformat()


def _unix(timestamp):
    return datetime.fromisoformat(timestamp.replace("Z", "+00:00")).timestamp()


def parse_flexric_log(text, trial_id, bandwidth_rb=106, model_versions=None, windows=()):
    """Parse the native monitor xApp output; preserve each indication verbatim."""
    indications = []
    current = None
    current_ue = None
    raw_lines = []

    def flush_ue():
        nonlocal current_ue
        if current is not None and current_ue is not None:
            current["ues"].append(current_ue)
        current_ue = None

    def flush():
        nonlocal current, raw_lines
        if current is None:
            return
        flush_ue()
        current["raw_lines"] = raw_lines
        indications.append(current)
        current = None
        raw_lines = []

    for raw in text.splitlines():
        match = TIMESTAMP.match(raw)
        stamp, line = (match.group(1), match.group(2)) if match else (None, raw)
        if "KPM ind_msg latency" in line:
            flush()
            current = {"timestamp": _time(stamp), "timestamp_observed": stamp is not None,
                       "ues": [], "cell_measurements": {},
                       "latency_line": line.strip()}
            raw_lines = [raw]
            continue
        if current is None:
            continue
        raw_lines.append(raw)
        if line.startswith("UE ID type"):
            flush_ue()
            current_ue = {"ran_ue_id": None, "measurements": {}}
            continue
        ue_match = UE_ID.search(line)
        if ue_match and current_ue is not None:
            current_ue["ran_ue_id"] = int(ue_match.group(1), 16)
            continue
        measurement = MEASUREMENT.match(line.strip())
        if measurement:
            name, raw_value, unit = measurement.groups()
            item = {"value": float(raw_value), "unit": unit.strip() or None}
            if current_ue is None:
                current["cell_measurements"][name] = item
            else:
                current_ue["measurements"][name] = item
    flush()

    ue_ids = sorted({ue["ran_ue_id"] for ind in indications for ue in ind["ues"]
                     if ue["ran_ue_id"] is not None})
    logical_ids = {ran_id: f"ue{index}" for index, ran_id in enumerate(ue_ids, 1)}
    first_time = min((_unix(ind["timestamp"]) for ind in indications), default=None)
    ue_records, cell_records = [], []
    research_intervals = ResearchIntervalTracker()
    for indication in indications:
        stamp = indication["timestamp"]
        when = _unix(stamp)
        window = next((item for item in windows if item["start"] <= when < item["end"]), None)
        phase = window["phase"] if window else "startup_or_idle"
        phase_time = max(0.0, when - window["start"]) if window else None
        trial_time = max(0.0, when - first_time) if first_time is not None else None
        per_ue = []
        for ue in indication["ues"]:
            measurements = ue["measurements"]
            def value(prefix):
                return next((item["value"] for name, item in measurements.items()
                             if name == prefix), None)

            dl_kbps, ul_kbps = value("DRB.UEThpDl"), value("DRB.UEThpUl")
            rsrp, sinr = value("L1M.SS-RSRP"), value("MR.NRScSSSINR")
            research = {}
            for raw_name, canonical in RESEARCH_MEASUREMENTS.items():
                raw = value(raw_name)
                # The private measurements are unsigned 32-bit integers.
                research[canonical] = (int(raw) if raw is not None and raw.is_integer()
                                       and 0 <= raw <= 0xffffffff else None)
            logical_id = logical_ids.get(ue["ran_ue_id"])
            record = {
                "schema_version": 2, "record_type": "ue", "trial_id": trial_id,
                "timestamp": stamp, "trial_time_s": trial_time, "phase": phase,
                "phase_time_s": phase_time, "cell_id": "gnb0-cell0",
                "ue": {"logical_id": logical_id or "ue_unknown", "rnti": None,
                       "cu_ue_id": None, "in_sync": None},
                "radio_measurements": {"ssb_rsrp_dbm": rsrp, "ssb_sinr_db": sinr,
                    "power_headroom_db": None, "pcmax_dbm": None, "pusch_snr_db": None},
                "csi": {"cqi": None, "ri": None, "pmi": None, "ul_ri": None, "tpmi": None},
                "dl": None, "ul": None, "buffer": {"total_bytes": None, "lcid_bytes": {},
                    "tx_bytes": None, "rx_bytes": None},
                "mac_goodput_mbps": {"dl": None if dl_kbps is None else dl_kbps / 1000.0,
                    "ul": None if ul_kbps is None else ul_kbps / 1000.0, "kind": "e2_kpm_ue_throughput"},
                "availability": {"dl": dl_kbps is not None, "ul": ul_kbps is not None,
                                  "buffer": False},
                "counter_epoch": 0, "counter_reset": False,
                "e2": {"ran_ue_id": ue["ran_ue_id"], "measurements": measurements,
                       "research": research, "timestamp_observed": indication["timestamp_observed"],
                       "service_model": "E2SM-KPM", **(model_versions or {})},
            }
            record["e2"]["research_interval"] = research_intervals.add(record)
            ue_records.append(record)
            per_ue.append(record)
        cell_metrics = indication["cell_measurements"]
        def cell_value(prefix):
            return next((item["value"] for name, item in cell_metrics.items()
                         if name == prefix), None)
        dl_pct, ul_pct = cell_value("RRU.PrbTotDl"), cell_value("RRU.PrbTotUl")
        dl_rates = [record["mac_goodput_mbps"]["dl"] for record in per_ue
                    if record["mac_goodput_mbps"]["dl"] is not None]
        ul_rates = [record["mac_goodput_mbps"]["ul"] for record in per_ue
                    if record["mac_goodput_mbps"]["ul"] is not None]
        cell_records.append({"schema_version": 2, "record_type": "cell", "trial_id": trial_id,
            "timestamp": stamp, "trial_time_s": trial_time, "phase": phase, "phase_time_s": phase_time,
            "cell_id": "gnb0-cell0",
            "scheduler": {"active_ues": len(per_ue), "dl_total_prbs": bandwidth_rb,
                "ul_total_prbs": bandwidth_rb, "dl_used_prbs": None, "ul_used_prbs": None,
                "dl_prb_utilization": None if dl_pct is None else dl_pct / 100.0,
                "ul_prb_utilization": None if ul_pct is None else ul_pct / 100.0},
            "aggregate_goodput_mbps": {"dl": sum(dl_rates) if len(dl_rates) == len(per_ue) and dl_rates else None,
                                        "ul": sum(ul_rates) if len(ul_rates) == len(per_ue) and ul_rates else None},
            "availability": {"dl_used_prbs": False, "ul_used_prbs": False,
                             "dl_prb_utilization": dl_pct is not None,
                             "ul_prb_utilization": ul_pct is not None},
            "e2": {"measurements": cell_metrics, "service_model": "E2SM-KPM",
                   **(model_versions or {})}})
    return indications, ue_records, cell_records


def latest_indication_ue_count(text: str) -> int | None:
    """Return the latest UE-scoped KPM report's UE count.

    FlexRIC/OAI alternate UE-scoped and cell-only KPM report styles. The latter
    legitimately contain no UE records, so they must not be treated as an
    attached-UE loss by the continuous-run health monitor.
    """
    indications, _, _ = parse_flexric_log(text, "health-check")
    for indication in reversed(indications):
        ue_ids = {ue["ran_ue_id"] for ue in indication["ues"]
                  if ue.get("ran_ue_id") is not None}
        if ue_ids:
            return len(ue_ids)
    return None
