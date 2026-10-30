from copy import deepcopy
from pathlib import Path
import math
import re
import yaml

ROOT = Path(__file__).resolve().parent.parent
VENDOR = ROOT / "vendor/oai"
REVISION = "1c2f4d3c2e68181cdef9f426d161163147ad4b77"
E2_REVISION = "3ee895378d7d0f50120c6912d99ac0338d894161"
FLEXRIC_REVISION = "18c3325091ad6890a706ebb2bba38d3c0fb741e5"
E2_CONTROL_REVISION = "ranlab-rc-mac-neural-v1"
DEFAULTS = {
    "mcs": {"dl_min": 0, "dl_max": 28, "ul_min": 0, "ul_max": 28},
    "scheduler": {"policy": "pf", "min_grant_prb": 5, "ul_inactivity_frames": 10},
    "radio": {"scs_khz": 30, "bandwidth_rb": 106, "experimental": False,
              "profile_file": None,
              "tdd": {"period_ms": 5, "dl_slots": 7, "dl_symbols": 6,
                      "ul_slots": 2, "ul_symbols": 4}},
    "harq": {"dl_max_rounds": 4, "ul_max_rounds": 4,
             "dl_processes": 16, "ul_processes": 16},
    "traffic": {"rate_mbps": 5, "warmup_seconds": 5, "measurement_seconds": 30,
                "dl": {"enabled": True, "offered_rate_mbps": 5, "per_ue_offered_rate_mbps": None,
                       "packet_size_bytes": None},
                "ul": {"enabled": True, "offered_rate_mbps": 5, "per_ue_offered_rate_mbps": None,
                       "packet_size_bytes": None}},
    "link_adaptation": {"dl_mcs_min": 0, "dl_mcs_max": 28, "ul_mcs_min": 0, "ul_mcs_max": 28,
                         "dl_bler_target_lower": 0.08, "dl_bler_target_upper": 0.12,
                         "ul_bler_target_lower": 0.08, "ul_bler_target_upper": 0.12,
                         "dl_256qam_enabled": False, "ul_256qam_enabled": False},
    "channel": {"model": "ideal", "snr_db": None, "seed": None,
                "path_loss_db": 0.0, "noise_power_db": None, "prop_delay_ms": 0.0,
                "forget_factor": 0.0, "offset": 0, "delay_spread_ns": 0.0,
                "profile": [], "controller": "none", "controller_image": None},
    "scenario": {"ue_count": 1, "sequential_attach": False},
    "mimo": {"profile": "siso", "tx_ports": 1, "rx_ports": 1, "max_dl_layers": 1, "max_ul_layers": 1,
             "csirs_enabled": False, "srs_enabled": False},
    "power_control": {"pusch_target_snr_db": None, "pucch_target_snr_db": None, "use_delta_mcs": False},
    "timeouts": {"startup_seconds": 300, "command_seconds": 60, "pull_seconds": 1800,
                 "progress_seconds": 45},
    "online_controller": {"enabled": False, "backend": "gnb_telnet", "image": None,
                          "settle_seconds": 1, "warmup_seconds": 2, "measurement_seconds": 10,
                          "post_attach_action": None, "schedule": []},
    "e2": {"enabled": False, "control": {"mode": "schedule", "settle_seconds": 2,
          "measurement_seconds": 10, "action_chunk_size": 0,
          "separate_action_client": False, "schedule": [],
          "neural": {"model_path": None, "duration_seconds": 42,
                     "inference_interval_seconds": 14, "port": 8765},
          "bridge": {"duration_seconds": 84, "report_period_ms": 1000, "port": 8787}}},
}


class ConfigError(ValueError):
    pass


class UniqueLoader(yaml.SafeLoader):
    pass


def _mapping(loader, node, deep=False):
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if not isinstance(key, str):
            raise ConfigError("Configuration keys must be strings")
        if key in result:
            raise ConfigError(f"Duplicate key: {key}")
        result[key] = loader.construct_object(value_node, deep=deep)
    return result


UniqueLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def read_yaml(path):
    try:
        return yaml.load(Path(path).read_text(), Loader=UniqueLoader)
    except yaml.YAMLError as exc:
        raise ConfigError(str(exc)) from exc


