import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from scripts.check_m2_live_control import check


def timestamp(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat().replace("+00:00", "Z")


def make_trial(directory, *, target_mcs=4, target_readback=4, status="passed"):
    baseline = {"dl_max_mcs": 20, "ul_max_mcs": 20, "dl_harq_round_max": 3,
                "ul_harq_round_max": 3, "min_grant_prb": 5}
    target = {**baseline, "dl_max_mcs": 4}
    events = []
    for epoch, action, start in (("baseline-cap", baseline, 100),
                                 ("binding-dl-cap", target, 120)):
        effective = dict(action)
        if epoch == "binding-dl-cap":
            effective["dl_max_mcs"] = target_readback
        events.append({"record_type": "e2_rc_control_epoch", "epoch_id": epoch,
                       "requested": action, "effective": effective, "status": 0,
                       "applied_at": timestamp(start), "acknowledged_at": timestamp(start + .01),
                       "start": start + 2, "end": start + 10})
    rows = []
    for epoch_index, (start, mcs) in enumerate(((102, 18), (122, target_mcs))):
        for sample in (0, 1):
            stamp = timestamp(start + sample * 2)
            for ue in range(1, 7):
                counters = {f"dl_mcs_{index:02d}": int(index == mcs)
                            for index in range(32)}
                rows.append({"phase": "dl_measurement", "timestamp": stamp,
                             "ue": {"logical_id": f"ue{ue}"},
                             "e2": {"timestamp_observed": True, "ran_ue_id": ue,
                                    "research": {"dl_last_mcs": mcs},
                                    "research_interval": {"status": "valid",
                                                          "counter_deltas": counters}}})
    result = {"status": status, "e2_control": {
        "status": "applied", "action": "Ranlab Style 2 Action 65000"}}
    (directory / "result.json").write_text(json.dumps(result))
    (directory / "e2-control-events.jsonl").write_text(
        "".join(json.dumps(event) + "\n" for event in events))
    (directory / "ue-kpis.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows))


class M2LiveControlCheckTests(unittest.TestCase):
    def test_live_cap_readback_and_effect_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_trial(Path(tmp))
            report = check(tmp)
            self.assertEqual(report["status"], "passed")
            self.assertTrue(report["checks"]["target_selected_mcs_obeyed_cap_for_every_ue"])

    def test_fails_if_observed_mcs_exceeds_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_trial(Path(tmp), target_mcs=5)
            report = check(tmp)
            self.assertEqual(report["status"], "failed")
            self.assertFalse(report["checks"]["target_selected_mcs_obeyed_cap_for_every_ue"])

    def test_fails_if_control_did_not_read_back_requested_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_trial(Path(tmp), target_readback=5)
            report = check(tmp)
            self.assertEqual(report["status"], "failed")
            self.assertFalse(report["checks"]["scheduler_acknowledged_exact_values"])

    def test_fails_if_trial_failed_even_when_control_was_applied(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_trial(Path(tmp), status="failed")
            report = check(tmp)
            self.assertEqual(report["status"], "failed")
            self.assertFalse(report["checks"]["trial_passed_and_cleanly_torn_down"])


if __name__ == "__main__":
    unittest.main()
