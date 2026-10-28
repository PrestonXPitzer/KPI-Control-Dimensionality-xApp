"""Version-tolerant parsing of OAI's periodic MAC statistics (not PHY samples)."""
from datetime import datetime
import re

ANSI = re.compile(r"\x1b\[[0-9;]*m")
HEADER = re.compile(r"UE RNTI ([0-9a-fA-F]+).*?\b(in-sync|out-of-sync)\b")
DIRECTION = re.compile(r"UE ([0-9a-fA-F]+): ([du])lsch_rounds ([0-9/]+), [du]lsch_errors (\d+).*?BLER ([\d.eE+-]+) MCS \((\d+)\) (\d+)(?:.*?NPRB (\d+))?(?:.*?SNR ([\d.eE+-]+))?")
GOODPUT = re.compile(r"UE ([0-9a-fA-F]+):.*?goodput DL\s+([\d.]+) UL\s+([\d.]+) Mbps")
BYTES = re.compile(r"UE ([0-9a-fA-F]+):.*?LCID\s+(\d+):?\s+TX\s+(\d+)\s+RX\s+(\d+)")
UE_RNTI = re.compile(r"\bRNTI\s+0x([0-9a-fA-F]+)")


def timestamp(line):
    word = line.split(" ", 1)[0]
    try:
        return datetime.fromisoformat(word.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def phase_at(when, windows):
    if when is not None:
        for window in windows:
            if window["start"] <= when < window["end"]:
                return window["phase"]
    return "startup_or_idle"


def parse_metrics(text, trial_id, windows=()):
    """One record per statistics block, without filling gaps from earlier blocks.

    Docker timestamps are wall-clock capture times. MAC goodput is OAI's EWMA;
    BLER is OAI's estimator, not a ratio recomputed from cumulative counters.
    """
    records = []
    pending = None
    previous = {}
    epochs = {}

    def flush():
        nonlocal pending
        if pending is None:
            return
        rnti = pending["ue_rnti"]
        old = previous.get(rnti, {})
        reset = False
        for direction in ("dl", "ul"):
            current = pending[direction]
            before = old.get(direction)
            if current is not None and before is not None:
                a, b = current["harq_rounds"], before["harq_rounds"]
                reset |= len(a) != len(b) or any(x < y for x, y in zip(a, b)) or current["errors"] < before["errors"]
        if reset:
            epochs[rnti] = epochs.get(rnti, 0) + 1
            old = {}
        pending["counter_reset"] = reset
        pending["counter_epoch"] = epochs.get(rnti, 0)
        previous[rnti] = {d: pending[d] if pending[d] is not None else old.get(d) for d in ("dl", "ul")}
        pending["complete"] = all(pending[d] is not None for d in ("dl", "ul"))
        records.append(pending)
        pending = None

    def start(rnti, line, number):
        nonlocal pending
        when = timestamp(line)
        phase = phase_at(when, windows)
        if pending and (pending["ue_rnti"] != rnti or pending["phase"] != phase):
            flush()
        if pending is None:
            pending = {"schema_version": 1, "trial_id": trial_id, "manifest": "manifest.json",
                       "timestamp": line.split(" ", 1)[0] if when is not None else None,
                       "timestamp_source": "docker_wall_clock" if when is not None else "unavailable",
                       "phase": phase, "ue_rnti": rnti, "in_sync": None,
                       "cu_ue_id": None, "ph_db": None, "pcmax_dbm": None,
                       "dl": None, "ul": None, "mac_goodput_mbps": None, "lcid_bytes": [],
                       "rsrp_dbm": None, "sinr_db": None, "source": "oai-gnb.log",
                       "source_line_start": number, "source_line_end": number}
        pending["source_line_end"] = number

    for number, raw in enumerate(text.splitlines(), 1):
        line = ANSI.sub("", raw)
        header = HEADER.search(line)
        direction = DIRECTION.search(line)
        goodput = GOODPUT.search(line)
        byte_counts = BYTES.search(line)
        if header:
            flush()
            start(header[1].lower(), line, number)
            pending["in_sync"] = header[2] == "in-sync"
            for key, pattern in (("rsrp_dbm", r"average RSRP (-?[\d.]+)"),
                                 ("sinr_db", r"average SINR (-?[\d.]+)")):
                found = re.search(pattern, line)
                if found:
                    pending[key] = float(found[1])
            found = re.search(r"CU-UE-ID\s+(\d+)", line)
            if found:
                pending["cu_ue_id"] = int(found[1])
            found = re.search(r"PH\s+(-?[\d.]+)\s+dB", line)
            if found:
                pending["ph_db"] = float(found[1])
            found = re.search(r"PCMAX\s+(-?[\d.]+)\s+dBm", line)
            if found:
                pending["pcmax_dbm"] = float(found[1])
        elif direction:
            rnti, d, rounds, errors, bler, table, mcs, nprb, snr = direction.groups()
            d += "l"
            if pending and pending[d] is not None:
                flush()
            start(rnti.lower(), line, number)
            pending[d] = {"mcs": int(mcs), "mcs_table": int(table), "bler": float(bler),
                          "harq_rounds": list(map(int, rounds.split("/"))), "errors": int(errors),
                          "allocated_prbs": int(nprb) if nprb is not None else None,
                          "snr_db": float(snr) if snr is not None else None}
        elif goodput:
            start(goodput[1].lower(), line, number)
            pending["mac_goodput_mbps"] = {"dl": float(goodput[2]), "ul": float(goodput[3]), "kind": "oai_ewma"}
            flush()
        elif byte_counts:
            start(byte_counts[1].lower(), line, number)
            pending["lcid_bytes"].append({"lcid": int(byte_counts[2]), "tx": int(byte_counts[3]), "rx": int(byte_counts[4])})
    flush()
    return records


def ue_rnti_mapping(logs, ue_services):
    """Map assigned gNB RNTIs to deterministic UE service order."""
    mapping = {}
    for index, service in enumerate(ue_services, 1):
        for match in UE_RNTI.finditer(logs.get(service, "")):
            rnti = match[1].lower()
            if int(rnti, 16):
                mapping[rnti] = f"ue{index}"
                break
    return mapping


def _phase_time(record, windows):
    when = timestamp(record.get("timestamp", "")) if record.get("timestamp") else None
    for window in windows:
        if when is not None and window["start"] <= when < window["end"]:
            return max(0.0, when - window["start"])
    return None


def _delta(current, previous):
    if current is None or previous is None:
        return None
    if isinstance(current, list):
        if len(current) != len(previous) or any(a < b for a, b in zip(current, previous)):
            return None
        return [a - b for a, b in zip(current, previous)]
    return None if current < previous else current - previous


def build_v2_records(records, trial_id, windows=(), ue_mapping=None, bandwidth_rb=106):
    """Build UE and cell v2 records while retaining the parsed legacy records."""
    ue_mapping = ue_mapping or {}
    first = next((timestamp(r["timestamp"]) for r in records if r.get("timestamp")), None)
    previous = {}
    ue_records = []
    for index, record in enumerate(records):
        rnti = record["ue_rnti"].lower()
        logical_id = ue_mapping.get(rnti, f"ue{index + 1}")
        old = previous.get(rnti)
        reset = record.get("counter_reset", False)

        def direction(name):
            value = record.get(name)
            if value is None:
                return None
            prior = old.get(name) if old else None
            return {"mcs": value["mcs"], "bler": value["bler"],
                    "allocated_prbs": value.get("allocated_prbs"),
                    "harq_rounds_total": value["harq_rounds"],
                    "harq_rounds_delta": None if reset or prior is None else _delta(value["harq_rounds"], prior["harq_rounds"]),
                    "errors_total": value["errors"],
                    "errors_delta": None if reset or prior is None else _delta(value["errors"], prior["errors"]),
                    "snr_db": value.get("snr_db")}

        dl, ul = direction("dl"), direction("ul")
        when = timestamp(record["timestamp"]) if record.get("timestamp") else None
        lcid_bytes, tx_bytes, rx_bytes = {}, 0, 0
        for item in record.get("lcid_bytes", []):
            key = str(item["lcid"])
            lcid_bytes[key] = lcid_bytes.get(key, 0) + item["tx"] + item["rx"]
            tx_bytes += item["tx"]
            rx_bytes += item["rx"]
        goodput = record.get("mac_goodput_mbps") or {}
        ue = {"schema_version": 2, "record_type": "ue", "trial_id": trial_id,
              "timestamp": record.get("timestamp"),
              "trial_time_s": None if first is None or when is None else max(0.0, when - first),
              "phase": record.get("phase"), "phase_time_s": _phase_time(record, windows),
              "cell_id": "gnb0-cell0",
              "ue": {"logical_id": logical_id, "rnti": rnti,
                     "cu_ue_id": record.get("cu_ue_id"), "in_sync": record.get("in_sync")},
              "radio_measurements": {"ssb_rsrp_dbm": record.get("rsrp_dbm"),
                                      "ssb_sinr_db": record.get("sinr_db"),
                                      "power_headroom_db": record.get("ph_db"),
                                      "pcmax_dbm": record.get("pcmax_dbm"),
                                      "pusch_snr_db": None if ul is None else ul.get("snr_db")},
              "csi": {"cqi": None, "ri": None, "pmi": None, "ul_ri": None, "tpmi": None},
              "dl": dl, "ul": ul,
              "buffer": {"total_bytes": tx_bytes + rx_bytes if record.get("lcid_bytes") else None,
                         "lcid_bytes": lcid_bytes,
                         "tx_bytes": tx_bytes if record.get("lcid_bytes") else None,
                         "rx_bytes": rx_bytes if record.get("lcid_bytes") else None},
              "mac_goodput_mbps": {"dl": goodput.get("dl"), "ul": goodput.get("ul"),
                                    "kind": goodput.get("kind", "oai_ewma")},
              "availability": {"dl": dl is not None, "ul": ul is not None,
                               "buffer": bool(record.get("lcid_bytes"))},
              "counter_epoch": record.get("counter_epoch", 0), "counter_reset": reset}
        ue_records.append(ue)
        previous[rnti] = record

    cycles = {}
    for ue in ue_records:
        when = timestamp(ue["timestamp"]) if ue.get("timestamp") else None
        # Lines belonging to one OAI statistics emission are separated by a
        # few hundred microseconds; emissions themselves are seconds apart.
        key = (None if when is None else round(when, 2), ue["phase"])
        cycles.setdefault(key, []).append(ue)
    cell_records = []
    for group in cycles.values():
        ul_alloc = [u["ul"]["allocated_prbs"] for u in group if u.get("ul") and u["ul"].get("allocated_prbs") is not None]
        dl_alloc = [u["dl"]["allocated_prbs"] for u in group if u.get("dl") and u["dl"].get("allocated_prbs") is not None]
        dl_goodput = [u["mac_goodput_mbps"]["dl"] for u in group if u["mac_goodput_mbps"].get("dl") is not None]
        ul_goodput = [u["mac_goodput_mbps"]["ul"] for u in group if u["mac_goodput_mbps"].get("ul") is not None]
        dl_used, ul_used = (sum(dl_alloc) if dl_alloc else None), (sum(ul_alloc) if ul_alloc else None)
        cell_records.append({"schema_version": 2, "record_type": "cell", "trial_id": trial_id,
            "timestamp": group[0].get("timestamp"), "trial_time_s": group[0].get("trial_time_s"),
            "phase": group[0].get("phase"), "phase_time_s": group[0].get("phase_time_s"),
            "cell_id": "gnb0-cell0",
            "scheduler": {"active_ues": len(group), "dl_total_prbs": bandwidth_rb,
                           "ul_total_prbs": bandwidth_rb, "dl_used_prbs": dl_used,
                           "ul_used_prbs": ul_used,
                           "dl_prb_utilization": None if dl_used is None else dl_used / bandwidth_rb,
                           "ul_prb_utilization": None if ul_used is None else ul_used / bandwidth_rb},
            "aggregate_goodput_mbps": {"dl": sum(dl_goodput) if dl_goodput else None,
                                        "ul": sum(ul_goodput) if ul_goodput else None},
            "availability": {"dl_used_prbs": bool(dl_alloc), "ul_used_prbs": bool(ul_alloc),
                             "dl_goodput": len(dl_goodput), "ul_goodput": len(ul_goodput),
                             "ue_observations": len(group)}})
    return ue_records, cell_records