def _merge(base, changes, prefix=""):
    if not isinstance(changes, dict):
        raise ConfigError(f"{prefix or 'config'} must be a mapping")
    for key, value in changes.items():
        if key not in base:
            raise ConfigError(f"Unknown setting: {prefix}{key}")
        if isinstance(base[key], dict):
            _merge(base[key], value, f"{prefix}{key}.")
        else:
            base[key] = value


def _integer(value, name, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ConfigError(f"{name} must be an integer in [{low}, {high}]")


def load_config(source):
    base_dir = Path.cwd()
    if isinstance(source, (str, Path)):
        source = Path(source).resolve()
        base_dir = source.parent
        source = read_yaml(source)
    config = deepcopy(DEFAULTS)
    _merge(config, source)
    e2 = config["e2"]
    if type(e2["enabled"]) is not bool:
        raise ConfigError("e2.enabled must be boolean")
    for key in ("settle_seconds", "measurement_seconds"):
        if type(e2["control"][key]) is not int or e2["control"][key] < 1:
            raise ConfigError(f"e2.control.{key} must be a positive integer")
    control = e2["control"]
    if control["mode"] not in ("schedule", "neural", "bridge"):
        raise ConfigError("e2.control.mode must be schedule, neural, or bridge")
    if type(control["separate_action_client"]) is not bool:
        raise ConfigError("e2.control.separate_action_client must be boolean")
    if (type(control["action_chunk_size"]) is not int or control["action_chunk_size"] < 0 or
            (control["action_chunk_size"] and control["mode"] != "schedule")):
        raise ConfigError("e2.control.action_chunk_size must be a non-negative integer and requires scheduled control")
    if control["separate_action_client"] and control["mode"] != "schedule":
        raise ConfigError("separate_action_client requires scheduled control")
    online = config["online_controller"]
    if type(online["enabled"]) is not bool:
        raise ConfigError("online_controller.enabled must be boolean")
    if online["backend"] != "gnb_telnet":
        raise ConfigError("online_controller.backend must be gnb_telnet")
    if config["e2"]["enabled"] and online["enabled"]:
        raise ConfigError("e2.enabled cannot be combined with online_controller; the E2 gNB build does not include the legacy telnet controller")
    if online["image"] is not None and not isinstance(online["image"], str):
        raise ConfigError("online_controller.image must be a string or null")
    for key in ("settle_seconds", "warmup_seconds", "measurement_seconds"):
        if type(online[key]) is not int or online[key] < 1:
            raise ConfigError(f"online_controller.{key} must be a positive integer")
    post_attach_action = online["post_attach_action"]
    def validate_action(action, name):
        action_keys = {"dl_max_mcs", "ul_max_mcs", "dl_harq_round_max",
                       "ul_harq_round_max", "min_grant_prb"}
        if not isinstance(action, dict) or set(action) != action_keys:
            raise ConfigError(f"{name} must contain the complete MAC action snapshot")
        for direction in ("dl", "ul"):
            _integer(action[f"{direction}_max_mcs"], f"{name}.{direction}_max_mcs", 0, 28)
            _integer(action[f"{direction}_harq_round_max"], f"{name}.{direction}_harq_round_max", 1, 4)
        grant = action["min_grant_prb"]
        _integer(grant, f"{name}.min_grant_prb", 1, 106)
        remaining = grant
        for factor in (2, 3, 5):
            while remaining % factor == 0:
                remaining //= factor
        if remaining != 1:
            raise ConfigError(f"{name}.min_grant_prb must factor into 2, 3, and 5 only")
    if post_attach_action is not None:
        validate_action(post_attach_action, "online_controller.post_attach_action")
    schedule = online["schedule"]
    if not isinstance(schedule, list):
        raise ConfigError("online_controller.schedule must be a list")
    ids = set()
    for index, epoch in enumerate(schedule):
        name = f"online_controller.schedule[{index}]"
        if not isinstance(epoch, dict) or set(epoch) != {"epoch_id", "action"}:
            raise ConfigError(f"{name} must contain epoch_id and action")
        if not isinstance(epoch["epoch_id"], str) or not re.fullmatch(r"[a-zA-Z0-9_.+-]+", epoch["epoch_id"]):
            raise ConfigError(f"{name}.epoch_id contains unsupported characters")
        if epoch["epoch_id"] in ids:
            raise ConfigError(f"{name}.epoch_id must be unique")
        ids.add(epoch["epoch_id"])
        validate_action(epoch["action"], f"{name}.action")
    e2_schedule = e2["control"]["schedule"]
    if not isinstance(e2_schedule, list):
        raise ConfigError("e2.control.schedule must be a list")
    e2_ids = set()
    for index, epoch in enumerate(e2_schedule):
        name = f"e2.control.schedule[{index}]"
        if not isinstance(epoch, dict) or set(epoch) != {"epoch_id", "action"}:
            raise ConfigError(f"{name} must contain epoch_id and action")
        if not isinstance(epoch["epoch_id"], str) or not re.fullmatch(r"[a-zA-Z0-9_.+-]+", epoch["epoch_id"]):
            raise ConfigError(f"{name}.epoch_id contains unsupported characters")
        if epoch["epoch_id"] in e2_ids:
            raise ConfigError(f"{name}.epoch_id must be unique")
        e2_ids.add(epoch["epoch_id"])
        validate_action(epoch["action"], f"{name}.action")
    if e2_schedule and not e2["enabled"]:
        raise ConfigError("e2.control.schedule requires e2.enabled")
    if control["action_chunk_size"] and control["action_chunk_size"] > len(e2_schedule):
        raise ConfigError("e2.control.action_chunk_size cannot exceed the scheduled action count")
    if control["separate_action_client"] and not e2_schedule:
        raise ConfigError("separate_action_client requires a nonempty scheduled action list")
    neural = control["neural"]
    if type(neural["duration_seconds"]) is not int or neural["duration_seconds"] < 14:
        raise ConfigError("e2.control.neural.duration_seconds must be an integer of at least 14")
    if type(neural["inference_interval_seconds"]) is not int or neural["inference_interval_seconds"] < 1:
        raise ConfigError("e2.control.neural.inference_interval_seconds must be a positive integer")
    if type(neural["port"]) is not int or not 1 <= neural["port"] <= 65535:
        raise ConfigError("e2.control.neural.port must be in [1, 65535]")
    if control["mode"] == "neural":
        if not e2["enabled"]:
            raise ConfigError("neural E2 control requires e2.enabled")
        if e2_schedule:
            raise ConfigError("neural E2 control cannot be combined with e2.control.schedule")
        if not isinstance(neural["model_path"], str) or not neural["model_path"].strip():
            raise ConfigError("e2.control.neural.model_path is required in neural mode")
        if (control["settle_seconds"] != 2 or control["measurement_seconds"] != 12
                or neural["inference_interval_seconds"] != 14):
            raise ConfigError("neural control uses the fixed 2s settle / 12s measurement / 14s apply interval")
    bridge = control["bridge"]
    for key, low, high in (("duration_seconds", 14, 3600),
                           ("report_period_ms", 1000, 1000), ("port", 1, 65535)):
        _integer(bridge[key], f"e2.control.bridge.{key}", low, high)
    if control["mode"] == "bridge":
        if not e2["enabled"]:
            raise ConfigError("online bridge mode requires e2.enabled")
        if e2_schedule:
            raise ConfigError("online bridge mode cannot be combined with a preloaded action schedule")
        if control["action_chunk_size"] or control["separate_action_client"]:
            raise ConfigError("online bridge mode manages its own E2 action requests")
    # Normalize the public taxonomy while retaining the legacy interface.
    if "link_adaptation" in source:
        la = config["link_adaptation"]
        for d in ("dl", "ul"):
            config["mcs"][f"{d}_min"] = la[f"{d}_mcs_min"]
            config["mcs"][f"{d}_max"] = la[f"{d}_mcs_max"]
    else:
        for d in ("dl", "ul"):
            config["link_adaptation"][f"{d}_mcs_min"] = config["mcs"][f"{d}_min"]
            config["link_adaptation"][f"{d}_mcs_max"] = config["mcs"][f"{d}_max"]
    if "traffic" in source:
        for d in ("dl", "ul"):
            config["traffic"].setdefault(d, {"enabled": True, "offered_rate_mbps": config["traffic"]["rate_mbps"]})
            config["traffic"][d].setdefault("enabled", True)
            config["traffic"][d].setdefault("offered_rate_mbps", config["traffic"]["rate_mbps"])
    if (e2_schedule or control["mode"] in ("neural", "bridge")) and (not config["traffic"]["dl"].get("enabled", True) or
                        not config["traffic"]["ul"].get("enabled", True)):
        raise ConfigError("E2 control requires simultaneous DL and UL traffic")
    for name, value in config["mcs"].items():
        _integer(value, f"mcs.{name}", 0, 28)
    for direction in ("dl", "ul"):
        if config["mcs"][f"{direction}_min"] > config["mcs"][f"{direction}_max"]:
            raise ConfigError(f"{direction} MCS minimum exceeds maximum")
    la = config["link_adaptation"]
    for d in ("dl", "ul"):
        lo, hi = la[f"{d}_bler_target_lower"], la[f"{d}_bler_target_upper"]
        if not all(isinstance(x, (int, float)) and math.isfinite(x) and 0 <= x <= 1 for x in (lo, hi)) or lo >= hi:
            raise ConfigError(f"link_adaptation.{d}_bler_target_lower/upper must satisfy 0 <= lower < upper <= 1")
    channel = config["channel"]
    if channel["model"] not in ("ideal", "awgn"):
        raise ConfigError(f"channel.model={channel['model']!r}; supported values are ideal, awgn")
    if channel["model"] == "awgn" and (not isinstance(channel["snr_db"], (int, float)) or not math.isfinite(channel["snr_db"])):
        raise ConfigError("channel.snr_db must be finite for AWGN")
    for key in ("path_loss_db", "prop_delay_ms", "forget_factor", "delay_spread_ns"):
        if not isinstance(channel[key], (int, float)) or not math.isfinite(channel[key]):
            raise ConfigError(f"channel.{key} must be finite")
    if type(channel["offset"]) is not int:
        raise ConfigError("channel.offset must be an integer number of samples")
    if channel["noise_power_db"] is not None and (not isinstance(channel["noise_power_db"], (int, float)) or not math.isfinite(channel["noise_power_db"])):
        raise ConfigError("channel.noise_power_db must be finite")
    if channel["model"] == "awgn" and channel["noise_power_db"] is None:
        # OAI interprets noise_power_dB as dBFS. In this pinned RFsim
        # deployment the modem TX reference is -36 dBFS, so this produces a
        # nominal signal-to-noise ratio at the RFsim impairment boundary.
        channel["noise_power_db"] = -36.0 - float(channel["snr_db"])
    if channel["seed"] is not None and (type(channel["seed"]) is not int or channel["seed"] < 0):
        raise ConfigError("channel.seed must be a non-negative integer")
    _normalize_channel_profile(channel)
    if channel["controller"] not in ("none", "rfsim_telnet"):
        raise ConfigError("channel.controller must be none or rfsim_telnet")
    if channel["controller_image"] is not None:
        if not isinstance(channel["controller_image"], str) or not channel["controller_image"].strip():
            raise ConfigError("channel.controller_image must be a nonempty local image reference")
        channel["controller_image"] = channel["controller_image"].strip()
    if channel["profile"] and channel["controller"] != "rfsim_telnet":
        raise ConfigError("channel.profile requires channel.controller: rfsim_telnet")
    if channel["controller"] == "rfsim_telnet" and not channel["profile"]:
        raise ConfigError("channel.controller: rfsim_telnet requires a nonempty channel.profile")
    if type(config["scenario"]["ue_count"]) is not int or not 1 <= config["scenario"]["ue_count"] <= 100:
        raise ConfigError("scenario.ue_count must be an integer in [1, 100]")
    if type(config["scenario"]["sequential_attach"]) is not bool:
        raise ConfigError("scenario.sequential_attach must be a boolean")
    if config["mimo"]["profile"] not in ("siso", "2x2"):
        raise ConfigError("mimo.profile must be siso or 2x2")
    s = config["scheduler"]
    if s["policy"] != "pf":
        raise ConfigError("Only the upstream PF scheduler is supported")
    _integer(s["min_grant_prb"], "scheduler.min_grant_prb", 1, 106)
    remaining = s["min_grant_prb"]
    for factor in (2, 3, 5):
        while remaining % factor == 0:
            remaining //= factor
    if remaining != 1:
        raise ConfigError("scheduler.min_grant_prb must factor into 2, 3, and 5 only; OAI otherwise silently lowers it for SC-FDMA")
    _integer(s["ul_inactivity_frames"], "scheduler.ul_inactivity_frames", 1, 1023)
    h = config["harq"]
    for direction in ("dl", "ul"):
        _integer(h[f"{direction}_max_rounds"], f"harq.{direction}_max_rounds", 1, 4)
        allowed = (2, 4, 6, 8, 10, 12, 16) if direction == "dl" else (16,)
        value = h[f"{direction}_processes"]
        if type(value) is not int or value not in allowed:
            raise ConfigError(f"harq.{direction}_processes must be one of {allowed}")
    r = config["radio"]
    if type(r["scs_khz"]) is not int or r["scs_khz"] not in (15, 30):
        raise ConfigError("radio.scs_khz must be 15 or 30 (15 requires an experimental profile)")
    _integer(r["bandwidth_rb"], "radio.bandwidth_rb", 25, 106)
    if s["min_grant_prb"] > r["bandwidth_rb"]:
        raise ConfigError("Minimum grant exceeds carrier bandwidth")
    if type(r["experimental"]) is not bool:
        raise ConfigError("radio.experimental must be boolean")
    t = r["tdd"]
    if type(t["period_ms"]) not in (int, float) or t["period_ms"] not in (0.5, 0.625, 1, 1.25, 2, 2.5, 5, 10):
        raise ConfigError("Unsupported TDD period")
    slots = t["period_ms"] * r["scs_khz"] / 15
    if slots != int(slots):
        raise ConfigError("TDD period must contain an integral number of slots")
    for key in ("dl_slots", "ul_slots"):
        _integer(t[key], f"radio.tdd.{key}", 0, int(slots))
    for key in ("dl_symbols", "ul_symbols"):
        _integer(t[key], f"radio.tdd.{key}", 0, 13)
    if t["dl_symbols"] + t["ul_symbols"] > 13:
        raise ConfigError("Reserve at least one guard symbol in the special slot")
    used = t["dl_slots"] + t["ul_slots"] + bool(t["dl_symbols"] or t["ul_symbols"])
    if used > slots or not t["dl_slots"] or not t["ul_slots"]:
        raise ConfigError("TDD allocation must fit the period and include DL and UL slots")
    changed = any(r[k] != DEFAULTS["radio"][k] for k in ("scs_khz", "bandwidth_rb", "tdd")) or r["profile_file"] is not None
    if changed and not r["experimental"]:
        raise ConfigError("Nonbaseline radio settings require radio.experimental: true")
    if (r["scs_khz"] != 30 or r["bandwidth_rb"] != 106) and not r["profile_file"]:
        raise ConfigError("Numerology/bandwidth changes require a complete coordinated radio.profile_file")
    if r["profile_file"] is not None:
        if not isinstance(r["profile_file"], str):
            raise ConfigError("radio.profile_file must be a path")
        r["profile_file"] = str((base_dir / r["profile_file"]).resolve())
        load_profile(config)
    for key, value in config["traffic"].items():
        if isinstance(value, dict):
            rate = value.get("offered_rate_mbps")
            if rate is not None and (not isinstance(rate, (int, float)) or not math.isfinite(rate) or rate < 0):
                raise ConfigError(f"traffic.{key}.offered_rate_mbps must be non-negative")
            per_ue = value.get("per_ue_offered_rate_mbps")
            if per_ue is not None:
                if not isinstance(per_ue, list) or len(per_ue) != config["scenario"]["ue_count"]:
                    raise ConfigError(f"traffic.{key}.per_ue_offered_rate_mbps must contain one rate per UE")
                if any(not isinstance(item, (int, float)) or isinstance(item, bool)
                       or not math.isfinite(item) or item < 0 for item in per_ue):
                    raise ConfigError(f"traffic.{key}.per_ue_offered_rate_mbps values must be non-negative finite numbers")
            continue
        if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value <= 3600:
            raise ConfigError(f"traffic.{key} must be positive and at most 3600")
        if key != "rate_mbps":
            _integer(value, f"traffic.{key}", 1, 3600)
    for point in channel["profile"]:
        direction, phase = point["phase"].split("_", 1)
        control = config["traffic"][direction]
        if not control.get("enabled", True):
            raise ConfigError(f"channel.profile phase {point['phase']} requires enabled {direction} traffic")
        if point["phase"] == "dl_measurement" and config["e2"]["control"]["schedule"]:
            e2_control = config["e2"]["control"]
            duration = len(e2_control["schedule"]) * (e2_control["settle_seconds"] +
                                                        e2_control["measurement_seconds"]) + 10
        else:
            duration = config["traffic"][f"{phase}_seconds"]
        if point["at_seconds"] >= duration:
            raise ConfigError(f"channel.profile epoch must fall within {point['phase']} duration ({duration}s)")
    for key, value in config["timeouts"].items():
        _integer(value, f"timeouts.{key}", 1, 7200)
    return config


CHANNEL_PROFILE_PHASES = ("dl_warmup", "dl_measurement", "ul_warmup", "ul_measurement")


def _finite_number(value, name):
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        raise ConfigError(f"{name} must be finite")


def _normalize_channel_profile(channel):
    """Validate phase-relative RFsim impairment epochs.

    A profile point overrides the static AWGN baseline from its ``at_seconds``
    offset until the next point in that phase. The selected runtime controller
    applies these epochs after UE attach, never before it.
    """
    profile = channel["profile"]
    if not isinstance(profile, list):
        raise ConfigError("channel.profile must be a list")
    if profile and channel["model"] != "awgn":
        raise ConfigError("channel.profile requires channel.model: awgn")
    normalized, previous = [], {}
    allowed = {"phase", "at_seconds", "snr_db", "path_loss_db"}
    for index, point in enumerate(profile):
        name = f"channel.profile[{index}]"
        if not isinstance(point, dict) or set(point) - allowed:
            raise ConfigError(f"{name} may contain only phase, at_seconds, snr_db, path_loss_db")
        if set(point) < {"phase", "at_seconds"}:
            raise ConfigError(f"{name} requires phase and at_seconds")
        if not any(key in point for key in ("snr_db", "path_loss_db")):
            raise ConfigError(f"{name} requires snr_db and/or path_loss_db")
        phase = point["phase"]
        if phase not in CHANNEL_PROFILE_PHASES:
            raise ConfigError(f"{name}.phase must be one of {CHANNEL_PROFILE_PHASES}")
        _finite_number(point["at_seconds"], f"{name}.at_seconds")
        if point["at_seconds"] < 0:
            raise ConfigError(f"{name}.at_seconds must be non-negative")
        for key in ("snr_db", "path_loss_db"):
            if key in point:
                _finite_number(point[key], f"{name}.{key}")
        if point["at_seconds"] <= previous.get(phase, -1):
            raise ConfigError(f"{name}.at_seconds must increase within {phase}")
        previous[phase] = point["at_seconds"]
        effective = {"snr_db": channel["snr_db"], "noise_power_db": channel["noise_power_db"],
                     "path_loss_db": channel["path_loss_db"]}
        effective.update({key: point[key] for key in ("snr_db", "path_loss_db") if key in point})
        if "snr_db" in point:
            effective["noise_power_db"] = -36.0 - float(point["snr_db"])
        normalized.append({"phase": phase, "at_seconds": float(point["at_seconds"]),
                           "effective_channel": effective})
    channel["profile"] = normalized


def load_profile(config):
    r = config["radio"]
    baseline = yaml.safe_load((VENDOR / "gnb.yaml").read_text())["gNBs"][0]["servingCellConfigCommon"][0]
    if not r["profile_file"]:
        return {"serving_cell": baseline, "ue_center_frequency_hz": 3319680000}
    profile = read_yaml(r["profile_file"])
    if not isinstance(profile, dict) or set(profile) != {"serving_cell", "ue_center_frequency_hz"}:
        raise ConfigError("Profile requires exactly serving_cell and ue_center_frequency_hz")
    cell = profile["serving_cell"]
    if not isinstance(cell, dict) or set(cell) != set(baseline):
        raise ConfigError("Experimental serving_cell must contain exactly the baseline field set")
    for key, value in cell.items():
        if type(value) is not int:
            raise ConfigError(f"Profile serving_cell.{key} must be an integer")
    _integer(profile["ue_center_frequency_hz"], "ue_center_frequency_hz", 3300000000, 3800000000)
    expected_hz = 3000000000 + (cell["absoluteFrequencySSB"] - 600000) * 15000
    if expected_hz != profile["ue_center_frequency_hz"] or cell["ul_frequencyBand"] != 78:
        raise ConfigError("Profile UE frequency must match the band-n78 SSB ARFCN")
    return profile
