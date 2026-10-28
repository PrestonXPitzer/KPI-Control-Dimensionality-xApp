import json
from pathlib import Path
import tempfile
import unittest

from ranlab.campaign import (RESPONSE_FLOORS, SPACE, apply_point, default_config,
                             extract_response, jacobian, latin_hypercube,
                             roi_candidates, run_campaign, stencil)
from ranlab.roi_followup import read_conditions, run_followup


class CampaignTests(unittest.TestCase):
    def test_lhs_is_reproducible_and_has_valid_central_stencils(self):
        first = latin_hypercube()
        self.assertEqual(first, latin_hypercube())
        self.assertEqual(len(first), 8)
        for point in first:
            config = apply_point(default_config(), point)
            self.assertEqual(config["channel"]["model"], "awgn")
            for dimension in SPACE:
                self.assertIsNotNone(stencil(point, dimension))

    def test_extract_response_handles_measurement_and_missing_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / "traffic-summary.json").write_text(json.dumps({
                "dl_measurement": {"receiver_bps": 4, "lost_percent": 0, "jitter_ms": 1},
                "ul_measurement": {"receiver_bps": 3, "lost_percent": 2, "jitter_ms": 2}}))
            ue = [
                {"phase": "dl_measurement", "dl": {"bler": .1}, "mac_goodput_mbps": {"dl": 8}},
                {"phase": "ul_measurement", "ul": {"bler": .2}, "mac_goodput_mbps": {"ul": 7}},
            ]
            (directory / "ue-kpis.jsonl").write_text("\n".join(json.dumps(x) for x in ue))
            (directory / "cell-kpis.jsonl").write_text(json.dumps({"phase": "ul_measurement", "scheduler": {"ul_prb_utilization": .5}}))
            (directory / "derived-kpis.json").write_text(json.dumps({"directions": {
                "dl": {"metrics": {"delivery_ratio": {"value": .8}}},
                "ul": {"metrics": {"delivery_ratio": {"value": .7}}}}}))
            response = extract_response({"status": "passed", "artifacts": str(directory)})
            self.assertEqual(response["values"]["dl_delivery_ratio"], .8)
            self.assertEqual(response["raw_values"]["dl_mac_goodput_mbps"], 8)
            self.assertEqual(response["raw_values"]["ul_prb_utilization"], .5)
            self.assertEqual(extract_response({"status": "failed"})["status"], "unavailable")

    def test_stress_space_stays_in_attach_safe_snr_envelope(self):
        self.assertEqual(default_config()["scenario"]["ue_count"], 6)
        self.assertEqual(default_config()["traffic"]["dl"]["offered_rate_mbps"], 2.0)
        self.assertEqual(SPACE["snr_db"]["low"], 63.0)
        for point in latin_hypercube():
            self.assertGreaterEqual(point["snr_db"], 63.0)

    def test_jacobian_and_roi_include_exclusions_and_bounds(self):
        point = latin_hypercube()[0]
        lower, upper = stencil(point, "snr_db")
        lo = {"sample_id": "lo", "point": lower, "response": {"status": "available", "values": {"dl_delivery_ratio": .1}}}
        hi = {"sample_id": "hi", "point": upper, "response": {"status": "available", "values": {"dl_delivery_ratio": .3}}}
        records = jacobian(0, "snr_db", lo, hi, {"values": {"dl_delivery_ratio": .1}})
        useful = next(x for x in records if x["metric"] == "dl_delivery_ratio")
        self.assertIsNotNone(useful["normalized_sensitivity"])
        self.assertIsNotNone(useful["normalized_derivative"])
        self.assertEqual(useful["kpi_scale"], 1.0)
        self.assertEqual(next(x for x in records if x["metric"] == "ul_median_bler")["excluded_reason"], "metric_unavailable")
        rois, threshold = roi_candidates([point], [{**useful, "normalized_sensitivity": 10}], multiplier=.5, count=8)
        self.assertEqual(threshold, 5)
        self.assertEqual(rois[0]["center_id"], 0)
        self.assertIn("snr_db", rois[0]["bounds"])

    def test_campaign_records_failures_and_writes_reports(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            calls = []
            def fake(config):
                calls.append(config)
                # Failed runs deliberately have no artifacts; campaign must continue.
                return {"status": "failed", "error": "fixture"}
            result = run_campaign(fake, count=1, artifacts=root, echo=lambda _: None)
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["total_trials"], 14)  # baseline + center + 2*6 stencils
            campaign = Path(result["artifacts"])
            for name in ("campaign.json", "samples.jsonl", "responses.jsonl", "jacobians.jsonl", "roi-candidates.json"):
                self.assertTrue((campaign / name).exists())
            self.assertEqual(len(calls), 14)

    def test_campaign_can_select_and_resume_centers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, calls = Path(tmp), []
            def fake(config):
                calls.append(config)
                return {"status": "failed", "error": "fixture"}
            first = run_campaign(fake, count=2, start_center=1, end_center=1,
                                 artifacts=root, echo=lambda _: None)
            self.assertEqual(len(calls), 14)  # baseline + only c1 and its stencils
            calls.clear()
            resumed = run_campaign(fake, count=2, start_center=1, end_center=1,
                                   resume=Path(first["artifacts"]), echo=lambda _: None)
            self.assertEqual(resumed["total_trials"], 14)
            self.assertEqual(calls, [])

    def test_roi_followup_uses_recorded_center_and_aggregates_derivatives(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            campaign = root / "campaign"
            campaign.mkdir()
            (campaign / "samples.jsonl").write_text(json.dumps({
                "sample_id": "c3", "role": "center", "center_id": 3,
                "config": default_config()}) + "\n")
            calls = []
            def fake(config):
                calls.append(config)
                response_dir = root / f"trial-{len(calls)}"
                response_dir.mkdir()
                snr = config["channel"]["snr_db"]
                (response_dir / "derived-kpis.json").write_text(json.dumps({"directions": {
                    "dl": {"metrics": {"delivery_ratio": {"value": snr / 100}}},
                    "ul": {"metrics": {"delivery_ratio": {"value": snr / 100}}}}}))
                return {"status": "passed", "artifacts": str(response_dir)}
            result = run_followup(campaign, 3, step=.5, repeats=2, artifacts=root / "followup",
                                  conditions=[{"name": "loss", "overrides": {"channel": {"path_loss_db": 25.0}}}],
                                  trial_runner=fake, echo=lambda _: None)
            self.assertEqual(result["trials"], 4)
            self.assertEqual(len(calls), 4)
            self.assertTrue(all(x["channel"]["path_loss_db"] == 25.0 for x in calls))
            self.assertTrue(all(x["channel"]["noise_power_db"] == -36 - x["channel"]["snr_db"] for x in calls))
            records = [json.loads(line) for line in (root / "followup" / "derivatives.jsonl").read_text().splitlines()]
            delivery = next(x for x in records if x["metric"] == "dl_delivery_ratio")
            self.assertAlmostEqual(delivery["derivative"], .01)

    def test_roi_conditions_validate_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            condition_file = Path(tmp) / "conditions.json"
            condition_file.write_text(json.dumps({"conditions": [{"name": "a", "overrides": {}}]}))
            self.assertEqual(read_conditions(condition_file)[0]["name"], "a")
            condition_file.write_text(json.dumps({"conditions": [{"name": "a"}, {"name": "a"}]}))
            with self.assertRaises(ValueError):
                read_conditions(condition_file)


if __name__ == "__main__":
    unittest.main()
