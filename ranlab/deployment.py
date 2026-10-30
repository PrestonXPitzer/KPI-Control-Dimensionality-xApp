from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import yaml

from .config import (VENDOR, REVISION, E2_REVISION, FLEXRIC_REVISION,
                     E2_CONTROL_REVISION, load_profile)

ROOT = Path(__file__).resolve().parent.parent
SERVICES = ("mysql", "oai-amf", "oai-smf", "oai-upf", "oai-ext-dn", "oai-gnb", "oai-nr-ue")
CORE = SERVICES[:5]
UE_IMSI_BASE = 208990100001100
RFSIM_CONTROLLER_IMAGE = f"ranlab-oai-nr-ue-rfsim:{REVISION}"
GNB_CONTROLLER_IMAGE = f"ranlab-oai-gnb-controller:{REVISION}"
E2_GNB_IMAGE = f"ranlab-oai-gnb-e2:{E2_REVISION}-{E2_CONTROL_REVISION}"
FLEXRIC_IMAGE = f"ranlab-flexric:{FLEXRIC_REVISION}-ranlab-rc-mac-dual-client-v1"
NEURAL_IMAGE = "ranlab-neural-sidecar:torch-cpu-v1"


def e2_patch_fingerprints():
    """Digests of the exact ordered patch inputs used by the E2 build."""
    directory = ROOT / "vendor" / "e2"
    names = {
        "oai": ("oai-rc-control.patch", "oai-m1-telemetry.patch", "oai-m1-rlc-timing.patch",
                "oai-m1-rlc-lifecycle.patch"),
        "flexric": ("flexric-rc-control.patch", "flexric-ack-outcome.patch",
                    "flexric-neural-control.patch", "flexric-control-only.patch",
                    "flexric-m1-telemetry.patch", "flexric-online-bridge.patch"),
    }
    return {kind: hashlib.sha256(b"".join((directory / name).read_bytes() for name in files)).hexdigest()[:12]
            for kind, files in names.items()}


def ue_service_name(index):
    return "oai-nr-ue" if index == 1 else f"oai-nr-ue{index}"


def traffic_service_name(index):
    return "ue-traffic" if index == 1 else f"ue-traffic{index}"


def ul_receiver_service_name(index):
    return "ul-receiver" if index == 1 else f"ul-receiver{index}"


def ul_receiver_address(index):
    """Return the dedicated traffic-net address for one UL iperf receiver."""
    return f"192.168.72.{135 + index}"


def ue_service_names(count):
    return tuple(ue_service_name(index) for index in range(1, count + 1))


def ul_receiver_service_names(count):
    return tuple(ul_receiver_service_name(index) for index in range(1, count + 1))
IMAGE_TAGS = {
    "mysql": "mysql:9.6",
    "oai-amf": "oaisoftwarealliance/oai-amf:v2.2.1",
    "oai-smf": "oaisoftwarealliance/oai-smf:v2.2.1",
    "oai-upf": "oaisoftwarealliance/oai-upf:v2.2.1",
    "oai-ext-dn": "oaisoftwarealliance/trf-gen-cn5g:latest",
    "oai-gnb": "oaisoftwarealliance/oai-gnb:develop",
    "oai-nr-ue": "oaisoftwarealliance/oai-nr-ue:develop",
}


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def dump_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def image_lock():
    lock = json.loads((VENDOR / "images.lock.json").read_text())
    if lock["source_revision"] != REVISION or set(lock["images"]) != set(IMAGE_TAGS):
        raise ValueError("Image lock does not match the deployment")
    for name, entry in lock["images"].items():
        if not re.fullmatch(r"[a-z0-9./_-]+@sha256:[a-f0-9]{64}", entry["reference"]):
            raise ValueError(f"Invalid pinned image for {name}")
    return lock


