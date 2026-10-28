import csv
import importlib.util
import tempfile
import unittest
from pathlib import Path

from scripts.e2_variable_snr_campaign import make_goodput_plot


class VariableSnrCampaignTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("matplotlib"), "matplotlib optional dependency is not installed")
    def test_goodput_plot_uses_timestamped_six_ue_records_and_snr(self):
        fields = ["trial_id", "trial_status", "observation.timestamp", "ue.logical_id",
                  "kpi.mac_goodput_mbps.dl", "kpi.mac_goodput_mbps.ul",
                  "config.channel_runtime.effective.snr_db", "cell.scheduler.active_ues"]
        with tempfile.TemporaryDirectory() as temp:
            dataset = Path(temp) / "dataset.csv"
            output = Path(temp) / "goodput.png"
            with dataset.open("w", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=fields)
                writer.writeheader()
                for second, snr in ((0, -40), (20, -43)):
                    for ue in range(6):
                        writer.writerow({"trial_id": "trial", "trial_status": "passed",
                            "observation.timestamp": f"2026-10-19T00:00:{second:02d}+00:00",
                            "ue.logical_id": f"ue{ue+1}", "kpi.mac_goodput_mbps.dl": 1.0,
                            "kpi.mac_goodput_mbps.ul": .5,
                            "config.channel_runtime.effective.snr_db": snr,
                            "cell.scheduler.active_ues": 6 if snr > -45 else 0})
            report = make_goodput_plot(dataset, output)
            self.assertTrue(output.is_file())
            self.assertEqual(report["trajectories"], 1)
            self.assertGreaterEqual(len(report["snr_transition_bins"]), 1)


if __name__ == "__main__":
    unittest.main()
