import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ranlab.m1_validation import check_isolation


def test_detects_swapped_ue_arrivals_and_missing_counter():
    with TemporaryDirectory() as tmp:
        path = Path(tmp)
        (path / "oai-nr-ue.log").write_text("RNTI 0x101\n")
        (path / "oai-nr-ue2.log").write_text("RNTI 0x102\n")
        (path / "result.json").write_text(json.dumps({"status": "passed", "traffic": {
            "ue1_dl_measurement": {"receiver_bytes": 100},
            "ue2_dl_measurement": {"receiver_bytes": 400}}}))
        def records(first, second):
            rows = []
            for ue, rnti, delta in ((1, 0x101, first), (2, 0x102, second)):
                for _ in range(2):
                    rows.append({"phase": "dl_measurement", "e2": {"ran_ue_id": ue,
                        "research": {"rnti": rnti, "ue_generation": ue},
                        "research_interval": {"counter_deltas": {"dl_rlc_arrival_bytes": delta}}}})
            (path / "ue-kpis.jsonl").write_text("\n".join(map(json.dumps, rows)))
        records(50, 200)
        assert check_isolation(path, 2)["status"] == "passed"
        records(200, 50)
        assert check_isolation(path, 2)["status"] == "failed"
        records(None, 200)
        assert check_isolation(path, 2)["status"] == "failed"
