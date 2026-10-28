"""Continuous six-UE online-control campaign materialization.

This module deliberately contains no Docker calls.  It makes the exact epoch
order auditable before a long RFsim run starts and supplies the local-stencil
bookkeeping consumed by the analysis script.
"""
from __future__ import annotations

from copy import deepcopy

from .campaign import PRB_GRANTS, _project, latin_hypercube, perturb
import random

REDUCED_DIMENSIONS = ("mcs_cap", "harq_rounds", "min_grant_prb")


def reduced_centers(count: int = 8, seed: int = 20260927) -> list[dict]:
    """Deterministic LHS centers projected into the three live MAC controls."""
    return [{name: point[name] for name in REDUCED_DIMENSIONS}
            for point in latin_hypercube(count, seed)]


def action(point: dict) -> dict:
    return {"dl_max_mcs": point["mcs_cap"], "ul_max_mcs": point["mcs_cap"],
            "dl_harq_round_max": point["harq_rounds"], "ul_harq_round_max": point["harq_rounds"],
            "min_grant_prb": point["min_grant_prb"]}


def epoch_schedule(count: int = 8, seed: int = 20260927) -> list[dict]:
    """Eight centers followed by their ordered +/- finite-difference points.

    A center plus six neighbours is retained even if its action happens to
    match an earlier epoch: its center/dimension/sign provenance is needed to
    reproduce a local Jacobian.
    """
    entries = []
    for center_id, center in enumerate(reduced_centers(count, seed)):
        entries.append({"epoch_id": f"c{center_id}", "center_id": center_id,
                        "role": "center", "point": center, "action": action(center)})
        for dimension in REDUCED_DIMENSIONS:
            for sign, suffix in ((-1, "-"), (1, "+")):
                point = perturb(center, dimension, sign)
                if point is None:
                    raise ValueError(f"center {center_id} lacks a {dimension} {suffix} stencil")
                point = {name: point[name] for name in REDUCED_DIMENSIONS}
                entries.append({"epoch_id": f"c{center_id}-{dimension}{suffix}",
                                "center_id": center_id, "role": "perturbation",
                                "dimension": dimension, "sign": sign,
                                "point": point, "action": action(point)})
    return entries


def trajectory_config(base: dict, *, count: int = 8, seed: int = 20260927) -> dict:
    """Build the fixed-state, DL-only continuous trajectory configuration."""
    config = deepcopy(base)
    # ``campaign.default_config`` is intentionally a compact overlay rather
    # than a fully normalized runner config.
    config.setdefault("online_controller", {})
    config["scenario"]["ue_count"] = 6
    config["traffic"]["dl"]["enabled"] = True
    config["traffic"]["ul"]["enabled"] = False
    config["channel"].update({"model": "awgn", "snr_db": 64.0, "noise_power_db": -100.0,
                              "path_loss_db": 20.0, "controller": "rfsim_telnet",
                              "profile": [{"phase": "dl_measurement", "at_seconds": 0,
                                           "snr_db": -38.0}]})
    config["online_controller"].update({"enabled": True, "settle_seconds": 2,
                                         "measurement_seconds": 10,
                                         "post_attach_action": None,
                                         "schedule": [{"epoch_id": item["epoch_id"], "action": item["action"]}
                                                      for item in epoch_schedule(count, seed)]})
    return config


E2_CONTROL_AXES = ("dl_max_mcs", "ul_max_mcs", "dl_harq_round_max",
                   "ul_harq_round_max", "min_grant_prb")
# -38 dB caused repeated RRC re-establishment and partial UE reports in the
# six-UE continuous run. Keep a visibly impaired three-point range while
# staying within the empirically stable -35..-37 dB envelope.
E2_SNR_LEVELS = (-35.0, -36.0, -37.0)


def _five_axis_centers(count: int, seed: int) -> list[dict]:
    """Deterministic LHS centers whose +/- one-step neighbors are valid."""
    rng = random.Random(seed)
    dims = {
        "dl_max_mcs": (9, 27), "ul_max_mcs": (9, 27),
        "dl_harq_round_max": (2, 3), "ul_harq_round_max": (2, 3),
    }
    centers = [dict() for _ in range(count)]
    for key, (low, high) in dims.items():
        strata = list(range(count))
        rng.shuffle(strata)
        for i, stratum in enumerate(strata):
            centers[i][key] = min(high, low + int((stratum + rng.random()) * (high-low+1) / count))
    lattice = PRB_GRANTS[1:-1]
    strata = list(range(count))
    rng.shuffle(strata)
    for i, stratum in enumerate(strata):
        centers[i]["min_grant_prb"] = lattice[min(len(lattice)-1, int((stratum+rng.random())*len(lattice)/count))]
    return centers


def five_axis_e2_schedule(count: int = 8, seed: int = 20261019) -> list[dict]:
    """Return eight centers and their ten complete one-step neighbors (88 total)."""
    schedule = []
    for center_id, center in enumerate(_five_axis_centers(count, seed)):
        schedule.append({"epoch_id": f"c{center_id}", "center_id": center_id,
                         "role": "center", "action": dict(center)})
        for axis in E2_CONTROL_AXES:
            for sign, suffix in ((-1, "m"), (1, "p")):
                neighbor = dict(center)
                if axis == "min_grant_prb":
                    index = PRB_GRANTS.index(center[axis]) + sign
                    if not 0 <= index < len(PRB_GRANTS):
                        raise ValueError(f"center {center_id} lacks a {axis} stencil")
                    neighbor[axis] = PRB_GRANTS[index]
                else:
                    neighbor[axis] += sign
                schedule.append({"epoch_id": f"c{center_id}-{axis}-{suffix}",
                                 "center_id": center_id, "role": "perturbation",
                                 "dimension": axis, "sign": sign, "action": neighbor})
    return schedule


def variable_snr_e2_schedule(count: int = 8, seed: int = 20261019,
                              snr_levels: tuple[float, ...] = E2_SNR_LEVELS) -> tuple[list[dict], list[dict]]:
    """Cross the complete action stencil with each SNR in stable SNR blocks."""
    actions = five_axis_e2_schedule(count, seed)
    schedule, profile = [], []
    epoch_seconds = 14
    for snr_index, snr in enumerate(snr_levels):
        profile.append({"phase": "dl_measurement", "at_seconds": snr_index*len(actions)*epoch_seconds,
                        "snr_db": snr})
        tag = f"s{abs(int(snr))}"
        for action_epoch in actions:
            schedule.append({"epoch_id": f"{tag}-{action_epoch['epoch_id']}",
                             "action": action_epoch["action"], "snr_db": snr,
                             "center_id": action_epoch["center_id"],
                             "role": action_epoch["role"],
                             **({"dimension": action_epoch["dimension"],
                                "sign": action_epoch["sign"]}
                               if "dimension" in action_epoch else {})})
    return schedule, profile
