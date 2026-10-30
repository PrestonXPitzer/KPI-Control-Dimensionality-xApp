#!/usr/bin/env python3
"""Check a captured trial for a limited set of M1 telemetry evidence.

This is a smoke gate for the listed measurements, not proof that M1 is complete
or that traffic, control, scheduler timing, or missing measurements are valid.
"""
import argparse
import json
from collections import defaultdict
from pathlib import Path


def check(directory, expected_ues, require_ul=False, require_final_failure=False,
          require_ul_crc_failure=False, require_dl_dtx=False,
          require_dl_unreliable=False):
    directory = Path(directory)
    result = json.loads((directory / "result.json").read_text())
    records = [json.loads(line) for line in (directory / "ue-kpis.jsonl").read_text().splitlines() if line]
    by_identity = defaultdict(list)
    by_report = defaultdict(set)
    ul_crc_failures_by_identity = defaultdict(int)
    final_failures_by_identity = defaultdict(lambda: {"dl_final_failure": 0,
                                                      "ul_final_failure": 0})
    dl_feedback_counts_by_identity = defaultdict(lambda: {"dl_dtx": 0,
                                                           "dl_feedback_unreliable": 0})
    for row in records:
        e2 = row.get("e2", {})
        research = e2.get("research", {})
        identity = (e2.get("ran_ue_id"), research.get("rnti"), research.get("ue_generation"))
        interval = e2.get("research_interval", {})
        if (row.get("phase") == "ul_measurement" and e2.get("timestamp_observed") is True
                and all(type(value) is int for value in identity)
                and interval.get("status") == "valid"):
            ul_crc_failures_by_identity[identity] += (
                interval.get("counter_deltas", {}).get("ul_crc_fail") or 0)
        if (e2.get("timestamp_observed") is True
                and all(type(value) is int for value in identity)
                and interval.get("status") == "valid"):
            for counter in final_failures_by_identity[identity]:
                final_failures_by_identity[identity][counter] += (
                    interval.get("counter_deltas", {}).get(counter) or 0)
            for counter in dl_feedback_counts_by_identity[identity]:
                dl_feedback_counts_by_identity[identity][counter] += (
                    interval.get("counter_deltas", {}).get(counter) or 0)
        if row.get("phase") != "dl_measurement":
            continue
        if e2.get("timestamp_observed") is not True:
            continue
        if all(type(value) is int for value in identity):
            by_identity[identity].append(row)
            by_report[row.get("timestamp")].add(identity)
    checks = {"trial_succeeded": result.get("status") == "passed",
              "distinct_ue_contexts": len(by_identity) >= expected_ues,
              "simultaneous_ues": any(len(ues) >= expected_ues for ues in by_report.values())}
    traffic = result.get("traffic", {})
    details = {}
    all_mcs_match_grants = True
    all_delay_histograms_observed = True
    for identity, rows in sorted(by_identity.items()):
        intervals = [row["e2"].get("research_interval", {}) for row in rows]
        snapshots = [row["e2"]["research"] for row in rows]
        positive_grants = sum((interval.get("counter_deltas", {}).get("dl_round_0") or 0)
                              for interval in intervals)
        valid = [sample.get("dl_rlc_buffer_bytes") for sample in snapshots
                 if sample.get("dl_rlc_buffer_bytes") is not None]
        valid_intervals = [item.get("counter_deltas", {}) for item in intervals
                           if item.get("status") == "valid"]

        def histogram_matches_grants(direction):
            for delta in valid_intervals:
                mcs = [delta.get(f"{direction}_mcs_{index:02d}") for index in range(32)]
                grants = [delta.get(f"{direction}_round_{index}") for index in range(4)]
                if any(type(value) is not int for value in mcs + grants):
                    return False
                if sum(mcs) != sum(grants):
                    return False
            return bool(valid_intervals)

        dl_mcs_match = histogram_matches_grants("dl")
        ul_mcs_match = histogram_matches_grants("ul")
        delay_histogram_count = sum(
            delta.get(f"dl_rlc_delay_bin_{index:02d}") or 0
            for delta in valid_intervals for index in range(12))
        all_mcs_match_grants &= dl_mcs_match and ul_mcs_match
        all_delay_histograms_observed &= delay_histogram_count > 0
        details[str(identity)] = {"samples": len(rows), "valid_queue_samples": len(valid),
                                  "queue_changed": len(set(valid)) > 1,
                                  "dl_new_grants": positive_grants,
                                  "mcs_samples": sum(sample.get("dl_last_mcs") is not None
                                                     for sample in snapshots),
                                  "valid_intervals": len(valid_intervals),
                                  "dl_mcs_bins_match_grants": dl_mcs_match,
                                  "ul_mcs_bins_match_grants": ul_mcs_match,
                                  "dl_rlc_delay_histogram_count": delay_histogram_count}
        details[str(identity)]["dl_final_failures"] = final_failures_by_identity.get(
            identity, {}).get("dl_final_failure", 0)
        details[str(identity)]["ul_final_failures"] = final_failures_by_identity.get(
            identity, {}).get("ul_final_failure", 0)
        details[str(identity)]["ul_crc_failures"] = ul_crc_failures_by_identity.get(identity, 0)
        details[str(identity)].update(dl_feedback_counts_by_identity.get(
            identity, {"dl_dtx": 0, "dl_feedback_unreliable": 0}))
        if require_ul:
            ul_grants = sum((delta.get(f"ul_round_{index}") or 0)
                            for delta in valid_intervals for index in range(4))
            valid_bsr = [sample for sample in snapshots
                         if type(sample.get("ul_bsr_estimate_bytes")) is int
                         and type(sample.get("ul_bsr_age_ms")) is int]
            ul_crc_events = sum(
                (delta.get("ul_crc_pass") or 0) + (delta.get("ul_crc_fail") or 0)
                for delta in valid_intervals)
            flow = traffic.get(f"ue{identity[0]}_ul_measurement", {})
            details[str(identity)].update({
                "valid_bsr_samples": len(valid_bsr),
                "ul_grants": ul_grants,
                "ul_crc_events": ul_crc_events,
                "ul_receiver_bytes": flow.get("receiver_bytes"),
            })
    active = [item for item in details.values() if item["samples"] >= 2 and
              item["valid_queue_samples"] >= 2 and item["dl_new_grants"] > 0 and item["mcs_samples"] > 0]
    checks["ues_with_queue_and_actual_grants"] = len(active) >= expected_ues
    checks["at_least_one_queue_changed"] = any(item["queue_changed"] for item in active)
    checks["mcs_histograms_match_grants"] = len(by_identity) >= expected_ues and all_mcs_match_grants
    checks["dl_rlc_delay_histograms_observed"] = (len(by_identity) >= expected_ues and
                                                   all_delay_histograms_observed)
    if require_ul:
        ul_active = [item for item in details.values() if item.get("valid_bsr_samples", 0) > 0
                     and item.get("ul_grants", 0) > 0 and item.get("ul_crc_events", 0) > 0
                     and type(item.get("ul_receiver_bytes")) is int
                     and item["ul_receiver_bytes"] > 0]
        checks["ues_with_bsr_grants_crc_and_ul_traffic"] = len(ul_active) >= expected_ues
    if require_final_failure:
        checks["terminal_harq_failure_observed"] = any(
            item["dl_final_failures"] + item["ul_final_failures"] > 0
            for item in details.values())
    if require_ul_crc_failure:
        checks["ul_crc_failure_observed"] = any(
            item.get("ul_crc_failures", 0) > 0 for item in details.values())
    if require_dl_dtx:
        checks["dl_dtx_observed"] = any(item.get("dl_dtx", 0) > 0
                                         for item in details.values())
    if require_dl_unreliable:
        checks["dl_feedback_unreliable_observed"] = any(
            item.get("dl_feedback_unreliable", 0) > 0 for item in details.values())
    return {"status": "passed" if all(checks.values()) else "failed", "checks": checks,
            "ue_contexts": details,
            "scope": "Limited captured-telemetry smoke check; not complete M1 validation.",
            "ul_required": require_ul,
            "final_failure_required": require_final_failure}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial_directory")
    parser.add_argument("--expected-ues", type=int, default=6)
    parser.add_argument("--require-ul", action="store_true",
                        help="require per-UE BSR, UL grant/CRC, and receiver-traffic evidence")
    parser.add_argument("--require-final-failure", action="store_true",
                        help="require at least one terminal DL or UL HARQ discard")
    parser.add_argument("--require-ul-crc-failure", action="store_true",
                        help="require at least one observed UL CRC failure")
    parser.add_argument("--require-dl-dtx", action="store_true",
                        help="require at least one observed DL HARQ DTX")
    parser.add_argument("--require-dl-unreliable", action="store_true",
                        help="require at least one unreliable DL HARQ feedback event")
    args = parser.parse_args()
    if args.expected_ues < 1:
        parser.error("--expected-ues must be positive")
    report = check(args.trial_directory, args.expected_ues, require_ul=args.require_ul,
                   require_final_failure=args.require_final_failure,
                   require_ul_crc_failure=args.require_ul_crc_failure,
                   require_dl_dtx=args.require_dl_dtx,
                   require_dl_unreliable=args.require_dl_unreliable)
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
