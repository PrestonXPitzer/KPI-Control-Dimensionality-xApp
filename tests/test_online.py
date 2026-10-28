import unittest

from ranlab.config import ConfigError, load_config
from ranlab.online import acknowledgement, action_snapshot, command, readback


class OnlineControllerTests(unittest.TestCase):
    def test_snapshot_and_command_are_atomic_and_deterministic(self):
        action = action_snapshot(load_config({"mcs": {"dl_max": 12, "ul_max": 11},
                                              "harq": {"dl_max_rounds": 3, "ul_max_rounds": 2},
                                              "scheduler": {"min_grant_prb": 8}}))
        value = command("c2-mcs_cap+", action)
        self.assertEqual(value, "ranlab mac set c2-mcs_cap+ 12 11 3 2 8")
        self.assertIn("epoch=c2-mcs_cap+", acknowledgement("c2-mcs_cap+", action))
        self.assertEqual(
            readback(action),
            "RANLAB_MAC_CONTROL_READBACK dl_max_mcs=12 ul_max_mcs=11 "
            "dl_harq_round_max=3 ul_harq_round_max=2 min_grant_prb=8",
        )

    def test_online_config_contract(self):
        self.assertTrue(load_config({"online_controller": {"enabled": True}})["online_controller"]["enabled"])
        with self.assertRaisesRegex(ConfigError, "backend"):
            load_config({"online_controller": {"backend": "ric"}})


if __name__ == "__main__":
    unittest.main()
