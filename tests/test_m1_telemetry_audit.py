import json
import tempfile
import unittest
from pathlib import Path

from scripts.audit_m1_telemetry import audit


def make_trial(directory, *, omit_bsr=False, break_mcs=False):
    traffic = {}
    rows = []
    for ue in (1, 2):
        for direction in ("dl", "ul"):
            traffic[f"ue{ue}_{direction}_measurement"] = {"receiver_bytes": 1000}
        for sample in (1, 2):
            research = {
                "dl_queue_bytes": sample * 20,
                "dl_rlc_buffer_bytes": sample * 15,
                "dl_rlc_hol_us": sample * 100,
                "ul_bsr_estimate_bytes": 512,
                "ul_bsr_age_ms": sample,
                "dl_outstanding_tb_bytes": 200,
                "dl_last_mcs": 3,
                "ul_last_mcs": 3,
                "dl_last_mcs_table": 0,
                "ul_last_mcs_table": 0,
                "rlc_bearer_generation": ue,
            }
            if omit_bsr:
                research["ul_bsr_age_ms"] = None
            counters = {f"{direction}_mcs_{index:02d}": 0
                        for direction in ("dl", "ul") for index in range(32)}
            counters.update({f"{direction}_round_{index}": 0
                             for direction in ("dl", "ul") for index in range(4)})
            counters.update({f"dl_rlc_delay_bin_{index:02d}": 0 for index in range(12)})
            counters.update({
                "dl_opportunities": 2, "dl_eligible": 2,
                "ul_opportunities": 2, "ul_eligible": 2,
                "dl_new_prbs": 5, "dl_retx_prbs": 1,
                "ul_new_prbs": 5, "ul_retx_prbs": 1,
                "dl_new_prb_symbols": 10, "dl_retx_prb_symbols": 2,
                "ul_new_prb_symbols": 10, "ul_retx_prb_symbols": 2,
                "dl_new_tb_bytes": 100, "dl_retx_tb_bytes": 20,
                "ul_new_tb_bytes": 100, "ul_retx_tb_bytes": 20,
                "dl_initial_success": 1, "dl_initial_failure": 1,
                "dl_ack": 1, "dl_nack": 1, "dl_dtx": 1,
                "dl_feedback_failure": 2,
                "dl_final_failure": 1, "dl_feedback_success": 1,
                "ul_initial_pass": 1, "ul_initial_fail": 1,
                "ul_crc_pass": 1, "ul_crc_fail": 1, "ul_final_failure": 1,
                "dl_rlc_arrival_bytes": 100, "dl_rlc_delivered_bytes": 100,
                "dl_rlc_delay_bin_00": 1,
            })
            counters["dl_round_0"] = 2
            counters["ul_round_0"] = 2
            counters["dl_mcs_03"] = 2
            counters["ul_mcs_03"] = 2
            if break_mcs:
                counters["dl_mcs_03"] = 3
            rows.append({
                "phase": "dl_measurement",
                "timestamp": f"2026-10-30T00:00:0{sample}Z",
                "e2": {
                    "timestamp_observed": True,
                    "ran_ue_id": ue,
                    "research": {**research, "rnti": 100 + ue, "ue_generation": ue},
                    "research_interval": {
                        "status": "valid",
                        "counter_deltas": counters,
                        "eligible_not_scheduled": {"dl": 1, "ul": 1},
                        "queue_changes_bytes": {"dl_rlc_buffer_bytes": 15},
                    },
                },
            })
    (directory / "result.json").write_text(json.dumps({"status": "passed", "traffic": traffic}))
    (directory / "manifest.json").write_text(json.dumps({"config": {
        "traffic": {"dl": {"offered_rate_mbps": 2}, "ul": {"offered_rate_mbps": 2}},
        "scheduler": {"policy": "pf"},
    }}))
    (directory / "ue-kpis.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))


class M1TelemetryAuditTests(unittest.TestCase):
    def test_requirement_audit_passes_complete_fixture(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_trial(Path(tmp))
            report = audit(tmp, expected_ues=2)
            self.assertEqual(report["status"], "passed")
            self.assertTrue(report["checks"]["required_harq_feedback_and_resource_events"])

    def test_requirement_audit_fails_missing_bsr_age(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_trial(Path(tmp), omit_bsr=True)
            report = audit(tmp, expected_ues=2)
            self.assertEqual(report["status"], "failed")
            self.assertFalse(report["checks"]["required_queue_bsr_outstanding_and_mcs_snapshots"])

    def test_requirement_audit_fails_mcs_histogram_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_trial(Path(tmp), break_mcs=True)
            report = audit(tmp, expected_ues=2)
            self.assertEqual(report["status"], "failed")
            self.assertFalse(report["checks"]["mcs_histograms_equal_grant_rounds"])


if __name__ == "__main__":
    unittest.main()
