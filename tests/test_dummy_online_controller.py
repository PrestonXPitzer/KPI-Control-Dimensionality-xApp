import importlib.util
from pathlib import Path
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "online_dummy_controller.py"
SPEC = importlib.util.spec_from_file_location("online_dummy_controller", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class DummyControllerTests(unittest.TestCase):
    def test_scripted_action_alternates_only_advertised_dynamic_controls(self):
        capabilities = {"actions": {
            "dl_max_mcs": {"supported": True, "scope": "cell", "dynamic": True, "min": 0, "max": 28},
            "ul_max_mcs": {"supported": True, "scope": "cell", "dynamic": True, "min": 0, "max": 28},
            "dl_harq_round_max": {"supported": True, "scope": "cell", "dynamic": True, "min": 1, "max": 4},
            "ul_harq_round_max": {"supported": True, "scope": "cell", "dynamic": True, "min": 1, "max": 4},
            "min_grant_prb": {"supported": True, "scope": "cell", "dynamic": True, "min": 1, "max": 106},
        }}
        self.assertEqual(MODULE.scripted_action(capabilities, 0)["dl_max_mcs"], 20)
        self.assertEqual(MODULE.scripted_action(capabilities, 1)["dl_max_mcs"], 4)

    def test_scripted_action_fails_when_live_capability_is_missing(self):
        with self.assertRaises(MODULE.EnvironmentError):
            MODULE.scripted_action({"actions": {}}, 0)


if __name__ == "__main__":
    unittest.main()
