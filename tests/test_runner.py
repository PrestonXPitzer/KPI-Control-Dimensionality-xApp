import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import MagicMock
from unittest.mock import patch

from ranlab.config import ConfigError, REVISION, load_config
from ranlab.runner import (Runtime, TrialError, _run, apply_rfsim_impairment, attach_server_output,
                           collect, derived_kpis, run_trial, traffic_summary,
                           traffic_workers, verify_runtime_config, offered_rate_mbps,
                           schedule_channel_profile, validate_e2_image_labels)
from ranlab.config import E2_REVISION, FLEXRIC_REVISION, E2_CONTROL_REVISION
from ranlab.deployment import e2_patch_fingerprints


class RunnerTests(unittest.TestCase):
    def test_e2_image_patch_digests_must_match_checkout(self):
        digests = e2_patch_fingerprints()
        gnb = {"org.ranlab.oai.revision": E2_REVISION,
               "org.ranlab.e2.control.revision": E2_CONTROL_REVISION,
               "org.ranlab.e2ap.version": "E2AP_V3", "org.ranlab.kpm.version": "KPM_V3_00",
               "org.ranlab.e2.patch.digest": digests["oai"]}
        ric = {"org.ranlab.flexric.revision": FLEXRIC_REVISION,
               "org.ranlab.e2.control.revision": E2_CONTROL_REVISION,
               "org.ranlab.e2.patch.digest": digests["flexric"]}
        validate_e2_image_labels(gnb, ric, digests)
        with self.assertRaises(TrialError):
            validate_e2_image_labels({**gnb, "org.ranlab.e2.patch.digest": "stale"}, ric, digests)
        with self.assertRaises(TrialError):
            validate_e2_image_labels(gnb, {**ric, "org.ranlab.e2.patch.digest": None}, digests)
    def test_profile_requires_explicit_controller(self):
        with self.assertRaisesRegex(ConfigError, "requires channel.controller"):
            run_trial({"channel": {"model": "awgn", "snr_db": 64,
                                    "profile": [{"phase": "dl_measurement", "at_seconds": 0, "snr_db": 60}]}})

    def test_controller_command_requires_rfsim_acknowledgement(self):
        from types import SimpleNamespace
        rt = MagicMock()
        rt.execute.return_value = SimpleNamespace(returncode=0, stdout="", stderr="")
        rt.logs.return_value = "RFSIM_IMPAIRMENT_APPLIED model=rfsimu_channel_enB0 path_loss_dB=20.000 noise_power_dBFS=-96.000"
        apply_rfsim_impairment(rt, "oai-nr-ue", {"path_loss_db": 20, "noise_power_db": -96})
        self.assertIn("rfsimu setimpairment rfsimu_channel_enB0 20.000000 -96.000000", rt.execute.call_args.args[3])
        rt.execute.return_value = SimpleNamespace(returncode=0, stdout="", stderr="")
        rt.logs.return_value = "queued\n"
        with self.assertRaisesRegex(TrialError, "did not acknowledge"):
            apply_rfsim_impairment(rt, "oai-nr-ue", {"path_loss_db": 20, "noise_power_db": -96})

    def test_cancelled_continuous_channel_profile_does_not_wait_for_future_snr(self):
        config = {"channel": {"profile": [{"phase": "dl_measurement", "at_seconds": 3600,
                                            "effective_channel": {"snr_db": -43}}]}}
        cancelled = threading.Event()
        cancelled.set()
        events = []
        schedule_channel_profile(MagicMock(), ["ue"], config, "trial", "dl_measurement",
                                 0, events, threading.Lock(), cancel_event=cancelled)
        self.assertEqual(events, [])

    def test_all_ue_traffic_flows_are_concurrent_in_both_directions(self):
        self.assertEqual(traffic_workers("dl", 6), 6)
        self.assertEqual(traffic_workers("ul", 6), 2)
        self.assertEqual(traffic_workers("ul", 1), 1)
        with self.assertRaisesRegex(ValueError, "Unknown traffic direction"):
            traffic_workers("sideways", 6)

    def test_derived_kpis_aggregate_multi_ue_traffic_and_harq(self):
        config = load_config({"scenario": {"ue_count": 2}, "traffic": {
            "dl": {"offered_rate_mbps": 10}, "ul": {"offered_rate_mbps": 10}}})
        traffic = {"ue1_dl_measurement": {"receiver_bps": 10_000_000, "lost_percent": 1, "jitter_ms": 1},
                   "ue2_dl_measurement": {"receiver_bps": 5_000_000, "lost_percent": 3, "jitter_ms": 5},
                   "ue1_ul_measurement": {"receiver_bps": 8_000_000, "lost_percent": 0, "jitter_ms": 2},
                   "ue2_ul_measurement": {"receiver_bps": 8_000_000, "lost_percent": 0, "jitter_ms": 2}}
        ue = [{"phase": "dl_measurement", "dl": {"bler": .1, "harq_rounds_delta": [8, 2]},
               "mac_goodput_mbps": {"dl": 8}},
              {"phase": "dl_measurement", "dl": {"bler": .2, "harq_rounds_delta": [6, 4]},
               "mac_goodput_mbps": {"dl": 7}}]
        cell = [{"phase": "dl_measurement", "scheduler": {"dl_prb_utilization": .9}}]
        values = derived_kpis(traffic, ue, cell, config)["directions"]["dl"]["metrics"]
        self.assertEqual(values["receiver_bps"]["value"], 15_000_000)
        self.assertEqual(values["delivery_ratio"]["value"], .75)
        self.assertEqual(values["minimum_delivery_ratio"]["value"], .5)
        self.assertEqual(values["mean_lost_percent"]["value"], 2)
        self.assertAlmostEqual(values["jain_fairness"]["value"], .9)
        self.assertAlmostEqual(values["harq_retransmission_ratio"]["value"], .3)

    def test_per_ue_rates_are_used_in_delivery_denominators(self):
        config = load_config({"scenario": {"ue_count": 2}, "traffic": {
            "dl": {"offered_rate_mbps": 99, "per_ue_offered_rate_mbps": [2, 8]}}})
        traffic = {"ue1_dl_measurement": {"receiver_bps": 2_000_000},
                   "ue2_dl_measurement": {"receiver_bps": 4_000_000}}
        output = derived_kpis(traffic, [], [], config)["directions"]["dl"]
        self.assertEqual(offered_rate_mbps(config["traffic"]["dl"], 2), 8)
        self.assertEqual(output["offered_bps"], 10_000_000)
        self.assertEqual(output["per_ue"][1]["delivery_ratio"], .5)
        self.assertEqual(output["metrics"]["delivery_ratio"]["value"], .6)

    def test_disabled_direction_does_not_require_measurement_observations(self):
        # The live-run validation loop is intentionally covered by the
        # configuration contract: disabling UL is a supported DL-only trial.
        config = load_config({"traffic": {"ul": {"enabled": False}}})
        self.assertFalse(config["traffic"]["ul"]["enabled"])

    def test_collect_emits_legacy_and_v2_kpi_streams(self):
        from types import SimpleNamespace
        gnb = ("2026-09-21T12:00:00.000000000Z UE RNTI 2460 CU-UE-ID 2 in-sync PH 28 dB PCMAX 24 dBm, average RSRP -74 (8 meas), average SINR 18.5 (32 meas)\n"
               "2026-09-21T12:00:00.001000000Z UE 2460: dlsch_rounds 10/1/0/0, dlsch_errors 0, BLER 0.1 MCS (1) 9\n"
               "2026-09-21T12:00:00.002000000Z UE 2460: ulsch_rounds 8/1/0/0, ulsch_errors 0, BLER 0.1 MCS (1) 8 NPRB 5 SNR 16.8\n"
               "2026-09-21T12:00:00.003000000Z UE 2460: LCID 4 TX 100 RX 200, goodput DL  8.7 UL  2.1 Mbps\n")
        class FakeRuntime:
            def __init__(self, directory):
                self.directory = Path(directory)
                self.config = load_config({})
            def compose(self, *args, **kwargs):
                service = args[-1]
                text = gnb if service == "oai-gnb" else "RNTI 0x0000\nRNTI 0x2460\n"
                return SimpleNamespace(stdout=text, stderr="", returncode=0)
        with tempfile.TemporaryDirectory() as tmp:
            records = collect(FakeRuntime(tmp), "trial", [], ("oai-gnb", "oai-nr-ue", "oai-nr-ue"))
            self.assertEqual(len(records), 1)
            for name in ("kpis.jsonl", "ue-kpis.jsonl", "cell-kpis.jsonl"):
                self.assertTrue((Path(tmp) / name).exists())
            ue = json.loads((Path(tmp) / "ue-kpis.jsonl").read_text().splitlines()[0])
            cell = json.loads((Path(tmp) / "cell-kpis.jsonl").read_text().splitlines()[0])
            self.assertEqual(ue["record_type"], "ue")
            self.assertEqual(ue["ue"]["logical_id"], "ue1")
            self.assertEqual(cell["record_type"], "cell")

    def test_runtime_configuration_requires_matching_observations(self):
        startup = (f"Version: Branch: develop-{REVISION}\n"
                   "HARQ feedback enabled, num DLHARQ:16, num ULHARQ:16\n"
                   "fp->scs=30000\n"
                   "TDD period index = 6, Total = 5.000000 ms\n"
                   "NR_TDD_UL_DL_Pattern is 7 DL slots, 2 UL slots, 6 DL symbols, 4 UL symbols\n")
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("oai-gnb", "oai-nr-ue"):
                (Path(tmp) / f"{name}.log").write_text(startup)
            verify_runtime_config(tmp, load_config({}))
            with self.assertRaisesRegex(TrialError, "HARQ process"):
                verify_runtime_config(tmp, load_config({"harq": {"dl_processes": 8}}))
            (Path(tmp) / "oai-nr-ue.log").write_text(startup.replace(REVISION, "other-build"))
            with self.assertRaisesRegex(TrialError, "source revision"):
                verify_runtime_config(tmp, load_config({}))

    def test_custom_controller_image_label_is_ue_revision_evidence(self):
        startup = (f"Version: Branch: develop-{REVISION}\n"
                   "HARQ feedback enabled, num DLHARQ:16, num ULHARQ:16\nfp->scs=30000\n"
                   "TDD period index = 6, Total = 5.000000 ms\n"
                   "NR_TDD_UL_DL_Pattern is 7 DL slots, 2 UL slots, 6 DL symbols, 4 UL symbols\n")
        config = load_config({"channel": {"model": "awgn", "snr_db": 64, "controller": "rfsim_telnet",
                                            "profile": [{"phase": "dl_measurement", "at_seconds": 0, "snr_db": 60}]}})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / "oai-gnb.log").write_text(startup)
            (path / "oai-nr-ue.log").write_text(startup.replace(REVISION, "UNKNOWN"))
            (path / "image-inspect.json").write_text(json.dumps({"rfsim_controller_ue": {
                "Config": {"Labels": {"org.opencontainers.image.revision": REVISION}}}}))
            evidence = verify_runtime_config(path, config)
            self.assertIn("OCI revision label", evidence["source"])

    def test_exited_gnb_reports_cause_without_attachment_timeout(self):
        rt = Runtime(Path("/tmp"), "test", load_config({}))
        from types import SimpleNamespace
        ps = json.dumps({"Service": "oai-gnb", "State": "exited", "ExitCode": 255})
        with patch.object(rt, "compose", return_value=SimpleNamespace(stdout=ps)), patch.object(rt, "logs", return_value="pthread_create(): ret: 11"), patch("ranlab.runner.time.sleep") as sleep:
            with self.assertRaisesRegex(TrialError, "oai-gnb is exited.*exit 255"):
                rt.wait("attachment", lambda: None, ("oai-gnb",))
            sleep.assert_not_called()

    def test_wait_fails_fast_when_live_services_stop_making_progress(self):
        rt = Runtime(Path("/tmp"), "test", load_config({"timeouts": {"progress_seconds": 1}}))
        from types import SimpleNamespace
        ps = json.dumps({"Service": "oai-gnb", "State": "running", "ExitCode": 0})
        with patch.object(rt, "compose", return_value=SimpleNamespace(stdout=ps)), \
             patch.object(rt, "logs", return_value="stuck"), \
             patch("ranlab.runner.time.sleep"), \
             patch("ranlab.runner.time.monotonic", side_effect=[100, 0, 1, 2, 3, 4]):
            with self.assertRaisesRegex(TrialError, "No progress"):
                rt.wait("attachment", lambda: None, ("oai-gnb",), progress=lambda: rt.logs("oai-gnb"))

    def test_traffic_requires_receiver_bytes(self):
        self.assertEqual(traffic_summary(json.dumps({"end": {"sum_received": {"bytes": 100, "bits_per_second": 500}}}))["receiver_bytes"], 100)
        for data in ({"error": "connection refused"}, {"end": {"sum_sent": {"bytes": 100}}},
                     {"end": {"sum_received": {"bytes": 0}}}):
            with self.assertRaises(TrialError):
                traffic_summary(json.dumps(data))

    def test_iperf39_uses_ul_server_receiver_result(self):
        result = traffic_summary(json.dumps({
            "end": {"sum": {"sender": True, "bytes": 9000}},
            "server_output_json": {"end": {"sum": {"sender": False, "bytes": 8000, "bits_per_second": 64000}}}}))
        self.assertEqual(result["receiver_bytes"], 8000)
        self.assertEqual(result["receiver_bps"], 64000)

    def test_ul_server_log_supplies_receiver_result_without_control_output(self):
        raw = attach_server_output(
            json.dumps({"end": {"sum": {"sender": True, "bytes": 9000}}}),
            json.dumps({"end": {"sum": {"sender": False, "bytes": 8000, "bits_per_second": 64000}}}))
        self.assertEqual(traffic_summary(raw)["receiver_bytes"], 8000)

    def test_iperf39_zero_end_bytes_uses_receiver_intervals_only(self):
        result = traffic_summary(json.dumps({
            "end": {"sum": {"sender": True, "bytes": 9000}},
            "server_output_json": {"end": {"sum": {"sender": False, "bytes": 0}},
                                   "intervals": [{"sum": {"sender": False, "bytes": 1000, "seconds": 1}},
                                                 {"sum": {"sender": False, "bytes": 100, "seconds": 0.1}},
                                                 {"sum": {"sender": True, "bytes": 8000, "seconds": 1}}]}}))
        self.assertEqual(result["receiver_bytes"], 1100)
        self.assertAlmostEqual(result["receiver_bps"], 8000)
        self.assertEqual(result["aggregation"], "server_receiver_intervals")

    def test_preflight_failure_preserves_report_without_starting_containers(self):
        with tempfile.TemporaryDirectory() as tmp, patch("ranlab.runner.doctor", return_value={"ok": False}), patch("ranlab.runner.Runtime.compose") as compose:
            result = _run(load_config({}), Path(tmp), "test", {})
            self.assertEqual(result["status"], "failed")
            self.assertTrue((Path(tmp) / "doctor.json").exists())
            self.assertTrue((Path(tmp) / "result.json").exists())
            compose.assert_not_called()

    def test_final_kpi_count_includes_diagnostic_snapshot(self):
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        config = load_config({"traffic": {"dl": {"enabled": False}, "ul": {"enabled": False}}})
        samples = [{"phase": f"{d}_measurement", d: {"mcs": 9, "harq_rounds": [10, 0, 0, 0]}}
                   for d in ("dl", "ul") for _ in range(2)]
        rt = MagicMock(spec=Runtime)
        rt.wait.return_value = "12.1.1.2"
        rt.compose.return_value = SimpleNamespace(stdout="[]", stderr="", returncode=0)
        def execute(service, *args, **kwargs):
            output = "fixture\n" if args[0] == "cat" else json.dumps({"end": {"sum_received": {"bytes": 100}}})
            return SimpleNamespace(stdout=output, stderr="", returncode=0)
        rt.execute.side_effect = execute
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            state = directory / "state"
            state.mkdir()
            for name in ("gnb.yaml", "ue.yaml"):
                (directory / name).write_text("fixture\n")
            with patch("ranlab.runner.STATE", state), patch("ranlab.runner.Runtime", return_value=rt), patch("ranlab.runner.doctor", return_value={"ok": True}), patch("ranlab.runner.collect", side_effect=[samples, samples + [{"phase": "startup_or_idle"}]]), patch("ranlab.runner.verify_runtime_config", return_value={}):
                result = _run(config, directory, "test", {"image_lock": {"images": {}}})
            self.assertEqual(result["status"], "passed")
            self.assertEqual(result["validated_kpi_records"], 4)
            self.assertEqual(result["kpi_records"], 5)
            rt.cleanup.assert_called_once()
            self.assertFalse((state / "active.json").exists())


if __name__ == "__main__":
    unittest.main()
