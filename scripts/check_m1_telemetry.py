#!/usr/bin/env python3
"""Check a captured trial for a limited set of M1 telemetry evidence.

This is a smoke gate for the listed measurements, not proof that M1 is complete
or that traffic, control, scheduler timing, or missing measurements are valid.
"""
import argparse
import json
from collections import defaultdict
from pathlib import Path


def check(directory, expected_ues):
    directory = Path(directory)
    result = json.loads((directory / "result.json").read_text())
    records = [json.loads(line) for line in (directory / "ue-kpis.jsonl").read_text().splitlines() if line]
    by_identity = defaultdict(list)
    by_report = defaultdict(set)
    for row in records:
        if row.get("phase") != "dl_measurement":
            continue
        e2 = row.get("e2", {})
        if e2.get("timestamp_observed") is not True:
            continue
        research = e2.get("research", {})
        identity = (e2.get("ran_ue_id"), research.get("rnti"), research.get("ue_generation"))
        if all(type(value) is int for value in identity):
            by_identity[identity].append(row)
            by_report[row.get("timestamp")].add(identity)
    checks = {"trial_succeeded": result.get("status") == "passed",
              "distinct_ue_contexts": len(by_identity) >= expected_ues,
              "simultaneous_ues": any(len(ues) >= expected_ues for ues in by_report.values())}
    details = {}
    for identity, rows in sorted(by_identity.items()):
        intervals = [row["e2"].get("research_interval", {}) for row in rows]
        snapshots = [row["e2"]["research"] for row in rows]
        positive_grants = sum((interval.get("counter_deltas", {}).get("dl_round_0") or 0)
                              for interval in intervals)
        valid = [sample.get("dl_rlc_buffer_bytes") for sample in snapshots
                 if sample.get("dl_rlc_buffer_bytes") is not None]
        details[str(identity)] = {"samples": len(rows), "valid_queue_samples": len(valid),
                                  "queue_changed": len(set(valid)) > 1,
                                  "dl_new_grants": positive_grants,
                                  "mcs_samples": sum(sample.get("dl_last_mcs") is not None
                                                     for sample in snapshots)}
    active = [item for item in details.values() if item["samples"] >= 2 and
              item["valid_queue_samples"] >= 2 and item["dl_new_grants"] > 0 and item["mcs_samples"] > 0]
    checks["ues_with_queue_and_actual_grants"] = len(active) >= expected_ues
    checks["at_least_one_queue_changed"] = any(item["queue_changed"] for item in active)
    return {"status": "passed" if all(checks.values()) else "failed", "checks": checks,
            "ue_contexts": details,
            "scope": "Limited captured-telemetry smoke check; not complete M1 validation."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial_directory")
    parser.add_argument("--expected-ues", type=int, default=6)
    args = parser.parse_args()
    if args.expected_ues < 1:
        parser.error("--expected-ues must be positive")
    report = check(args.trial_directory, args.expected_ues)
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
