#!/usr/bin/env python3
"""Audit captured telemetry against the live M1 telemetry requirements.

This checks presence, interval consistency, controlled-traffic variation, and
per-UE separation. It does not establish accuracy against external PHY or
delay ground truth, nor does it exercise a bearer reestablishment event.
"""
import argparse
import json
from collections import defaultdict
from pathlib import Path


def audit(directory, expected_ues=6):
    directory = Path(directory)
    result = json.loads((directory / "result.json").read_text())
    traffic = result.get("traffic", {})
    manifest_path = directory / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    config = manifest.get("config", {})
    configured_traffic = config.get("traffic", {})
    rows = [json.loads(line) for line in (directory / "ue-kpis.jsonl").read_text().splitlines()
            if line]
    contexts = defaultdict(list)
    report_contexts = defaultdict(set)
    all_intervals = []
    for row in rows:
        e2 = row.get("e2", {})
        research = e2.get("research", {})
        interval = e2.get("research_interval", {})
        identity = (e2.get("ran_ue_id"), research.get("rnti"), research.get("ue_generation"))
        if (row.get("phase") == "dl_measurement" and e2.get("timestamp_observed") is True
                and all(type(value) is int for value in identity)):
            contexts[identity].append(row)
            report_contexts[row.get("timestamp")].add(identity)
        if interval.get("status") == "valid" and all(type(value) is int for value in identity):
            all_intervals.append((identity, row, interval))

    checks = {
        "trial_passed": result.get("status") == "passed",
        "six_distinct_ue_contexts": len(contexts) >= expected_ues,
        "six_simultaneous_ues": any(len(group) >= expected_ues for group in report_contexts.values()),
        "source_rates_and_scheduler_policy_recorded": (
            type(configured_traffic.get("dl", {}).get("offered_rate_mbps")) in (int, float)
            and type(configured_traffic.get("ul", {}).get("offered_rate_mbps")) in (int, float)
            and isinstance(config.get("scheduler", {}).get("policy"), str)
            and bool(config.get("scheduler", {}).get("policy"))),
    }
    per_ue = {}
    snapshot_fields = (
        "dl_queue_bytes", "dl_rlc_buffer_bytes", "dl_rlc_hol_us",
        "ul_bsr_estimate_bytes", "ul_bsr_age_ms", "dl_outstanding_tb_bytes",
        "dl_last_mcs", "ul_last_mcs", "dl_last_mcs_table", "ul_last_mcs_table",
        "rlc_bearer_generation",
    )
    delta_fields = (
        "dl_opportunities", "dl_eligible", "ul_opportunities", "ul_eligible",
        "dl_new_prbs", "dl_retx_prbs", "ul_new_prbs", "ul_retx_prbs",
        "dl_new_prb_symbols", "dl_retx_prb_symbols", "ul_new_prb_symbols", "ul_retx_prb_symbols",
        "dl_new_tb_bytes", "dl_retx_tb_bytes", "ul_new_tb_bytes", "ul_retx_tb_bytes",
        "dl_initial_success", "dl_initial_failure", "dl_ack", "dl_nack", "dl_dtx",
        "dl_final_failure", "ul_initial_pass", "ul_initial_fail", "ul_crc_pass",
        "ul_crc_fail", "ul_final_failure", "dl_rlc_arrival_bytes", "dl_rlc_delivered_bytes",
    )
    mcs_consistent = True
    candidate_counts_valid = True
    all_generation_present = True
    queue_varies = True
    hol_observed = True
    delay_observed = True
    for identity, ue_rows in sorted(contexts.items()):
        snapshots = [row["e2"]["research"] for row in ue_rows]
        valid = [row["e2"]["research_interval"] for row in ue_rows
                 if row["e2"]["research_interval"].get("status") == "valid"]
        complete_counts = []
        for row in ue_rows:
            interval = row["e2"]["research_interval"]
            if interval.get("status") != "valid":
                continue
            deltas = interval.get("counter_deltas", {})
            complete_counts.append(all(type(deltas.get(name)) is int for name in delta_fields))
            for direction in ("dl", "ul"):
                mcs = [deltas.get(f"{direction}_mcs_{index:02d}") for index in range(32)]
                rounds = [deltas.get(f"{direction}_round_{index}") for index in range(4)]
                if (any(type(value) is not int for value in mcs + rounds)
                        or sum(mcs) != sum(rounds)):
                    mcs_consistent = False
                unscheduled = interval.get("eligible_not_scheduled", {}).get(direction)
                if type(unscheduled) is not int or unscheduled < 0:
                    candidate_counts_valid = False
        generations = {sample.get("rlc_bearer_generation") for sample in snapshots
                       if type(sample.get("rlc_bearer_generation")) is int}
        all_generation_present &= len(generations) == 1 and len(generations) > 0
        queue_values = [sample.get("dl_rlc_buffer_bytes") for sample in snapshots
                        if type(sample.get("dl_rlc_buffer_bytes")) is int]
        queue_changed = len(set(queue_values)) > 1
        queue_varies &= queue_changed
        snapshot_availability = {
            name: sum(type(sample.get(name)) is int for sample in snapshots)
            for name in snapshot_fields
        }
        required_snapshot_fields = (
            "dl_queue_bytes", "dl_rlc_buffer_bytes", "ul_bsr_estimate_bytes",
            "ul_bsr_age_ms", "dl_outstanding_tb_bytes", "dl_last_mcs",
            "ul_last_mcs", "dl_last_mcs_table", "ul_last_mcs_table",
            "rlc_bearer_generation",
        )
        snapshots_complete = all(snapshot_availability[name] > 0
                                 for name in required_snapshot_fields)
        queue_changes = [row["e2"]["research_interval"].get("queue_changes_bytes", {}).get(
                         "dl_rlc_buffer_bytes") for row in ue_rows
                         if row["e2"]["research_interval"].get("status") == "valid"]
        queue_deltas_valid = bool(queue_changes) and all(type(value) is int for value in queue_changes)
        queue_growth_observed = queue_deltas_valid and any(value != 0 for value in queue_changes)
        hol_values = [sample.get("dl_rlc_hol_us") for sample in snapshots
                      if type(sample.get("dl_rlc_hol_us")) is int]
        hol_observed &= bool(hol_values)
        delay_bins = sum((item.get("counter_deltas", {}).get(f"dl_rlc_delay_bin_{index:02d}") or 0)
                         for item in valid for index in range(12))
        delay_observed &= delay_bins > 0
        traffic_rows = [traffic.get(f"ue{identity[0]}_{direction}_measurement", {})
                        for direction in ("dl", "ul")]
        traffic_ok = all(type(item.get("receiver_bytes")) is int and item["receiver_bytes"] > 0
                         for item in traffic_rows)
        per_ue[str(identity)] = {
            "intervals": len(valid),
            "counter_complete_intervals": sum(complete_counts),
            "queue_changed": queue_changed,
            "snapshot_fields_populated": snapshots_complete,
            "queue_delta_intervals": sum(type(value) is int for value in queue_changes),
            "queue_growth_observed": queue_growth_observed,
            "hol_samples": len(hol_values),
            "delay_histogram_count": delay_bins,
            "rlc_bearer_generations": sorted(generations),
            "dl_receiver_bytes": traffic_rows[0].get("receiver_bytes"),
            "ul_receiver_bytes": traffic_rows[1].get("receiver_bytes"),
            "traffic_paths_populated": traffic_ok,
        }
    checks.update({
        "per_ue_buffer_scheduler_and_harq_counters": (
            len(per_ue) >= expected_ues
            and all(item["intervals"] > 0
                    and item["counter_complete_intervals"] == item["intervals"]
                    for item in per_ue.values())),
        "required_queue_bsr_outstanding_and_mcs_snapshots": len(per_ue) >= expected_ues
            and all(item["snapshot_fields_populated"] for item in per_ue.values()),
        "mcs_histograms_equal_grant_rounds": mcs_consistent,
        "candidate_opportunity_deltas_consistent": candidate_counts_valid,
        "queue_changes_for_every_ue": queue_varies,
        "queue_growth_deltas_for_every_ue": len(per_ue) >= expected_ues
            and all(item["queue_delta_intervals"] == item["intervals"]
                    and item["queue_growth_observed"] for item in per_ue.values()),
        "hol_and_delay_histograms_observed_for_every_ue": hol_observed and delay_observed,
        "rlc_generation_observed_stable_for_every_ue": all_generation_present,
        "per_ue_dl_ul_traffic_completed": len(per_ue) >= expected_ues
            and all(item["traffic_paths_populated"] for item in per_ue.values()),
    })

    totals = defaultdict(int)
    for _, row, interval in all_intervals:
        deltas = interval.get("counter_deltas", {})
        for name, value in deltas.items():
            if type(value) is int:
                totals[name] += value
    requirements = {
        "dl_initial_success": totals["dl_initial_success"] > 0,
        "dl_initial_failure": totals["dl_initial_failure"] > 0,
        "dl_ack": totals["dl_ack"] > 0,
        "dl_nack": totals["dl_nack"] > 0,
        "dl_dtx": totals["dl_dtx"] > 0,
        "ul_crc_pass": totals["ul_crc_pass"] > 0,
        "ul_crc_fail": totals["ul_crc_fail"] > 0,
        "dl_terminal_failure": totals["dl_final_failure"] > 0,
        "ul_terminal_failure": totals["ul_final_failure"] > 0,
        "dl_retransmission_resources": totals["dl_retx_prb_symbols"] > 0
            and totals["dl_retx_tb_bytes"] > 0,
        "ul_retransmission_resources": totals["ul_retx_prb_symbols"] > 0
            and totals["ul_retx_tb_bytes"] > 0,
        "dl_rlc_arrival_and_delivery": totals["dl_rlc_arrival_bytes"] > 0
            and totals["dl_rlc_delivered_bytes"] > 0,
    }
    checks["required_harq_feedback_and_resource_events"] = all(requirements.values())
    dl_round_zero = totals["dl_round_0"]
    ul_round_zero = totals["ul_round_0"]
    dl_initial_resolved = totals["dl_initial_success"] + totals["dl_initial_failure"]
    ul_initial_resolved = totals["ul_initial_pass"] + totals["ul_initial_fail"]
    dl_final_resolved = totals["dl_feedback_success"] + totals["dl_final_failure"]
    ul_final_resolved = totals["ul_crc_pass"] + totals["ul_final_failure"]
    checks["harq_resolved_counts_do_not_exceed_attempts"] = (
        dl_initial_resolved <= dl_round_zero
        and ul_initial_resolved <= ul_round_zero
        and dl_final_resolved <= dl_round_zero
        and ul_final_resolved <= ul_round_zero)
    checks["dl_failure_feedback_breakdown_consistent"] = (
        totals["dl_feedback_failure"] == totals["dl_nack"] + totals["dl_dtx"]
        + totals["dl_feedback_unreliable"] + totals["dl_feedback_timeout"])
    checks["resolved_failure_ratios_available"] = (
        totals["dl_initial_success"] + totals["dl_initial_failure"] > 0
        and totals["ul_initial_pass"] + totals["ul_initial_fail"] > 0
        and totals["dl_feedback_success"] + totals["dl_final_failure"] > 0
        and totals["ul_crc_pass"] + totals["ul_final_failure"] > 0)
    ratios = {
        "dl_initial_failure_rate": totals["dl_initial_failure"] /
            (totals["dl_initial_success"] + totals["dl_initial_failure"])
            if totals["dl_initial_success"] + totals["dl_initial_failure"] else None,
        "ul_initial_failure_rate": totals["ul_initial_fail"] /
            (totals["ul_initial_pass"] + totals["ul_initial_fail"])
            if totals["ul_initial_pass"] + totals["ul_initial_fail"] else None,
        "dl_resolved_final_failure_rate": totals["dl_final_failure"] /
            (totals["dl_feedback_success"] + totals["dl_final_failure"])
            if totals["dl_feedback_success"] + totals["dl_final_failure"] else None,
        "ul_resolved_final_failure_rate": totals["ul_final_failure"] /
            (totals["ul_crc_pass"] + totals["ul_final_failure"])
            if totals["ul_crc_pass"] + totals["ul_final_failure"] else None,
    }
    return {
        "status": "passed" if all(checks.values()) else "failed",
        "checks": checks,
        "event_requirements": requirements,
        "event_totals": dict(totals),
        "resolved_failure_rates": ratios,
        "harq_attempt_accounting": {
            "dl_round_zero_grants": dl_round_zero,
            "dl_initial_resolved": dl_initial_resolved,
            "dl_completed_or_terminal": dl_final_resolved,
            "ul_round_zero_grants": ul_round_zero,
            "ul_initial_resolved": ul_initial_resolved,
            "ul_completed_or_terminal": ul_final_resolved,
        },
        "traffic_and_scheduler_context": {
            "dl_offered_rate_mbps_per_ue": configured_traffic.get("dl", {}).get("offered_rate_mbps"),
            "ul_offered_rate_mbps_per_ue": configured_traffic.get("ul", {}).get("offered_rate_mbps"),
            "scheduler_policy": config.get("scheduler", {}).get("policy"),
            "per_ue_weights": "not configured or applied by this scheduler profile",
        },
        "ue_contexts": per_ue,
        "limitations": [
            "UL arrival bytes are unavailable because the current gNB telemetry path does not expose them.",
            "Opportunity counts are candidate-collection visits, not every physical slot.",
            "Source offered rates come from the traffic manifest, not gNB telemetry.",
            "DL delay histograms have no independent clock ground truth in this capture.",
            "This capture contains no RLC bearer reestablishment edge.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial_directory")
    parser.add_argument("--expected-ues", type=int, default=6)
    args = parser.parse_args()
    if args.expected_ues < 1:
        parser.error("--expected-ues must be positive")
    report = audit(args.trial_directory, args.expected_ues)
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
