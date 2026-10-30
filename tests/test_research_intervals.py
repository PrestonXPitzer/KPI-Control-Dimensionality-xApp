import unittest

from ranlab.research_intervals import ResearchIntervalTracker


def record(second, *, ue=1, generation=1, rnti=100, **values):
    return {"timestamp": f"2026-10-29T12:00:{second:02d}+00:00",
            "e2": {"ran_ue_id": ue, "timestamp_observed": True,
                   "research": {"rnti": rnti, "ue_generation": generation,
                                "rlc_bearer_generation": values.pop("rlc_bearer_generation", 1),
                                **values}}}


class ResearchIntervalTests(unittest.TestCase):
    def test_independent_ues_and_feedback_denominator(self):
        tracker = ResearchIntervalTracker()
        self.assertEqual(tracker.add(record(0, dl_initial_success_total=1, dl_initial_failure_total=1,
                                            dl_queue_bytes=20))["status"], "baseline")
        tracker.add(record(0, ue=2, dl_initial_success_total=99))
        result = tracker.add(record(1, dl_initial_success_total=4, dl_initial_failure_total=2,
                                    dl_queue_bytes=5))
        self.assertEqual(result["counter_deltas"]["dl_initial_success"], 3)
        self.assertEqual(result["resolved_initial_failure_ratio"]["dl"], 0.25)
        self.assertEqual(result["queue_changes_bytes"]["dl_queue_bytes"], -15)
        self.assertEqual(result["duration_s"], 1)

    def test_out_of_order_reset_missing_and_generation_change(self):
        tracker = ResearchIntervalTracker()
        tracker.add(record(2, dl_new_prbs_total=100))
        self.assertEqual(tracker.add(record(1, dl_new_prbs_total=200))["status"], "duplicate_or_out_of_order")
        result = tracker.add(record(3, dl_new_prbs_total=5))
        self.assertIsNone(result["counter_deltas"]["dl_new_prbs"])
        self.assertIsNone(tracker.add(record(4))["counter_deltas"]["dl_new_prbs"])
        self.assertIsNone(tracker.add(record(5, dl_new_prbs_total=8))["counter_deltas"]["dl_new_prbs"])
        self.assertEqual(tracker.add(record(6, generation=2))["status"], "baseline")

    def test_rlc_bearer_generation_change_invalidates_only_rlc_deltas(self):
        tracker = ResearchIntervalTracker()
        tracker.add(record(1, dl_new_prbs_total=100, dl_rlc_arrival_bytes_total=1000,
                           dl_rlc_delay_bin_00_total=10, dl_rlc_buffer_bytes=500))
        changed = tracker.add(record(2, dl_new_prbs_total=110, dl_rlc_arrival_bytes_total=3,
                                     dl_rlc_delay_bin_00_total=1, dl_rlc_buffer_bytes=20,
                                     rlc_bearer_generation=2))
        self.assertEqual(changed["status"], "valid")
        self.assertTrue(changed["rlc_generation_changed"])
        self.assertEqual(changed["counter_deltas"]["dl_new_prbs"], 10)
        self.assertIsNone(changed["counter_deltas"]["dl_rlc_arrival_bytes"])
        self.assertIsNone(changed["counter_deltas"]["dl_rlc_delay_bin_00"])
        self.assertIsNone(changed["queue_changes_bytes"]["dl_rlc_buffer_bytes"])
        stable = tracker.add(record(3, dl_new_prbs_total=120, dl_rlc_arrival_bytes_total=8,
                                    dl_rlc_delay_bin_00_total=4, dl_rlc_buffer_bytes=27,
                                    rlc_bearer_generation=2))
        self.assertFalse(stable["rlc_generation_changed"])
        self.assertEqual(stable["counter_deltas"]["dl_rlc_arrival_bytes"], 5)
        self.assertEqual(stable["queue_changes_bytes"]["dl_rlc_buffer_bytes"], 7)

    def test_unobserved_timestamps_and_missing_identity_do_not_advance(self):
        tracker = ResearchIntervalTracker()
        no_time = record(1)
        no_time["e2"]["timestamp_observed"] = False
        self.assertEqual(tracker.add(no_time)["status"], "invalid_timestamp")
        no_id = record(2, generation=None)
        self.assertEqual(tracker.add(no_id)["status"], "missing_identity")
        self.assertEqual(tracker.add(record(3))["status"], "baseline")

    def test_eligible_but_not_scheduled_requires_complete_consistent_counts(self):
        tracker = ResearchIntervalTracker()
        before = {"dl_eligible_total": 10, **{f"dl_round_{i}_total": 0 for i in range(4)}}
        after = {"dl_eligible_total": 15, "dl_round_0_total": 2,
                 "dl_round_1_total": 1, "dl_round_2_total": 0, "dl_round_3_total": 0}
        tracker.add(record(1, **before))
        result = tracker.add(record(2, **after))
        self.assertEqual(result["eligible_not_scheduled"]["dl"], 2)
        bad = {**after, "dl_eligible_total": 16, "dl_round_0_total": 4}
        self.assertIsNone(tracker.add(record(3, **bad))["eligible_not_scheduled"]["dl"])

    def test_final_failure_ratio_excludes_unresolved_harq(self):
        tracker = ResearchIntervalTracker()
        tracker.add(record(1, dl_feedback_success_total=4, dl_final_failure_total=1,
                           ul_crc_pass_total=7, ul_final_failure_total=0))
        result = tracker.add(record(2, dl_feedback_success_total=7, dl_final_failure_total=2,
                                    ul_crc_pass_total=10, ul_final_failure_total=1))
        self.assertEqual(result["resolved_final_failure_ratio"], {"dl": 0.25, "ul": 0.25})
        self.assertEqual(result["counter_deltas"]["dl_final_failure"], 1)
        self.assertEqual(result["counter_deltas"]["ul_final_failure"], 1)
