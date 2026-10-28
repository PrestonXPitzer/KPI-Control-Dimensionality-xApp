import csv
import json
from pathlib import Path
import tempfile
import unittest

from ranlab.dataset import build_dataset_report


class DatasetTests(unittest.TestCase):
    def write_jsonl(self, directory, name, records):
        (directory / name).write_text("".join(json.dumps(record) + "\n" for record in records))

    def test_temporal_export_joins_config_and_same_cycle_cell_kpis(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trial = root / "passed"
            trial.mkdir()
            (trial / "result.json").write_text(json.dumps({"status": "passed"}))
            base = "2026-09-21T12:00:00"
            event = {"phase": "dl_measurement", "start": 1789991999.0, "end": 1789992010.0,
                     "config": {"traffic": {"active_direction": "dl", "offered_rate_mbps": 5,
                                                "packet_size_bytes": 512},
                                "harq": {"dl_max_rounds": 4}}}
            self.write_jsonl(trial, "config-events.jsonl", [event])
            records = [
                {"trial_id": "t1", "timestamp": base + ".003000Z", "phase": "dl_measurement",
                 "trial_time_s": 1, "phase_time_s": .5, "cell_id": "cell0",
                 "ue": {"logical_id": "ue1", "rnti": "1234"},
                 "radio_measurements": {"ssb_rsrp_dbm": -70, "ssb_sinr_db": None},
                 "dl": {"mcs": 9, "bler": .1, "allocated_prbs": None,
                        "harq_rounds_total": [10, 1]},
                 "ul": {"mcs": 8}, "availability": {"dl": True, "ul": True},
                 "csi": {"cqi": None}},
                {"trial_id": "t1", "timestamp": base + ".031000Z", "phase": "dl_measurement",
                 "trial_time_s": 1.03, "phase_time_s": .53, "cell_id": "cell0",
                 "ue": {"logical_id": "ue2", "rnti": "5678"}, "dl": {"mcs": 7},
                 "availability": {"dl": True, "ul": False}},
                {"trial_id": "t1", "timestamp": base + ".004000Z", "phase": "dl_warmup",
                 "ue": {"logical_id": "ue1"}, "dl": {"mcs": 4}},
            ]
            self.write_jsonl(trial, "ue-kpis.jsonl", records)
            self.write_jsonl(trial, "cell-kpis.jsonl", [{
                "timestamp": base + ".000000Z", "phase": "dl_measurement",
                "scheduler": {"active_ues": 2, "dl_prb_utilization": None, "ul_prb_utilization": .5},
                "aggregate_goodput_mbps": {"dl": 10.5}, "availability": {"ul_used_prbs": True},
            }])

            output = root / "dataset.csv"
            report = build_dataset_report([trial], output)
            self.assertEqual(len(report["rows"]), 2)
            first, second = report["rows"]
            self.assertEqual(first["config.traffic.offered_rate_mbps"], 5)
            self.assertEqual(first["config.traffic.packet_size_bytes"], 512)
            self.assertEqual(first["cell.scheduler.active_ues"], 2)
            self.assertNotIn("cell.scheduler.active_ues", second)
            self.assertNotIn("kpi.csi.cqi", first)
            self.assertNotIn("kpi.dl.allocated_prbs", first)
            with output.open(newline="") as stream:
                table = list(csv.DictReader(stream))
            self.assertEqual(len(table), 2)
            self.assertEqual(table[1]["cell.scheduler.active_ues"], "")
            self.assertIn("kpi.ul.mcs", table[0])

    def test_skips_failed_and_unusable_trials(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            failed = root / "failed"
            failed.mkdir()
            (failed / "result.json").write_text(json.dumps({"status": "failed"}))
            passed = root / "passed"
            passed.mkdir()
            (passed / "result.json").write_text(json.dumps({"status": "passed"}))
            report = build_dataset_report([failed, passed], root / "dataset.csv")
            self.assertEqual(report["rows"], [])
            self.assertEqual([item["reason"] for item in report["skipped"]],
                             ["trial_status: failed", "config_events_unavailable"])

    def test_export_uses_only_acknowledged_channel_epoch_at_observation_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trial = root / "passed"
            trial.mkdir()
            (trial / "result.json").write_text(json.dumps({"status": "passed"}))
            self.write_jsonl(trial, "config-events.jsonl", [{
                "phase": "dl_measurement", "start": 100.0, "end": 200.0,
                "config": {"channel": {"model": "awgn", "snr_db": 64}},
            }])
            self.write_jsonl(trial, "ue-kpis.jsonl", [
                {"trial_id": "t", "timestamp": "1970-01-01T00:01:50Z", "phase": "dl_measurement",
                 "ue": {"logical_id": "ue1"}, "dl": {"mcs": 10}},
                {"trial_id": "t", "timestamp": "1970-01-01T00:02:10Z", "phase": "dl_measurement",
                 "ue": {"logical_id": "ue1"}, "dl": {"mcs": 9}},
            ])
            self.write_jsonl(trial, "channel-events.jsonl", [{
                "phase": "dl_measurement", "applied_at": 115.0,
                "controller": "rfsim_telnet", "model": "rfsimu_channel_enB0",
                "requested_phase_time_s": 10, "actual_phase_time_s": 10.1,
                "effective_channel": {"snr_db": 55, "noise_power_db": -91, "path_loss_db": 20},
            }])
            rows = build_dataset_report([trial], root / "dataset.csv")["rows"]
            self.assertEqual(len(rows), 2)
            self.assertNotIn("config.channel_runtime.effective.snr_db", rows[0])
            self.assertEqual(rows[1]["config.channel_runtime.effective.snr_db"], 55)


if __name__ == "__main__":
    unittest.main()
