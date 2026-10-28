import csv
import importlib.util
import tempfile
import unittest
from pathlib import Path

from neural.train_controller import (FEATURES, TARGETS, aggregate_dataset,
                                     balanced_goodput, select_best_action, select_best_actions_by_snr,
                                     project_action, train)
from neural.sidecar import validate_payload


class NeuralControllerTests(unittest.TestCase):
    def dataset(self, path):
        fields = ["trial_id", "trial_status", "observation.timestamp", "ue.logical_id",
                  "config.mcs.dl_max", "config.mcs.ul_max", "config.harq.dl_max_rounds",
                  "config.harq.ul_max_rounds", "config.scheduler.min_grant_prb",
                  "config.channel.snr_db", "config.channel.noise_power_db", "config.channel.path_loss_db",
                  "config.channel_runtime.effective.snr_db",
                  "kpi.mac_goodput_mbps.dl", "kpi.mac_goodput_mbps.ul",
                  "kpi.e2.DRB.RlcSduDelayDl.value", "kpi.e2.RRU.PrbTotDl.value",
                  "kpi.e2.RRU.PrbTotUl.value"]
        with path.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            for stamp in range(10):
                action = (20, 20, 3, 3, 5) if stamp % 2 == 0 else (16, 24, 2, 4, 10)
                for ue in range(6):
                    writer.writerow({"trial_id": "t", "trial_status": "passed",
                        "observation.timestamp": f"2026-01-01T00:00:{stamp:02d}Z", "ue.logical_id": f"ue{ue+1}",
                        "config.mcs.dl_max": action[0], "config.mcs.ul_max": action[1],
                        "config.harq.dl_max_rounds": action[2], "config.harq.ul_max_rounds": action[3],
                        "config.scheduler.min_grant_prb": action[4], "config.channel.snr_db": 64,
                        "config.channel_runtime.effective.snr_db": (-40 if stamp < 3 else -43 if stamp < 6 else -45),
                        "config.channel.noise_power_db": -100, "config.channel.path_loss_db": 20,
                        "kpi.mac_goodput_mbps.dl": 1 if stamp % 2 == 0 else 1.4,
                        "kpi.mac_goodput_mbps.ul": .5 if stamp % 2 == 0 else 1.2,
                        "kpi.e2.DRB.RlcSduDelayDl.value": 1000,
                        "kpi.e2.RRU.PrbTotDl.value": 20, "kpi.e2.RRU.PrbTotUl.value": 25})

    def test_groups_per_ue_rows_by_indication_and_selects_balanced_action(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "e2.csv"
            self.dataset(path)
            samples = aggregate_dataset(path)
            self.assertEqual(len(samples), 10)
            self.assertEqual(samples[0]["features"]["active_ues"], 6)
            self.assertEqual(samples[0]["features"]["channel_snr_db"], -40)
            self.assertEqual(tuple(samples[0]["features"]), FEATURES)
            selected, objective = select_best_action(samples)
            self.assertEqual(selected["dl_max_mcs"], 16)
            self.assertEqual(objective["selected"]["ul_mean_mbps"], 1.2)

    def test_projection_uses_only_complete_observed_candidates(self):
        candidates = [{key: value for key, value in zip(TARGETS, (20, 20, 3, 3, 5))},
                      {key: value for key, value in zip(TARGETS, (16, 24, 2, 4, 10))}]
        self.assertEqual(project_action([16, 24, 2, 4, 10], candidates), candidates[1])

    def test_balanced_throughput_is_zero_if_either_direction_is_empty(self):
        self.assertEqual(balanced_goodput(0, 2), 0)
        self.assertAlmostEqual(balanced_goodput(2, 2), 2)

    def test_best_action_is_selected_independently_for_each_snr(self):
        a = dict(zip(TARGETS, (20, 20, 3, 3, 5)))
        b = dict(zip(TARGETS, (16, 24, 2, 4, 10)))
        samples = []
        for snr, winner in ((-40.0, a), (-43.0, b)):
            loser = b if winner == a else a
            for action, dl, ul in ((winner, 2.0, 1.0), (loser, .5, .5)):
                samples.append({"features": {"channel_snr_db": snr}, "action": action,
                                "delay_values_us": [1000.0], "dl_values_mbps": [dl],
                                "ul_values_mbps": [ul]})
        selected, details = select_best_actions_by_snr(samples)
        self.assertEqual(selected[-40.0], a)
        self.assertEqual(selected[-43.0], b)
        self.assertEqual(set(details), {"-43.0", "-40.0"})

    def test_sidecar_rejects_missing_or_nonfinite_kpm_features(self):
        with self.assertRaises(ValueError):
            validate_payload({"features": {}})
        with self.assertRaises(ValueError):
            validate_payload({"features": {key: float("nan") for key in FEATURES}})
        self.assertEqual(len(validate_payload({"features": {key: 1 for key in FEATURES}})), len(FEATURES))

    @unittest.skipUnless(importlib.util.find_spec("torch") and importlib.util.find_spec("matplotlib"),
                         "training smoke test requires torch and matplotlib")
    def test_training_persists_epoch_loss_and_plot(self):
        with tempfile.TemporaryDirectory() as temp:
            dataset = Path(temp) / "e2.csv"
            checkpoint = Path(temp) / "controller.pt"
            self.dataset(dataset)
            metadata = train(dataset, checkpoint, epochs=3)
            self.assertEqual(len(metadata["loss_history"]), 3)
            self.assertEqual([item["epoch"] for item in metadata["loss_history"]], [1, 2, 3])
            self.assertTrue(Path(metadata["loss_plot"]).is_file())
            self.assertTrue(checkpoint.is_file())
            self.assertEqual(metadata["train_mse"], metadata["loss_history"][-1]["train_mse"])
            self.assertEqual(metadata["validation_mse"], metadata["loss_history"][-1]["validation_mse"])


if __name__ == "__main__":
    unittest.main()
