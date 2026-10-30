import json
import tempfile
import unittest
from pathlib import Path

from scripts.check_m1_telemetry import check


class M1TelemetryCheckTests(unittest.TestCase):
    def test_require_ul_demands_bsr_grants_crc_and_receiver_bytes_per_ue(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / "result.json").write_text(json.dumps({
                "status": "passed",
                "traffic": {f"ue{i}_ul_measurement": {"receiver_bytes": 1000}
                            for i in (1, 2)},
            }))
            rows = []
            for ue in (1, 2):
                for sample in (1, 2):
                    counters = {f"{direction}_mcs_{i:02d}": 0
                                for direction in ("dl", "ul") for i in range(32)}
                    counters.update({f"{direction}_round_{i}": 0
                                     for direction in ("dl", "ul") for i in range(4)})
                    counters.update({f"dl_rlc_delay_bin_{i:02d}": 0 for i in range(12)})
                    counters.update({"dl_mcs_03": 1, "dl_round_0": 1,
                                     "ul_mcs_02": 1, "ul_round_0": 1,
                                     "dl_rlc_delay_bin_00": 1, "ul_crc_pass": 1,
                                     "dl_final_failure": 0, "ul_final_failure": 0})
                    rows.append({
                        "phase": "dl_measurement", "timestamp": f"2026-10-30T00:00:0{sample}Z",
                        "e2": {"timestamp_observed": True, "ran_ue_id": ue,
                               "research": {"rnti": 100 + ue, "ue_generation": ue,
                                            "dl_rlc_buffer_bytes": sample * 10, "dl_last_mcs": 3,
                                            "ul_bsr_estimate_bytes": 512, "ul_bsr_age_ms": 1},
                               "research_interval": {"status": "valid",
                                                      "counter_deltas": counters}},
                    })
                    if ue == 1 and sample == 2:
                        rows.append({
                            "phase": "ul_measurement", "timestamp": f"2026-10-30T00:01:0{sample}Z",
                            "e2": {"timestamp_observed": True, "ran_ue_id": ue,
                                   "research": {"rnti": 100 + ue, "ue_generation": ue},
                            "research_interval": {"status": "valid", "counter_deltas": {
                                       "ul_crc_fail": 1, "dl_feedback_unreliable": 1,
                                       "ul_final_failure": 1}}},
                        })
            (directory / "ue-kpis.jsonl").write_text(
                "".join(json.dumps(row) + "\n" for row in rows))
            report = check(directory, expected_ues=2, require_ul=True,
                           require_final_failure=True, require_ul_crc_failure=True,
                           require_dl_unreliable=True)
            self.assertEqual(report["status"], "passed")
            self.assertTrue(report["checks"]["ues_with_bsr_grants_crc_and_ul_traffic"])
            self.assertTrue(report["checks"]["terminal_harq_failure_observed"])
            self.assertTrue(report["checks"]["ul_crc_failure_observed"])
            self.assertTrue(report["checks"]["dl_feedback_unreliable_observed"])

    def test_require_ul_crc_failure_fails_when_all_crc_events_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / "result.json").write_text(json.dumps({"status": "passed"}))
            (directory / "ue-kpis.jsonl").write_text("")
            report = check(directory, expected_ues=1, require_ul_crc_failure=True)
            self.assertEqual(report["status"], "failed")
            self.assertFalse(report["checks"]["ul_crc_failure_observed"])


if __name__ == "__main__":
    unittest.main()
