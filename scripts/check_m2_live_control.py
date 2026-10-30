#!/usr/bin/env python3
"""Verify a successful E2 control run and its observed DL MCS effect."""
import argparse
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path


def _timestamp(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.utcoffset() is None:
        raise ValueError("timestamp must include a timezone")
    return parsed.astimezone(timezone.utc).timestamp()


def check(directory, expected_ues=6, baseline_epoch="baseline-cap",
          target_epoch="binding-dl-cap", target_cap=4):
    directory = Path(directory)
    result = json.loads((directory / "result.json").read_text())
    control = result.get("e2_control", {})
    events = [json.loads(line) for line in (directory / "e2-control-events.jsonl").read_text().splitlines()
              if line]
    rows = [json.loads(line) for line in (directory / "ue-kpis.jsonl").read_text().splitlines()
            if line]
    by_epoch = {event.get("epoch_id"): event for event in events
                if event.get("record_type") == "e2_rc_control_epoch"}
    baseline = by_epoch.get(baseline_epoch)
    target = by_epoch.get(target_epoch)
    checks = {
        "trial_passed_and_cleanly_torn_down": result.get("status") == "passed",
        "e2_control_reported_applied": control.get("status") == "applied"
            and control.get("action") == "Ranlab Style 2 Action 65000",
        "both_epochs_present_once": baseline is not None and target is not None
            and len(by_epoch) == len(events),
        "scheduler_acknowledged_exact_values": False,
        "six_ues_in_each_control_window": False,
        "baseline_selected_mcs_exceeded_target_cap": False,
        "target_selected_mcs_obeyed_cap_for_every_ue": False,
        "baseline_grant_mcs_histogram_exceeded_target_cap": False,
        "target_grant_mcs_histogram_obeyed_cap_for_every_ue": False,
    }
    details = {}
    if baseline is not None and target is not None:
        baseline_requested = baseline.get("requested")
        baseline_effective = baseline.get("effective")
        target_requested = target.get("requested")
        target_effective = target.get("effective")
        action_keys = {"dl_max_mcs", "ul_max_mcs", "dl_harq_round_max",
                       "ul_harq_round_max", "min_grant_prb"}
        baseline_shape = (isinstance(baseline_requested, dict)
                          and isinstance(baseline_effective, dict)
                          and set(baseline_requested) == action_keys
                          and set(baseline_effective) == action_keys)
        target_shape = (isinstance(target_requested, dict)
                        and isinstance(target_effective, dict)
                        and set(target_requested) == action_keys
                        and set(target_effective) == action_keys)
        try:
            baseline_applied_s = _timestamp(baseline["applied_at"])
            target_applied_s = _timestamp(target["applied_at"])
            baseline_ack_s = _timestamp(baseline["acknowledged_at"])
            target_ack_s = _timestamp(target["acknowledged_at"])
        except (AttributeError, KeyError, TypeError, ValueError):
            baseline_applied_s = target_applied_s = baseline_ack_s = target_ack_s = None
        baseline_start, baseline_end = baseline.get("start"), baseline.get("end")
        target_start = target.get("start")
        windows_numeric = all(type(value) in (int, float) for value in
                              (baseline_start, baseline_end, target_start))
        lifecycle_ok = (windows_numeric and baseline_applied_s is not None and target_applied_s is not None
                        and baseline_ack_s is not None and target_ack_s is not None
                        and baseline_applied_s <= baseline_ack_s < baseline_start
                        and target_applied_s <= target_ack_s < target_start
                        and baseline_end <= target_start)
        baseline_ok = (type(baseline.get("status")) is int and baseline.get("status") == 0
                       and baseline_shape
                       and baseline_requested == baseline_effective
                       and baseline_effective.get("dl_max_mcs") > target_cap
                       and lifecycle_ok)
        target_ok = (type(target.get("status")) is int and target.get("status") == 0
                     and target_shape
                     and target_requested == target_effective
                     and target_effective.get("dl_max_mcs") == target_cap
                     and lifecycle_ok)
        checks["scheduler_acknowledged_exact_values"] = baseline_ok and target_ok

        windows = {}
        for name, event in (("baseline", baseline), ("target", target)):
            start, end = event.get("start"), event.get("end")
            if (type(start) not in (int, float) or type(end) not in (int, float)
                    or end <= start):
                continue
            windows[name] = (start, end)
        per_window = {name: defaultdict(list) for name in windows}
        histogram_by_window = {name: defaultdict(list) for name in windows}
        histogram_intervals = {name: defaultdict(int) for name in windows}
        simultaneous = {name: defaultdict(set) for name in windows}
        for row in rows:
            e2 = row.get("e2", {})
            if row.get("phase") != "dl_measurement" or e2.get("timestamp_observed") is not True:
                continue
            try:
                stamp = _timestamp(row["timestamp"])
            except (KeyError, TypeError, ValueError):
                continue
            identity = e2.get("ran_ue_id")
            logical = row.get("ue", {}).get("logical_id")
            mcs = e2.get("research", {}).get("dl_last_mcs")
            if type(identity) is not int or not isinstance(logical, str) or type(mcs) is not int:
                continue
            for name, (start, end) in windows.items():
                if start <= stamp < end:
                    per_window[name][logical].append(mcs)
                    simultaneous[name][row["timestamp"]].add(identity)
                    interval = e2.get("research_interval", {})
                    deltas = interval.get("counter_deltas", {})
                    bins = [deltas.get(f"dl_mcs_{index:02d}") for index in range(32)]
                    if interval.get("status") == "valid" and all(type(value) is int for value in bins):
                        histogram_intervals[name][logical] += 1
                        histogram_by_window[name][logical].extend(
                            index for index, value in enumerate(bins) if value > 0)
        checks["six_ues_in_each_control_window"] = all(
            name in per_window and len(per_window[name]) >= expected_ues
            and any(len(ues) >= expected_ues for ues in simultaneous[name].values())
            for name in ("baseline", "target"))
        ue_ids = sorted(set(per_window.get("baseline", {})) & set(per_window.get("target", {})))
        target_caps_ok = len(ue_ids) >= expected_ues
        baseline_effect = len(ue_ids) >= expected_ues
        for logical in ue_ids:
            before = per_window["baseline"][logical]
            after = per_window["target"][logical]
            details[logical] = {
                "baseline_samples": len(before),
                "baseline_mcs_min": min(before) if before else None,
                "baseline_mcs_max": max(before) if before else None,
                "target_samples": len(after),
                "target_mcs_min": min(after) if after else None,
                "target_mcs_max": max(after) if after else None,
            }
            target_caps_ok &= len(after) >= 2 and all(value <= target_cap for value in after)
            baseline_effect &= len(before) >= 2 and max(before) > target_cap
        checks["baseline_selected_mcs_exceeded_target_cap"] = baseline_effect
        checks["target_selected_mcs_obeyed_cap_for_every_ue"] = target_caps_ok
        baseline_hist_ok = len(ue_ids) >= expected_ues
        target_hist_ok = len(ue_ids) >= expected_ues
        for logical in ue_ids:
            before_hist = histogram_by_window["baseline"].get(logical, [])
            after_hist = histogram_by_window["target"].get(logical, [])
            baseline_hist_ok &= (histogram_intervals["baseline"].get(logical, 0) >= 2
                                 and any(value > target_cap for value in before_hist))
            target_hist_ok &= (histogram_intervals["target"].get(logical, 0) >= 2
                               and bool(after_hist) and max(after_hist) <= target_cap)
            details[logical]["baseline_mcs_histogram_max"] = max(before_hist) if before_hist else None
            details[logical]["baseline_histogram_intervals"] = histogram_intervals["baseline"].get(logical, 0)
            details[logical]["target_mcs_histogram_max"] = max(after_hist) if after_hist else None
            details[logical]["target_histogram_intervals"] = histogram_intervals["target"].get(logical, 0)
        checks["baseline_grant_mcs_histogram_exceeded_target_cap"] = baseline_hist_ok
        checks["target_grant_mcs_histogram_obeyed_cap_for_every_ue"] = target_hist_ok

    return {"status": "passed" if all(checks.values()) else "failed",
            "checks": checks, "ue_effect": details,
            "scope": "Live cell-wide DL MCS cap readback and selected-MCS effect; does not test Python bridge IPC or per-UE actions."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial_directory")
    parser.add_argument("--expected-ues", type=int, default=6)
    parser.add_argument("--baseline-epoch", default="baseline-cap")
    parser.add_argument("--target-epoch", default="binding-dl-cap")
    parser.add_argument("--target-cap", type=int, default=4)
    args = parser.parse_args()
    if args.expected_ues < 1 or not 0 <= args.target_cap <= 28:
        parser.error("expected UE count and target cap are outside valid bounds")
    report = check(args.trial_directory, args.expected_ues, args.baseline_epoch,
                   args.target_epoch, args.target_cap)
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
