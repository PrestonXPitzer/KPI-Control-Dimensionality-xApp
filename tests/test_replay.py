import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ranlab import runner


class ReplayTests(unittest.TestCase):
    def test_replay_verifies_source_and_records_nondeterministic_inputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artifacts = root / "artifacts"
            source = artifacts / "trial-original"
            destination = artifacts / "trial-replay"
            source.mkdir(parents=True)
            destination.mkdir()
            config = {"scenario": {"ue_count": 6}}
            encoded = json.dumps(config, sort_keys=True).encode()
            (source / "requested.json").write_bytes(encoded)
            (source / "manifest.json").write_text(json.dumps({
                "trial_id": "trial-original",
                "config": config,
                "config_sha256": hashlib.sha256(encoded).hexdigest(),
            }))
            (destination / "manifest.json").write_text("{}")
            with patch.object(runner, "ROOT", root), patch.object(
                    runner, "run_trial", return_value={
                        "status": "passed", "trial_id": "trial-replay",
                        "artifacts": str(destination)}) as run:
                result = runner.replay_trial(source)
            run.assert_called_once_with(config)
            record = json.loads((destination / "replay.json").read_text())
            self.assertEqual(record["source_trial_id"], "trial-original")
            self.assertEqual(record["replay_trial_id"], "trial-replay")
            self.assertTrue(record["inputs_match"])
            self.assertFalse(record["deterministic_radio_replay"])
            self.assertIn("RFsim and radio protocol state", record["nondeterministic_components"])
            self.assertIn("replay", result)

    def test_replay_rejects_modified_source_config(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "artifacts" / "trial-original"
            source.mkdir(parents=True)
            (source / "requested.json").write_text('{"scenario":{"ue_count":6}}')
            (source / "manifest.json").write_text(json.dumps({
                "trial_id": "trial-original", "config": {"scenario": {"ue_count": 6}},
                "config_sha256": "invalid",
            }))
            with patch.object(runner, "ROOT", root):
                with self.assertRaisesRegex(ValueError, "does not match"):
                    runner.replay_trial(source)


if __name__ == "__main__":
    unittest.main()
