import unittest

from ranlab.campaign import default_config
from ranlab.config import ConfigError, load_config
from ranlab.continuous import (epoch_schedule, reduced_centers, trajectory_config,
                               five_axis_e2_schedule, variable_snr_e2_schedule)
from ranlab.runner import configuration_for_action


class ContinuousSweepTests(unittest.TestCase):
    def test_schedule_is_deterministic_and_complete(self):
        schedule = epoch_schedule()
        self.assertEqual(schedule, epoch_schedule())
        self.assertEqual(len(reduced_centers()), 8)
        self.assertEqual(len(schedule), 56)
        self.assertEqual(len({item["epoch_id"] for item in schedule}), 56)
        self.assertEqual(schedule[0]["epoch_id"], "c0")
        self.assertEqual(schedule[1]["epoch_id"], "c0-mcs_cap-")

    def test_trajectory_is_validated_and_dl_only(self):
        config = load_config(trajectory_config(default_config()))
        self.assertTrue(config["online_controller"]["enabled"])
        self.assertEqual(len(config["online_controller"]["schedule"]), 56)
        self.assertFalse(config["traffic"]["ul"]["enabled"])
        self.assertEqual(config["channel"]["profile"][0]["effective_channel"]["noise_power_db"], 2.0)

    def test_schedule_rejects_duplicate_ids(self):
        config = trajectory_config(default_config())
        config["online_controller"]["schedule"][1]["epoch_id"] = config["online_controller"]["schedule"][0]["epoch_id"]
        with self.assertRaises(ConfigError):
            load_config(config)

    def test_five_axis_schedule_is_complete_and_crossed_with_snr(self):
        actions = five_axis_e2_schedule()
        self.assertEqual(len(actions), 88)
        self.assertEqual(actions, five_axis_e2_schedule())
        self.assertEqual(len({item["epoch_id"] for item in actions}), 88)
        for item in actions:
            self.assertEqual(set(item["action"]), {"dl_max_mcs", "ul_max_mcs",
                "dl_harq_round_max", "ul_harq_round_max", "min_grant_prb"})
        schedule, profile = variable_snr_e2_schedule()
        self.assertEqual(len(schedule), 264)
        self.assertEqual([point["snr_db"] for point in profile], [-35, -36, -37])
        self.assertEqual([sum(item["snr_db"] == snr for item in schedule)
                          for snr in (-35, -36, -37)], [88, 88, 88])

    def test_e2_channel_profile_duration_uses_continuous_control_window(self):
        config, schedule, profile = __import__("scripts.e2_variable_snr_campaign",
                                                fromlist=["campaign_config"]).campaign_config()
        self.assertEqual(len(config["e2"]["control"]["schedule"]), 264)
        self.assertEqual(config["e2"]["control"]["action_chunk_size"], 32)
        self.assertTrue(config["e2"]["control"]["separate_action_client"])
        self.assertEqual(config["channel"]["profile"], [
            {"phase": "dl_measurement", "at_seconds": 0, "snr_db": -35.0},
            {"phase": "dl_measurement", "at_seconds": 1232, "snr_db": -36.0},
            {"phase": "dl_measurement", "at_seconds": 2464, "snr_db": -37.0},
        ])
        self.assertEqual(config["traffic"]["dl"]["offered_rate_mbps"], 0.05)
        self.assertEqual(config["traffic"]["ul"]["offered_rate_mbps"], 0.05)

    def test_action_snapshot_changes_all_live_controls(self):
        config = default_config()
        result = configuration_for_action(config, {"dl_max_mcs": 9, "ul_max_mcs": 9,
                                                   "dl_harq_round_max": 3, "ul_harq_round_max": 3,
                                                   "min_grant_prb": 10})
        self.assertEqual(result["mcs"]["dl_max"], 9)
        self.assertEqual(result["harq"]["ul_max_rounds"], 3)
        self.assertEqual(result["scheduler"]["min_grant_prb"], 10)


if __name__ == "__main__":
    unittest.main()
