"""Check captured E2 RLC arrival counters against per-UE traffic artifacts."""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path

from .deployment import ue_service_names
from .metrics import ue_rnti_mapping


def check_isolation(directory, expected_ues=6):
    """Compare RNTI-scoped E2 counters to each service's iperf receiver bytes.

    The 0.6-1.5 range is a smoke criterion for the provided finite-duration
    scenario, not an assertion that RLC arrivals always equal delivered IP
    bytes. The first KPM interval may start before the measurement phase.
    """
    directory = Path(directory)
    result = json.loads((directory / "result.json").read_text())
    services = ue_service_names(expected_ues)
    logs = {name: (directory / f"{name}.log").read_text() for name in services}
    by_rnti = ue_rnti_mapping(logs, services)
    rows = defaultdict(list)
    for line in (directory / "ue-kpis.jsonl").read_text().splitlines():
        record = json.loads(line)
        if record.get("phase") != "dl_measurement":
            continue
        e2 = record.get("e2", {})
        research = e2.get("research", {})
        key = (e2.get("ran_ue_id"), research.get("rnti"), research.get("ue_generation"))
        if all(type(value) is int for value in key):
            rows[key].append(e2.get("research_interval", {}))
    result_rows = {}
    for index, service in enumerate(services, 1):
        logical = f"ue{index}"
        mapped = [int(rnti, 16) for rnti, ue in by_rnti.items() if ue == logical]
        matches = [key for key in rows if len(mapped) == 1 and key[1] == mapped[0]]
        intervals = rows[matches[0]] if len(matches) == 1 else []
        deltas = [r.get("counter_deltas", {}).get("dl_rlc_arrival_bytes") for r in intervals]
        valid_deltas = [value for value in deltas if type(value) is int and value >= 0]
        receiver = result.get("traffic", {}).get(f"ue{index}_dl_measurement", {}).get("receiver_bytes")
        arrival = sum(valid_deltas) if len(valid_deltas) >= 2 else None
        ratio = arrival / receiver if arrival is not None and type(receiver) is int and receiver > 0 else None
        result_rows[service] = {"rnti": mapped[0] if len(mapped) == 1 else None,
                                "e2_context": matches[0] if len(matches) == 1 else None,
                                "valid_intervals": len(valid_deltas), "rlc_arrival_bytes": arrival,
                                "iperf_receiver_bytes": receiver, "arrival_receiver_ratio": ratio,
                                "passed": ratio is not None and 0.6 <= ratio <= 1.5}
    distinct = len(by_rnti) == expected_ues and len({item["rnti"] for item in result_rows.values()}) == expected_ues
    ok = result.get("status") == "passed" and distinct and all(item["passed"] for item in result_rows.values())
    return {"status": "passed" if ok else "failed", "distinct_service_rntis": distinct,
            "per_ue": result_rows,
            "scope": "Traffic correlation smoke evidence, not proof of all telemetry isolation or M1 completion."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial_directory")
    parser.add_argument("--expected-ues", type=int, default=6)
    args = parser.parse_args()
    if args.expected_ues < 1:
        parser.error("--expected-ues must be positive")
    report = check_isolation(args.trial_directory, args.expected_ues)
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
