import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from threading import Event

from ranlab.online_log import OnlineLog, OnlineLogError
from test_environment import observation


class OnlineLogTests(unittest.TestCase):
    def test_records_are_normalized_and_correlated(self):
        with TemporaryDirectory() as directory:
            with OnlineLog(directory) as log:
                obs = observation()
                obs["ue_events"] = [{"type": "joined", "logical_id": "ue-a",
                                     "e2_ue_id": "ran:1", "attachment_generation": 1,
                                     "timestamp_ns": 90}]
                self.assertTrue(log.record_observation(obs))
                obs["ues"][0]["ue"]["logical_id"] = "mutated"
                self.assertTrue(log.record_action({"request_id": "req-1", "effective_timestamp_ns": None},
                                                  episode_id="ep-1", trial_id="trial-1"))
                log.flush()
                cell = json.loads((Path(directory) / "cell.jsonl").read_text())
                ue = json.loads((Path(directory) / "ue.jsonl").read_text())
                action = json.loads((Path(directory) / "action.jsonl").read_text())
                self.assertEqual(cell["sequence_id"], ue["sequence_id"])
                self.assertEqual(cell["ue_events"][0]["type"], "joined")
                self.assertEqual(ue["ue_record"]["ue"]["logical_id"], "ue-a")
                self.assertEqual(action["info"]["request_id"], "req-1")
                self.assertIsNone(action["info"]["effective_timestamp_ns"])
            with self.assertRaises(OnlineLogError):
                log.record_observation(observation())

    def test_rejects_nonfinite_and_existing_files(self):
        with TemporaryDirectory() as directory:
            with OnlineLog(directory) as log:
                with self.assertRaises(ValueError):
                    log.record_action({"request_id": "r", "value": float("nan")},
                                      episode_id="e", trial_id="t")
            with self.assertRaises(FileExistsError):
                OnlineLog(directory)

    def test_overflow_drops_whole_observation_without_blocking(self):
        with TemporaryDirectory() as directory:
            log = OnlineLog(directory, capacity=1)
            entered, release = Event(), Event()
            stream = log._streams["cell"]
            class BlockingStream:
                def write(self, line):
                    entered.set()
                    if not release.wait(5):
                        raise RuntimeError("test writer timed out")
                    return stream.write(line)
                def flush(self):
                    return stream.flush()
                def close(self):
                    return stream.close()
            log._streams["cell"] = BlockingStream()
            try:
                self.assertTrue(log.record_observation(observation(1)))
                self.assertTrue(entered.wait(5))
                self.assertTrue(log.record_observation(observation(2)))
                self.assertFalse(log.record_observation(observation(3)))
                self.assertEqual(log.dropped, 1)
            finally:
                release.set()
                log.close()
            self.assertEqual(len((Path(directory) / "cell.jsonl").read_text().splitlines()), 2)
            self.assertEqual(len((Path(directory) / "ue.jsonl").read_text().splitlines()), 2)


if __name__ == "__main__":
    unittest.main()