def render(config, directory):
    directory = Path(directory).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    control_mode = config["e2"]["control"]["mode"]
    neural_mode = control_mode == "neural"
    bridge_mode = control_mode == "bridge"
    profile = load_profile(config)
    gnb = yaml.safe_load((VENDOR / "gnb.yaml").read_text())
    ue = yaml.safe_load((VENDOR / "ue.yaml").read_text())
    mac = gnb["MACRLCs"][0]
    for direction in ("dl", "ul"):
        for bound in ("min", "max"):
            mac[f"{direction}_{bound}_mcs"] = config["mcs"][f"{direction}_{bound}"]
        mac[f"{direction}_harq_round_max"] = config["harq"][f"{direction}_max_rounds"]
        gnb["gNBs"][0][f"num_{direction}harq"] = config["harq"][f"{direction}_processes"]
        mac[f"{direction}_bler_target_lower"] = config["link_adaptation"][f"{direction}_bler_target_lower"]
        mac[f"{direction}_bler_target_upper"] = config["link_adaptation"][f"{direction}_bler_target_upper"]
    mac["min_grant_prb"] = config["scheduler"]["min_grant_prb"]
    mac["ulsch_max_frame_inactivity"] = config["scheduler"]["ul_inactivity_frames"]
    ue_count = config["scenario"]["ue_count"]
    mac["stats_max_ue"] = ue_count
    gnb["gNBs"][0]["disable_harq"] = 0
    # Keep the MCS table fixed across trials; all accepted indices are valid in table 0.
    gnb["gNBs"][0]["force_256qam_off"] = 0 if config["link_adaptation"]["dl_256qam_enabled"] else 1
    gnb["gNBs"][0]["force_UL256qam_off"] = 0 if config["link_adaptation"]["ul_256qam_enabled"] else 1
    # These OAI fields are strings compared literally to "yes"/"no", not YAML
    # booleans. PyYAML's YAML-1.1 loader otherwise rewrites them to true/false.
    gnb["RUs"][0]["local_rf"] = "yes"
    gnb["security"]["drb_ciphering"] = "yes"
    gnb["security"]["drb_integrity"] = "no"
    cell = deepcopy(profile["serving_cell"])
    radio = config["radio"]
    mu = {15: 0, 30: 1}[radio["scs_khz"]]
    for key in ("dl_subcarrierSpacing", "ul_subcarrierSpacing", "initialDLBWPsubcarrierSpacing",
                "initialULBWPsubcarrierSpacing", "subcarrierSpacing", "referenceSubcarrierSpacing"):
        cell[key] = mu
    for direction in ("dl", "ul"):
        cell[f"{direction}_carrierBandwidth"] = radio["bandwidth_rb"]
    for direction in ("DL", "UL"):
        cell[f"initial{direction}BWPlocationAndBandwidth"] = 275 * (radio["bandwidth_rb"] - 1)
    tdd = radio["tdd"]
    cell["dl_UL_TransmissionPeriodicity"] = (0.5, 0.625, 1, 1.25, 2, 2.5, 5, 10).index(tdd["period_ms"])
    for key, field in (("dl_slots", "nrofDownlinkSlots"), ("ul_slots", "nrofUplinkSlots"),
                       ("dl_symbols", "nrofDownlinkSymbols"), ("ul_symbols", "nrofUplinkSymbols")):
        cell[field] = tdd[key]
    gnb["gNBs"][0]["servingCellConfigCommon"] = [cell]
    ue["uicc0"]["imsi"] = str(UE_IMSI_BASE)
    ue["rfsimulator"][0]["serveraddr"] = "192.168.71.140"
    channel = config["channel"]
    if channel["model"] == "awgn":
        # OAI's pinned RFsim channelmod is enabled by the rfsimulator option,
        # while its model parameters live in the channelmod config section.
        noise = channel["noise_power_db"]
        model = {"type": "AWGN", "ploss_dB": channel["path_loss_db"],
                 "noise_power_dB": noise, "forgetfact": channel["forget_factor"],
                 "offset": int(channel["offset"]), "ds_tdl": channel["delay_spread_ns"]}
        ue["channelmod"] = {"max_chan": 10, "modellist": "modellist_rfsimu_1",
                            "modellist_rfsimu_1": [
                                {"model_name": "rfsimu_channel_enB0", **model},
                                {"model_name": "rfsimu_channel_ue0", **model}]}
        # Apply the directional channel once at the UE RFsim endpoint.  With
        # this pinned build, enabling the same model at the gNB destabilizes
        # the uplink after initial attach.
    else:
        ue.pop("channelmod", None)
    gnb["log_config"]["mac_log_level"] = "info"
    if config["e2"]["enabled"]:
        gnb["e2_agent"] = {"near_ric_ip_addr": "192.168.71.160",
                            "sm_dir": "/usr/local/lib/flexric/"}
    ue_configs = {}
    for index in range(1, ue_count + 1):
        name = ue_service_name(index)
        instance = deepcopy(ue)
        instance["uicc0"]["imsi"] = str(UE_IMSI_BASE + index - 1)
        ue_configs[name] = instance
    for name, content in (("gnb.yaml", gnb),
                          *[("ue.yaml" if name == "oai-nr-ue" else f"ue-{name[9:]}.yaml", content)
                            for name, content in ue_configs.items()]):
        (directory / name).write_text(yaml.safe_dump(content, sort_keys=False))
    (directory / "radio-profile.yaml").write_text(yaml.safe_dump(profile, sort_keys=False))
    (directory / "channel.yaml").write_text(yaml.safe_dump({"model": channel["model"],
        "snr_db": channel["snr_db"], "seed": channel["seed"],
        "noise_power_db": channel["noise_power_db"],
        "controller": channel["controller"], "controller_image": channel["controller_image"],
        "noise_power_units": "dBFS",
        "rf_signal_reference_dbfs": -36.0,
        "snr_definition": "nominal RFsim received signal reference minus channel noise power"}, sort_keys=False))
    # This is the scheduler input to Ranlab's RFsim telnet controller, not an
    # OAI configuration file. Applied epochs are separately evidenced in
    # channel-events.jsonl after the controller acknowledges them.
    dump_json(directory / "channel-profile.json", {
        "schema_version": 1,
        "time_base": "phase_time_s",
        "application": channel["controller"],
        "epochs": channel["profile"],
    })
    upstream = yaml.safe_load((VENDOR / "upstream-compose.yaml").read_text())
    ue_names = ue_service_names(ue_count)
    ul_receivers = ul_receiver_service_names(ue_count)
    compose = {"services": {name: deepcopy(upstream["services"][name])
                             for name in (*CORE, "oai-gnb")},
               "networks": deepcopy(upstream["networks"])}
    if config["e2"]["enabled"]:
        compose["services"]["near-rt-ric"] = {
            "image": FLEXRIC_IMAGE, "platform": "linux/amd64",
            "command": ["stdbuf", "-o0", "nearRT-RIC"],
            "networks": {"public_net": {"ipv4_address": "192.168.71.160"}},
            "volumes": [f"{directory / 'flexric.conf'}:/usr/local/etc/flexric/flexric.conf:ro"],
            "healthcheck": {"test": ["CMD-SHELL", "pgrep -x nearRT-RIC >/dev/null"],
                            "interval": "5s", "timeout": "3s", "retries": 20,
                            "start_period": "5s"},
            "logging": {"driver": "json-file", "options": {"max-size": "50m", "max-file": "3"}},
        }
        compose["services"]["kpm-xapp"] = {
            "image": FLEXRIC_IMAGE, "platform": "linux/amd64",
            "command": (["bash", "/etc/ranlab/xapp-action-supervisor.sh"]
                        if (config["e2"]["control"]["action_chunk_size"] or
                            config["e2"]["control"]["separate_action_client"]) else
                        ["stdbuf", "-o0", "/usr/local/flexric/xApp/c/monitor/xapp_kpm_moni"]),
            "environment": {"XAPP_DURATION": "-1",
                             **({"RANLAB_ACTION_FILE": "/etc/ranlab/actions.csv"}
                                if config["e2"]["control"]["schedule"] else {}),
                             **({"RANLAB_ACTION_CHUNK_SIZE": str(config["e2"]["control"]["action_chunk_size"])}
                                if config["e2"]["control"]["action_chunk_size"] else {}),
                             **({"RANLAB_EXIT_AFTER_ACTION_SCHEDULE": "1"}
                                if config["e2"]["control"]["action_chunk_size"] else {}),
                             **({"RANLAB_ACTION_CHUNK_RESTART_DELAY_SECONDS": "30"}
                                if config["e2"]["control"]["action_chunk_size"] else {}),
                             **({"RANLAB_SEPARATE_ACTION_CLIENT": "1"}
                                if config["e2"]["control"]["separate_action_client"] else {}),
                             **({"RANLAB_NEURAL_HOST": "neural-sidecar",
                                 "RANLAB_NEURAL_PORT": str(config["e2"]["control"]["neural"]["port"]),
                                 "RANLAB_NEURAL_INTERVAL": str(config["e2"]["control"]["neural"]["inference_interval_seconds"]),
                                 "RANLAB_NEURAL_UE_COUNT": str(ue_count),
                                 "RANLAB_CHANNEL_SNR_DB": str(channel["snr_db"] if channel["snr_db"] is not None else 0),
                                 "RANLAB_CHANNEL_NOISE_DB": str(channel["noise_power_db"] if channel["noise_power_db"] is not None else 0),
                                 "RANLAB_CHANNEL_PATH_LOSS_DB": str(channel["path_loss_db"])}
                                if neural_mode else {}),
                             **({"RANLAB_NEURAL_HOST": "neural-sidecar",
                                 "RANLAB_NEURAL_PORT": str(config["e2"]["control"]["bridge"]["port"]),
                                 "RANLAB_NEURAL_INTERVAL": str(max(1, config["e2"]["control"]["bridge"]["report_period_ms"] // 1000)),
                                 "RANLAB_NEURAL_UE_COUNT": str(ue_count),
                                 "RANLAB_BRIDGE_MODE": "1",
                                 "RANLAB_CHANNEL_SNR_DB": str(channel["snr_db"] if channel["snr_db"] is not None else 0),
                                 "RANLAB_CHANNEL_NOISE_DB": str(channel["noise_power_db"] if channel["noise_power_db"] is not None else 0),
                                 "RANLAB_CHANNEL_PATH_LOSS_DB": str(channel["path_loss_db"])}
                                if bridge_mode else {})},
            "depends_on": {"near-rt-ric": {"condition": "service_healthy"},
                           "oai-gnb": {"condition": "service_started"},
                           **({"neural-sidecar": {"condition": "service_healthy"}}
                              if neural_mode or bridge_mode else {})},
            "networks": {"public_net": {}},
            "volumes": [f"{directory / 'flexric.conf'}:/usr/local/etc/flexric/flexric.conf:ro",
                        *([f"{directory / 'e2-actions.csv'}:/etc/ranlab/actions.csv:ro"]
                          if config["e2"]["control"]["schedule"] else []),
                        *([f"{directory / 'e2-xapp-action-supervisor.sh'}:/etc/ranlab/xapp-action-supervisor.sh:ro"]
                          if (config["e2"]["control"]["action_chunk_size"] or
                              config["e2"]["control"]["separate_action_client"]) else [])],
            # Scheduled-control errors must remain visible rather than
            # replaying the action schedule in an automatic restart loop.
            "restart": "no",
            "healthcheck": {"test": ["CMD-SHELL", "pgrep -x xapp_kpm_moni >/dev/null"],
                            "interval": "5s", "timeout": "3s", "retries": 20,
                            "start_period": "10s"},
            "logging": {"driver": "json-file", "options": {"max-size": "50m", "max-file": "3"}},
        }
        if neural_mode:
            model_path = Path(config["e2"]["control"]["neural"]["model_path"]).expanduser().resolve()
            if not model_path.is_file():
                raise ValueError(f"Neural controller checkpoint does not exist: {model_path}")
            compose["services"]["neural-sidecar"] = {
                "image": NEURAL_IMAGE, "platform": "linux/amd64",
                "command": ["python", "/app/sidecar.py", "--model", "/models/controller.pt",
                            "--port", str(config["e2"]["control"]["neural"]["port"])],
                "networks": {"public_net": {}},
                "volumes": [f"{ROOT / 'neural' / 'train_controller.py'}:/app/train_controller.py:ro",
                            f"{ROOT / 'neural' / 'sidecar.py'}:/app/sidecar.py:ro",
                            f"{model_path}:/models/controller.pt:ro"],
                "healthcheck": {"test": ["CMD", "python", "-c",
                    "import socket; s=socket.create_connection(('127.0.0.1', " +
                    str(config["e2"]["control"]["neural"]["port"]) + "), 2); s.close()"],
                    "interval": "5s", "timeout": "3s", "retries": 20,
                    "start_period": "20s"},
                "restart": "no",
                "logging": {"driver": "json-file", "options": {"max-size": "50m", "max-file": "3"}},
            }
        elif bridge_mode:
            bridge = config["e2"]["control"]["bridge"]
            port = bridge["port"]
            compose["services"]["neural-sidecar"] = {
                "image": NEURAL_IMAGE, "platform": "linux/amd64",
                "command": ["python", "/app/sidecar.py", "--bridge", "--trial-id", directory.name,
                            "--expected-ues", str(ue_count), "--port", str(port)],
                "ports": [f"127.0.0.1:{port}:{port}"],
                "networks": {"public_net": {}},
                "volumes": [f"{ROOT / 'neural' / 'sidecar.py'}:/app/sidecar.py:ro",
                            f"{ROOT / 'neural' / 'online_bridge.py'}:/app/online_bridge.py:ro",
                            f"{ROOT / 'ranlab' / 'identity.py'}:/app/identity.py:ro"],
                "healthcheck": {"test": ["CMD", "python", "-c",
                    "import socket; s=socket.create_connection(('127.0.0.1', " + str(port) + "), 2); s.close()"],
                    "interval": "5s", "timeout": "3s", "retries": 20,
                    "start_period": "10s"},
                "restart": "no",
                "logging": {"driver": "json-file", "options": {"max-size": "50m", "max-file": "3"}},
            }
        (directory / "flexric.conf").write_text(
            "[NEAR-RIC]\nNEAR_RIC_IP = 192.168.71.160\n\n[XAPP]\nDB_DIR = /tmp/\n")
        if config["e2"]["control"]["schedule"]:
            with (directory / "e2-actions.csv").open("w") as stream:
                for epoch in config["e2"]["control"]["schedule"]:
                    action = epoch["action"]
                    stream.write(",".join(str(value) for value in (
                        epoch["epoch_id"], action["dl_max_mcs"], action["ul_max_mcs"],
                        action["dl_harq_round_max"], action["ul_harq_round_max"],
                        action["min_grant_prb"], config["e2"]["control"]["settle_seconds"],
                        config["e2"]["control"]["measurement_seconds"])) + "\n")
        if (config["e2"]["control"]["action_chunk_size"] or
                config["e2"]["control"]["separate_action_client"]):
            (directory / "e2-xapp-action-supervisor.sh").write_text(
                (ROOT / "scripts" / "e2-xapp-action-supervisor.sh").read_text())
    for name in ue_names:
        compose["services"][name] = deepcopy(upstream["services"]["oai-nr-ue"])
    # The stock external-DN container can only reliably serve one iperf3
    # control session at a time.  Give every UE a separate receiver network
    # namespace and IP so the UL phase can be genuinely concurrent.
    for name in ul_receivers:
        compose["services"][name] = deepcopy(upstream["services"]["oai-ext-dn"])
    lock = image_lock()
    for name, service in compose["services"].items():
        service.pop("container_name", None)
        local_e2_service = config["e2"]["enabled"] and name in ("near-rt-ric", "kpm-xapp", "neural-sidecar")
        image_name = "oai-nr-ue" if name in ue_names else ("oai-ext-dn" if name in ul_receivers else name)
        if not local_e2_service:
            service["image"] = lock["images"][image_name]["reference"]
        if name in ue_names and channel["controller"] == "rfsim_telnet":
            # The custom image is deliberately local and versioned from the
            # same OAI revision as images.lock.json. It adds only RFsim's
            # queued setimpairment telnet command.
            service["image"] = channel["controller_image"] or RFSIM_CONTROLLER_IMAGE
        if name == "oai-gnb" and config["online_controller"]["enabled"]:
            service["image"] = config["online_controller"]["image"] or GNB_CONTROLLER_IMAGE
        if name == "oai-gnb" and config["e2"]["enabled"]:
            service["image"] = E2_GNB_IMAGE
        service["platform"] = "linux/amd64"
        if name == "oai-gnb" or name in ue_names:
            # RFsim has no hardware sample-clock deadline. Without SYS_NICE,
            # OAI's threadCreate deliberately uses normal-priority threads.
            # Normal-priority scheduling is sufficient for the software link.
            service["cap_add"] = [cap for cap in service.get("cap_add", []) if cap != "SYS_NICE"]
            # nr-softmodem calls mlockall(MCL_CURRENT|MCL_FUTURE). Docker's
            # finite default can lock the initial image but then reject new
            # thread stacks with EAGAIN. Give both modem processes room to grow.
            service["ulimits"] = {"memlock": {"soft": -1, "hard": -1}}
        service["logging"] = {"driver": "json-file", "options": {"max-size": "50m", "max-file": "3"}}
        volumes = []
        for volume in service.get("volumes", []):
            source, target = volume.split(":", 1)
            if target.endswith(":ro"):
                target = target[:-3]
            if name == "oai-gnb":
                source = directory / "gnb.yaml"
            elif name in ue_names:
                source = directory / ("ue.yaml" if name == "oai-nr-ue" else f"ue-{name[9:]}.yaml")
            elif name == "mysql" and Path(source).name == "oai_db.sql":
                source = directory / "oai_db.sql"
            elif local_e2_service and Path(source).name == "flexric.conf":
                source = directory / "flexric.conf"
            elif local_e2_service and Path(source).name == "e2-actions.csv":
                source = directory / "e2-actions.csv"
            elif local_e2_service and Path(source).name == "e2-xapp-action-supervisor.sh":
                source = directory / "e2-xapp-action-supervisor.sh"
            elif name == "neural-sidecar":
                source = Path(source)
            else:
                source = VENDOR / Path(source).name
            volumes.append(f"{source}:{target}:ro")
        service["volumes"] = volumes
    # Avoid relying on executable-bit preservation in downloaded reference files.
    compose["services"]["mysql"]["healthcheck"]["test"] = ["CMD", "bash", "/tmp/mysql-healthcheck.sh"]
    for network in compose["networks"].values():
        network.pop("name", None)
        network.pop("driver_opts", None)
    sample_opt = "" if channel["model"] == "awgn" else "-E "
    def options_for(imsi):
        return (f"{sample_opt}--rfsim -r {radio['bandwidth_rb']} --numerology {mu} "
                f"--uicc0.imsi {imsi} -C {profile['ue_center_frequency_hz']} "
                "--rfsimulator.[0].serveraddr 192.168.71.140 "
                + ("--rfsimulator.[0].options chanmod " if channel["model"] == "awgn" else "")
                + ("--telnetsrv --telnetsrv.listenaddr 127.0.0.1 --telnetsrv.listenport 9090 "
                   if channel["controller"] == "rfsim_telnet" else "")
                + "--log_config.global_log_options level,nocolor,time")
    ue_options = {name: options_for(instance["uicc0"]["imsi"])
                  for name, instance in ue_configs.items()}
    gnb_opts = "--rfsim --rfsimulator.[0].serveraddr server "
    if config["online_controller"]["enabled"]:
        gnb_opts += "--telnetsrv --telnetsrv.shrmod ranlab --telnetsrv.listenaddr 127.0.0.1 --telnetsrv.listenport 9091 "
    gnb_opts += "--log_config.global_log_options level,nocolor,time"
    compose["services"]["oai-gnb"]["environment"]["USE_ADDITIONAL_OPTIONS"] = gnb_opts
    for index, name in enumerate(ue_names, 1):
        service = compose["services"][name]
        service["environment"]["USE_ADDITIONAL_OPTIONS"] = ue_options[name]
        service["networks"]["public_net"]["ipv4_address"] = f"192.168.71.{149 + index}"
        traffic_name = traffic_service_name(index)
        compose["services"][traffic_name] = {
            "image": lock["images"]["oai-ext-dn"]["reference"], "platform": "linux/amd64",
            "network_mode": f"service:{name}", "depends_on": [name],
            "entrypoint": ["sleep", "infinity"], "cap_drop": ["ALL"], "cap_add": ["NET_RAW"]}
    for index, name in enumerate(ul_receivers, 1):
        compose["services"][name]["networks"]["traffic_net"]["ipv4_address"] = ul_receiver_address(index)
    # Keep the database input local so additional generated IMSIs can be added
    # without mutating the vendored source SQL.
    db = (VENDOR / "oai_db.sql").read_text()
    user_line = next(line for line in db.splitlines() if "208990100001100" in line and "INSERT INTO `users`" in line)
    additions = []
    for index in range(10, ue_count):
        additions.append(user_line.replace("208990100001100", str(UE_IMSI_BASE + index - 0)))
    (directory / "oai_db.sql").write_text(db + ("\n" + "\n".join(additions) if additions else ""))
    (directory / "compose.yaml").write_text(yaml.safe_dump(compose, sort_keys=False))
    dump_json(directory / "images.lock.json", lock)
    rendered_names = ["gnb.yaml", "ue.yaml", "compose.yaml", "radio-profile.yaml"]
    if config["e2"]["enabled"]:
        rendered_names.append("flexric.conf")
        if config["e2"]["control"]["schedule"]:
            rendered_names.append("e2-actions.csv")
        if (config["e2"]["control"]["action_chunk_size"] or
                config["e2"]["control"]["separate_action_client"]):
            rendered_names.append("e2-xapp-action-supervisor.sh")
    return {"rendered_hashes": {n: sha256(directory / n) for n in rendered_names},
            "channel_hash": sha256(directory / "channel.yaml"),
            "channel_profile_hash": sha256(directory / "channel-profile.json"),
            "channel_profile_runtime_status": "rfsim_telnet_scheduled" if channel["profile"] else "not_requested",
            "channel_controller_image": (channel["controller_image"] or RFSIM_CONTROLLER_IMAGE)
                                        if channel["controller"] == "rfsim_telnet" else None,
            "online_controller": config["online_controller"],
            "gnb_controller_image": (config["online_controller"]["image"] or GNB_CONTROLLER_IMAGE)
                                    if config["online_controller"]["enabled"] else None,
            "source_revision": REVISION, "image_lock": lock,
            "e2": ({"enabled": True, "oai_revision": E2_REVISION,
                    "flexric_revision": FLEXRIC_REVISION,
                    "control_extension_revision": E2_CONTROL_REVISION,
                    "neural_control": config["e2"]["control"]["mode"] == "neural",
                    "e2ap_version": "E2AP_V3",
                    "kpm_version": "KPM_V3_00", "gnb_image": E2_GNB_IMAGE,
                    "flexric_image": FLEXRIC_IMAGE,
                    "rc_control_action": "Ranlab Style 2 Action 65000" if config["e2"]["control"]["schedule"] else None,
                    "control_schedule": config["e2"]["control"]}
                   if config["e2"]["enabled"] else {"enabled": False}),
            "radio_validation": "experimental-unvalidated" if radio["experimental"] else "baseline-candidate",
            "ue_options": ue_options[ue_names[0]] if len(ue_names) == 1 else ue_options,
            "ue_services": ue_names,
            "ul_receivers": {name: ul_receiver_address(index) for index, name in enumerate(ul_receivers, 1)},
            "thread_scheduling": "normal-priority (SYS_NICE omitted for WSL RFsim)",
            "channel": channel, "channel_implementation": "OAI RFsim channelmod enabled for AWGN"}
