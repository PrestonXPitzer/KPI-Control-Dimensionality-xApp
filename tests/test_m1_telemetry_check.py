import json
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.check_m1_telemetry import check


def test_smoke_gate_requires_trial_and_six_independent_captures():
    with TemporaryDirectory() as tmp:
        path = Path(tmp)
        (path / "result.json").write_text(json.dumps({"status": "passed"}))
        records = []
        for ue in range(6):
            for sample in range(2):
                records.append({"phase": "dl_measurement", "timestamp": f"t{sample}",
                    "e2": {"ran_ue_id": ue, "timestamp_observed": True, "research": {"rnti": ue + 10,
                    "ue_generation": ue + 1, "dl_rlc_buffer_bytes": sample, "dl_last_mcs": 8},
                    "research_interval": {"counter_deltas": {"dl_round_0": sample}}}})
        (path / "ue-kpis.jsonl").write_text("\n".join(map(json.dumps, records)))
        assert check(path, 6)["status"] == "passed"
        assert check(path, 7)["status"] == "failed"
        (path / "result.json").write_text(json.dumps({"status": "failed"}))
        assert not check(path, 6)["checks"]["trial_succeeded"]
