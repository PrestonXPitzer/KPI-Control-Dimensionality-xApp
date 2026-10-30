from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
import yaml

from ranlab.config import ConfigError, DEFAULTS, VENDOR, load_config
from ranlab.deployment import render


class ConfigTests(unittest.TestCase):
    def test_sequential_attach_is_explicit_and_boolean(self):
        self.assertFalse(load_config({})["scenario"]["sequential_attach"])
        self.assertTrue(load_config({"scenario": {"sequential_attach": True}})["scenario"]["sequential_attach"])
        with self.assertRaises(ConfigError):
            load_config({"scenario": {"sequential_attach": 1}})

    def test_e2_mode_validation_and_legacy_controller_exclusion(self):
        self.assertFalse(load_config({})["e2"]["enabled"])
        self.assertTrue(load_config({"e2": {"enabled": True}})["e2"]["enabled"])
        with self.assertRaisesRegex(ConfigError, "cannot be combined"):
            load_config({"e2": {"enabled": True}, "online_controller": {"enabled": True}})

    def test_e2_actions_require_complete_valid_bidirectional_schedule(self):
        action = {"dl_max_mcs": 20, "ul_max_mcs": 18, "dl_harq_round_max": 3,
                  "ul_harq_round_max": 2, "min_grant_prb": 5}
        epoch = {"epoch_id": "base", "action": action}
        cfg = load_config({"e2": {"enabled": True, "control": {"schedule": [epoch]}},
                           "traffic": {"dl": {"enabled": True}, "ul": {"enabled": True}}})
        self.assertEqual(cfg["e2"]["control"]["schedule"][0]["action"], action)
        with self.assertRaises(ConfigError):
            load_config({"e2": {"control": {"schedule": [epoch]}}})
        with self.assertRaises(ConfigError):
            load_config({"e2": {"enabled": True, "control": {"schedule": [
                {"epoch_id": "bad", "action": {**action, "ul_max_mcs": 29}}]}}})
        with self.assertRaises(ConfigError):
            load_config({"e2": {"enabled": True, "control": {"schedule": [epoch]}},
                         "traffic": {"ul": {"enabled": False}}})
    def test_examples(self):
        for path in Path("examples").glob("*.yaml"):
            with self.subTest(path=path):
                load_config(path)

    def test_invalid_controls(self):
        cases = [{"msc": {}}, {"mcs": {"dl_max": True}}, {"mcs": {"dl_min": 20, "dl_max": 9}},
                 {"mcs": {"dl_max": 29}}, {"scheduler": {"policy": "rr"}},
                 {"scheduler": {"min_grant_prb": 107}}, {"scheduler": {"min_grant_prb": 7}}, {"harq": {"dl_max_rounds": 0}},
                 {"harq": {"ul_processes": 8}}, {"harq": {"dl_processes": 32}},
                 {"radio": {"scs_khz": 15}}, {"radio": {"experimental": True, "scs_khz": 15}},
                 {"radio": {"experimental": True, "tdd": {"dl_slots": 10}}},
                 {"radio": {"experimental": True, "tdd": {"dl_symbols": 12, "ul_symbols": 4}}},
                 {"radio": {"experimental": "yes"}}, {"traffic": {"rate_mbps": float("nan")}},
                 {"timeouts": {"startup_seconds": -1}}, {"radio": {"tdd": []}}]
        for case in cases:
            with self.subTest(case=case), self.assertRaises(ConfigError):
                load_config(case)

    def test_duplicate_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.yaml"
            path.write_text("mcs:\n  dl_max: 10\n  dl_max: 20\n")
            with self.assertRaisesRegex(ConfigError, "Duplicate"):
                load_config(path)

    def test_per_ue_offered_rates_require_one_nonnegative_rate_per_ue(self):
        config = load_config({"scenario": {"ue_count": 3}, "traffic": {
            "dl": {"per_ue_offered_rate_mbps": [1, 2.5, 4]}}})
        self.assertEqual(config["traffic"]["dl"]["per_ue_offered_rate_mbps"], [1, 2.5, 4])
        for rates in ([1, 2], [1, -2, 3], [1, float("nan"), 3]):
            with self.subTest(rates=rates), self.assertRaises(ConfigError):
                load_config({"scenario": {"ue_count": 3}, "traffic": {
                    "dl": {"per_ue_offered_rate_mbps": rates}}})

    def test_render_controls_and_pinned_deployment(self):
        config = load_config({"mcs": {"dl_max": 9}, "scheduler": {"min_grant_prb": 10},
                              "harq": {"dl_max_rounds": 2, "dl_processes": 8}})
        with tempfile.TemporaryDirectory() as tmp:
            manifest = render(config, tmp)
            gnb = yaml.safe_load((Path(tmp) / "gnb.yaml").read_text())
            compose = yaml.safe_load((Path(tmp) / "compose.yaml").read_text())
            self.assertEqual(gnb["MACRLCs"][0]["dl_max_mcs"], 9)
            self.assertEqual(gnb["MACRLCs"][0]["min_grant_prb"], 10)
            self.assertEqual(gnb["MACRLCs"][0]["dl_harq_round_max"], 2)
            self.assertEqual(gnb["gNBs"][0]["num_dlharq"], 8)
            self.assertEqual(gnb["security"]["drb_ciphering"], "yes")
            self.assertEqual(gnb["RUs"][0]["local_rf"], "yes")
            for service in compose["services"].values():
                self.assertIn("@sha256:", service["image"])
                self.assertNotIn("container_name", service)
            self.assertEqual(compose["services"]["ue-traffic"]["network_mode"], "service:oai-nr-ue")
            for name in ("oai-gnb", "oai-nr-ue"):
                self.assertNotIn("SYS_NICE", compose["services"][name]["cap_add"])
                self.assertEqual(compose["services"][name]["ulimits"]["memlock"], {"soft": -1, "hard": -1})
            self.assertIn("--numerology 1", manifest["ue_options"])
            self.assertEqual(len(manifest["rendered_hashes"]), 4)

    def test_render_adds_matching_flexric_kpm_services_only_when_enabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = render(load_config({"e2": {"enabled": True}, "scenario": {"ue_count": 6}}), tmp)
            compose = yaml.safe_load((Path(tmp) / "compose.yaml").read_text())
            self.assertEqual(manifest["e2"]["e2ap_version"], "E2AP_V3")
            self.assertEqual(manifest["e2"]["kpm_version"], "KPM_V3_00")
            self.assertIn("e2_agent:", (Path(tmp) / "gnb.yaml").read_text())
            self.assertEqual(compose["services"]["near-rt-ric"]["networks"]["public_net"]["ipv4_address"], "192.168.71.160")
            self.assertEqual(compose["services"]["kpm-xapp"]["environment"]["XAPP_DURATION"], "-1")
            self.assertEqual(compose["services"]["kpm-xapp"]["command"][-1], "/usr/local/flexric/xApp/c/monitor/xapp_kpm_moni")
            self.assertTrue((Path(tmp) / "flexric.conf").exists())

    def test_render_mounts_validated_rc_action_schedule_into_combined_xapp(self):
        schedule = [{"epoch_id": "axis-one", "action": {
            "dl_max_mcs": 20, "ul_max_mcs": 18, "dl_harq_round_max": 3,
            "ul_harq_round_max": 2, "min_grant_prb": 5}}]
        config = load_config({"scenario": {"ue_count": 6},
                              "e2": {"enabled": True, "control": {"schedule": schedule}}})
        with tempfile.TemporaryDirectory() as tmp:
            manifest = render(config, tmp)
            compose = yaml.safe_load((Path(tmp) / "compose.yaml").read_text())
            service = compose["services"]["kpm-xapp"]
            self.assertEqual(service["environment"]["RANLAB_ACTION_FILE"], "/etc/ranlab/actions.csv")
            self.assertTrue(any("e2-actions.csv:/etc/ranlab/actions.csv:ro" in volume
                                for volume in service["volumes"]))
            self.assertEqual((Path(tmp) / "e2-actions.csv").read_text(),
                             "axis-one,20,18,3,2,5,2,10\n")
            self.assertEqual(manifest["e2"]["control_extension_revision"], "ranlab-rc-mac-neural-v1")

    def test_render_can_reconnect_xapp_between_bounded_action_chunks(self):
        schedule = [{"epoch_id": f"epoch-{i}", "action": {
            "dl_max_mcs": 20, "ul_max_mcs": 18, "dl_harq_round_max": 3,
            "ul_harq_round_max": 2, "min_grant_prb": 5}} for i in range(4)]
        config = load_config({"e2": {"enabled": True, "control": {
            "schedule": schedule, "action_chunk_size": 2}}})
        with tempfile.TemporaryDirectory() as tmp:
            render(config, tmp)
            compose = yaml.safe_load((Path(tmp) / "compose.yaml").read_text())
            service = compose["services"]["kpm-xapp"]
            self.assertEqual(service["command"], ["bash", "/etc/ranlab/xapp-action-supervisor.sh"])
            self.assertEqual(service["environment"]["RANLAB_ACTION_CHUNK_SIZE"], "2")
            self.assertTrue(any(volume.endswith("/e2-xapp-action-supervisor.sh:/etc/ranlab/xapp-action-supervisor.sh:ro")
                                for volume in service["volumes"]))

    def test_render_can_isolate_long_rc_schedule_from_persistent_kpm_client(self):
        schedule = [{"epoch_id": f"epoch-{i}", "action": {
            "dl_max_mcs": 20, "ul_max_mcs": 18, "dl_harq_round_max": 3,
            "ul_harq_round_max": 2, "min_grant_prb": 5}} for i in range(3)]
        config = load_config({"scenario": {"ue_count": 6}, "e2": {"enabled": True, "control": {
            "schedule": schedule, "separate_action_client": True,
            "action_chunk_size": 2}}})
        with tempfile.TemporaryDirectory() as tmp:
            render(config, tmp)
            compose = yaml.safe_load((Path(tmp) / "compose.yaml").read_text())
            service = compose["services"]["kpm-xapp"]
            self.assertEqual(service["command"], ["bash", "/etc/ranlab/xapp-action-supervisor.sh"])
            self.assertEqual(service["environment"]["RANLAB_SEPARATE_ACTION_CLIENT"], "1")
            self.assertEqual(service["environment"]["RANLAB_ACTION_CHUNK_SIZE"], "2")
            self.assertEqual(service["environment"]["RANLAB_ACTION_FILE"], "/etc/ranlab/actions.csv")
            self.assertTrue(any(volume.endswith("/e2-xapp-action-supervisor.sh:/etc/ranlab/xapp-action-supervisor.sh:ro")
                                for volume in service["volumes"]))

    def test_neural_mode_requires_e2_model_and_fixed_cadence(self):
        neural = {"mode": "neural", "neural": {"model_path": "artifacts/neural/controller.pt"}}
        with self.assertRaisesRegex(ConfigError, "requires e2.enabled"):
            load_config({"e2": {"control": neural}})
        with self.assertRaisesRegex(ConfigError, "fixed 2s settle"):
            load_config({"e2": {"enabled": True, "control": {
                **neural, "settle_seconds": 2, "measurement_seconds": 12,
                "neural": {"model_path": "model.pt", "inference_interval_seconds": 15}}}})
        config = load_config({"e2": {"enabled": True, "control": {
                                  **neural, "settle_seconds": 2, "measurement_seconds": 12}},
                              "scenario": {"ue_count": 6},
                              "traffic": {"dl": {"enabled": True}, "ul": {"enabled": True}}})
        self.assertEqual(config["e2"]["control"]["mode"], "neural")

    def test_render_neural_sidecar_and_combined_xapp(self):
        with tempfile.TemporaryDirectory() as tmp:
            model = Path(tmp) / "controller.pt"
            model.write_bytes(b"test checkpoint placeholder")
            config = load_config({"e2": {"enabled": True, "control": {
                "mode": "neural", "settle_seconds": 2, "measurement_seconds": 12,
                "neural": {"model_path": str(model)}}},
                "traffic": {"dl": {"enabled": True}, "ul": {"enabled": True}}})
            render(config, Path(tmp) / "rendered")
            compose = yaml.safe_load((Path(tmp) / "rendered/compose.yaml").read_text())
            xapp = compose["services"]["kpm-xapp"]
            sidecar = compose["services"]["neural-sidecar"]
            self.assertEqual(xapp["environment"]["RANLAB_NEURAL_HOST"], "neural-sidecar")
            self.assertIn("neural-sidecar", xapp["depends_on"])
            self.assertIn(f"{model}:/models/controller.pt:ro", sidecar["volumes"])

    def test_online_bridge_mode_renders_exposed_sidecar_and_xapp_connection(self):
        config = load_config({"e2": {"enabled": True,
                                     "control": {"mode": "bridge"}},
                              "scenario": {"ue_count": 6}})
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "ranlab-test-trial"
            render(config, directory)
            compose = yaml.safe_load((directory / "compose.yaml").read_text())
        xapp = compose["services"]["kpm-xapp"]
        bridge = compose["services"]["neural-sidecar"]
        self.assertEqual(xapp["environment"]["RANLAB_BRIDGE_MODE"], "1")
        self.assertEqual(xapp["environment"]["RANLAB_NEURAL_HOST"], "neural-sidecar")
        self.assertIn("127.0.0.1:8787:8787", bridge["ports"])
        self.assertIn("--bridge", bridge["command"])
        self.assertIn("--trial-id", bridge["command"])

    def test_online_bridge_report_period_matches_one_second_kpm_subscription(self):
        with self.assertRaisesRegex(ConfigError, "report_period_ms must be an integer in \\[1000, 1000\\]"):
            load_config({"e2": {"enabled": True, "control": {
                "mode": "bridge", "bridge": {"report_period_ms": 500}}}})

    def test_channel_profile_is_normalized_and_rendered_as_controller_contract(self):
        config = load_config({"channel": {"model": "awgn", "snr_db": 64, "controller": "rfsim_telnet",
                                           "profile": [
                                               {"phase": "dl_measurement", "at_seconds": 0, "snr_db": 60},
                                               {"phase": "dl_measurement", "at_seconds": 5, "path_loss_db": 30},
                                           ]}})
        points = config["channel"]["profile"]
        self.assertEqual(points[0]["effective_channel"]["noise_power_db"], -96.0)
        self.assertEqual(points[1]["effective_channel"]["path_loss_db"], 30)
        with tempfile.TemporaryDirectory() as tmp:
            manifest = render(config, tmp)
            profile = json.loads((Path(tmp) / "channel-profile.json").read_text())
            self.assertEqual(profile["time_base"], "phase_time_s")
            self.assertEqual(profile["epochs"], points)
            self.assertEqual(manifest["channel_profile_runtime_status"], "rfsim_telnet_scheduled")
            self.assertIn("--telnetsrv", manifest["ue_options"])
            self.assertTrue(compose := yaml.safe_load((Path(tmp) / "compose.yaml").read_text()))
            self.assertEqual(compose["services"]["oai-nr-ue"]["image"], manifest["channel_controller_image"])

    def test_channel_profile_rejects_invalid_epochs(self):
        for profile in (
            [{"phase": "dl_measurement", "at_seconds": 0}],
            [{"phase": "not_a_phase", "at_seconds": 0, "snr_db": 60}],
            [{"phase": "dl_measurement", "at_seconds": 1, "snr_db": 60},
             {"phase": "dl_measurement", "at_seconds": 1, "snr_db": 61}],
        ):
            with self.subTest(profile=profile), self.assertRaises(ConfigError):
                load_config({"channel": {"model": "awgn", "snr_db": 64, "profile": profile}})

    def test_channel_profile_requires_explicit_runtime_controller(self):
        with self.assertRaisesRegex(ConfigError, "controller"):
            load_config({"channel": {"model": "awgn", "snr_db": 64,
                                     "profile": [{"phase": "dl_measurement", "at_seconds": 0, "snr_db": 60}]}})

    def test_render_generates_multiple_ues_and_subscribers(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = render(load_config({"scenario": {"ue_count": 3}}), tmp)
            compose = yaml.safe_load((Path(tmp) / "compose.yaml").read_text())
            self.assertEqual([name for name in compose["services"] if name.startswith("oai-nr-ue")],
                             ["oai-nr-ue", "oai-nr-ue2", "oai-nr-ue3"])
            self.assertEqual([name for name in compose["services"] if name.startswith("ue-traffic")],
                             ["ue-traffic", "ue-traffic2", "ue-traffic3"])
            self.assertEqual([name for name in compose["services"] if name.startswith("ul-receiver")],
                             ["ul-receiver", "ul-receiver2", "ul-receiver3"])
            self.assertEqual([compose["services"][name]["networks"]["traffic_net"]["ipv4_address"]
                              for name in ("ul-receiver", "ul-receiver2", "ul-receiver3")],
                             ["192.168.72.136", "192.168.72.137", "192.168.72.138"])
            self.assertIn("208990100001102", (Path(tmp) / "ue-3.yaml").read_text())
            self.assertIn("208990100001102", (Path(tmp) / "oai_db.sql").read_text())

    def test_alternative_profile_coordinates_both_ends(self):
        # Static coordination test only; this profile is intentionally not claimed
        # to be a validated 15-kHz radio deployment.
        with tempfile.TemporaryDirectory() as tmp:
            profile = {"serving_cell": yaml.safe_load((VENDOR / "gnb.yaml").read_text())["gNBs"][0]["servingCellConfigCommon"][0],
                       "ue_center_frequency_hz": 3319680000}
            path = Path(tmp) / "profile.yaml"
            path.write_text(yaml.safe_dump(profile))
            config = load_config({"radio": {"scs_khz": 15, "experimental": True, "profile_file": str(path),
                                             "tdd": {"dl_slots": 3, "ul_slots": 1}}})
            manifest = render(config, Path(tmp) / "rendered")
            gnb = yaml.safe_load((Path(tmp) / "rendered/gnb.yaml").read_text())
            cell = gnb["gNBs"][0]["servingCellConfigCommon"][0]
            self.assertEqual(cell["dl_subcarrierSpacing"], 0)
            self.assertEqual(cell["initialULBWPsubcarrierSpacing"], 0)
            self.assertIn("--numerology 0", manifest["ue_options"])
            self.assertEqual(manifest["radio_validation"], "experimental-unvalidated")


if __name__ == "__main__":
    unittest.main()
