"""Reproducible Latin-hypercube sensitivity campaigns for ranlab trials.

The module intentionally has no Docker knowledge.  It delegates each trial to
``run_trial`` and indexes the normal trial artifacts that function produces.
That makes a campaign safe to stop and inspect without a second artifact
format for raw radio evidence.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import random
from statistics import median
from typing import Callable

from .config import ROOT, load_config
from .runner import run_trial

SEED = 20260927
CENTER_COUNT = 8
ROI_MULTIPLIER = 2.0

# All values are accepted by config.py and avoid scheduler grant values that
# OAI silently reduces for SC-FDMA.
PRB_GRANTS = (1, 2, 3, 4, 5, 6, 8, 9, 10, 12, 15, 16, 18, 20)

SPACE = {
    "mcs_cap": {"kind": "integer", "low": 8, "high": 18, "step": 1,
                "paths": ("mcs.dl_max", "mcs.ul_max")},
    "min_grant_prb": {"kind": "lattice", "values": PRB_GRANTS,
                      "paths": ("scheduler.min_grant_prb",)},
    "harq_rounds": {"kind": "integer", "low": 1, "high": 4, "step": 1,
                    "paths": ("harq.dl_max_rounds", "harq.ul_max_rounds")},
    "offered_rate_mbps": {"kind": "float", "low": 1.0, "high": 4.0, "step": 0.5,
                           "paths": ("traffic.dl.offered_rate_mbps", "traffic.ul.offered_rate_mbps")},
    "packet_size_bytes": {"kind": "lattice", "values": (512, 800, 1000, 1200),
                          "paths": ("traffic.dl.packet_size_bytes", "traffic.ul.packet_size_bytes")},
    # The six-UE attachment smoke passed at the 64 dB centre point with
    # RFsim channelmod enabled.  Keep the channel sweep narrow around it;
    # this campaign must not treat an acquisition-failing setting as a KPI.
    "snr_db": {"kind": "float", "low": 63.0, "high": 65.0, "step": 0.25,
               "paths": ("channel.snr_db",)},
}

# Floors prevent a zero baseline loss/jitter/BLER from making relative
# sensitivities infinite.  Units match the corresponding extracted response.
RESPONSE_FLOORS = {
    "dl_delivery_ratio": 0.01, "ul_delivery_ratio": 0.01,
    "dl_jain_fairness": 0.01, "ul_jain_fairness": 0.01,
    "dl_minimum_delivery_ratio": 0.01, "ul_minimum_delivery_ratio": 0.01,
    "dl_mean_lost_percent": 0.01, "ul_mean_lost_percent": 0.01,
    "dl_p95_jitter_ms": 0.01, "ul_p95_jitter_ms": 0.01,
    "dl_median_bler": 0.001, "ul_median_bler": 0.001,
    "dl_harq_retransmission_ratio": 0.001, "ul_harq_retransmission_ratio": 0.001,
    "dl_median_prb_utilization": 0.001, "ul_median_prb_utilization": 0.001,
}

# Fixed coordinates for SVD. They deliberately do not depend on a centre's
# baseline response, unlike the legacy relative sensitivity score above.
KPI_SCALES = {
    "dl_delivery_ratio": 1.0, "ul_delivery_ratio": 1.0,
    "dl_jain_fairness": 1.0, "ul_jain_fairness": 1.0,
    "dl_minimum_delivery_ratio": 1.0, "ul_minimum_delivery_ratio": 1.0,
    "dl_mean_lost_percent": 100.0, "ul_mean_lost_percent": 100.0,
    "dl_p95_jitter_ms": 20.0, "ul_p95_jitter_ms": 20.0,
    "dl_median_bler": 0.10, "ul_median_bler": 0.10,
    "dl_harq_retransmission_ratio": 0.10, "ul_harq_retransmission_ratio": 0.10,
    "dl_median_prb_utilization": 1.0, "ul_median_prb_utilization": 1.0,
}


def _set_path(item: dict, path: str, value):
    node = item
    bits = path.split(".")
    for bit in bits[:-1]:
        node = node.setdefault(bit, {})
    node[bits[-1]] = value


def _get_path(item: dict, path: str):
    for bit in path.split("."):
        if not isinstance(item, dict):
            return None
        item = item.get(bit)
    return item


def default_config() -> dict:
    """Campaign baseline, deliberately limited to the validated topology."""
    return {
        "mcs": {"dl_min": 0, "dl_max": 16, "ul_min": 0, "ul_max": 16},
        "scheduler": {"policy": "pf", "min_grant_prb": 5, "ul_inactivity_frames": 10},
        "harq": {"dl_max_rounds": 2, "ul_max_rounds": 2, "dl_processes": 16, "ul_processes": 16},
        "radio": {"scs_khz": 30, "bandwidth_rb": 106, "experimental": False,
                  "tdd": {"period_ms": 5, "dl_slots": 7, "dl_symbols": 6,
                          "ul_slots": 2, "ul_symbols": 4}},
        "scenario": {"ue_count": 6},
        "channel": {"model": "awgn", "snr_db": 64.0, "noise_power_db": None,
                    "path_loss_db": 20.0, "forget_factor": 0.0, "offset": 0,
                    "prop_delay_ms": 0.0, "delay_spread_ns": 0.0, "seed": 1001},
        "traffic": {"warmup_seconds": 5, "measurement_seconds": 30,
                    "dl": {"enabled": True, "offered_rate_mbps": 2.0, "packet_size_bytes": 512},
                    "ul": {"enabled": True, "offered_rate_mbps": 2.0, "packet_size_bytes": 512}},
    }


def _project(name: str, unit: float):
    spec = SPACE[name]
    unit = min(max(float(unit), 0.0), math.nextafter(1.0, 0.0))
    if spec["kind"] == "lattice":
        values = spec["values"]
        # Centers must have a valid neighbor on each side for central
        # differences.  The perturbations themselves still reach the global
        # boundary values.
        return values[1 + min(len(values) - 3, int(unit * (len(values) - 2)))]
    low, high = spec["low"] + spec["step"], spec["high"] - spec["step"]
    raw = low + unit * (high - low)
    if spec["kind"] == "integer":
        return min(high, max(low, int(round(raw))))
    return round(raw, 6)


def latin_hypercube(count: int = CENTER_COUNT, seed: int = SEED) -> list[dict]:
    """Return deterministic stratified points, projected into valid controls."""
    rng = random.Random(seed)
    points = [dict() for _ in range(count)]
    for name in SPACE:
        strata = list(range(count))
        rng.shuffle(strata)
        for index, stratum in enumerate(strata):
            points[index][name] = _project(name, (stratum + rng.random()) / count)
    return points


def apply_point(base: dict, point: dict) -> dict:
    config = deepcopy(base)
    for name, value in point.items():
        for path in SPACE[name]["paths"]:
            _set_path(config, path, value)
    # Force config normalization now, so invalid campaign code cannot dispatch
    # a trial.  Return the canonical nested config as artifact evidence.
    return load_config(config)


def perturb(point: dict, dimension: str, sign: int) -> dict | None:
    """Return a bounded valid central-difference neighbor, or None at an edge."""
    spec, value = SPACE[dimension], point[dimension]
    result = dict(point)
    if spec["kind"] == "lattice":
        index = spec["values"].index(value) + sign
        if not 0 <= index < len(spec["values"]):
            return None
        result[dimension] = spec["values"][index]
    else:
        candidate = value + sign * spec["step"]
        if candidate < spec["low"] or candidate > spec["high"]:
            return None
        result[dimension] = int(candidate) if spec["kind"] == "integer" else round(candidate, 6)
    return result


def stencil(point: dict, dimension: str) -> tuple[dict, dict] | None:
    lower, upper = perturb(point, dimension, -1), perturb(point, dimension, 1)
    return (lower, upper) if lower is not None and upper is not None else None


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return default


def _records(path: Path, phase: str) -> list[dict]:
    if not path.exists():
        return []
    values = []
    for line in path.read_text().splitlines():
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if value.get("phase") == phase:
            values.append(value)
    return values


def _numeric(records: list[dict], path: str) -> list[float]:
    values = []
    for record in records:
        value = _get_path(record, path)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
            values.append(float(value))
    return values


def extract_response(result: dict) -> dict:
    """Extract measurement KPIs; unavailable fields remain null with reasons."""
    unavailable = []
    if result.get("status") != "passed":
        return {"status": "unavailable", "values": {}, "raw_values": {}, "unavailable": ["trial_not_passed"]}
    directory = Path(result.get("artifacts", ""))
    traffic = _read_json(directory / "traffic-summary.json", {})
    raw_values = {}
    for direction in ("dl", "ul"):
        # Single-UE artifacts retain their historical keys. Multi-UE artifacts
        # store one raw summary per flow, so aggregate only for compatibility.
        summaries = [value for key, value in traffic.items()
                     if key == f"{direction}_measurement" or key.endswith(f"_{direction}_measurement")]
        for source, output in (("receiver_bps", f"{direction}_receiver_bps"),
                               ("lost_percent", f"{direction}_lost_percent"),
                               ("jitter_ms", f"{direction}_jitter_ms")):
            numbers = [float(summary[source]) for summary in summaries if isinstance(summary, dict)
                       and isinstance(summary.get(source), (int, float)) and not isinstance(summary.get(source), bool)
                       and math.isfinite(summary[source])]
            value = sum(numbers) if source == "receiver_bps" and numbers else (sum(numbers) / len(numbers) if numbers else None)
            if value is not None:
                raw_values[output] = value
            else:
                unavailable.append(output)
    ue_by_direction = {direction: _records(directory / "ue-kpis.jsonl", f"{direction}_measurement")
                       for direction in ("dl", "ul")}
    for direction in ("dl", "ul"):
        for source, output in ((f"{direction}.bler", f"{direction}_bler"),
                               (f"mac_goodput_mbps.{direction}", f"{direction}_mac_goodput_mbps")):
            numbers = _numeric(ue_by_direction[direction], source)
            if numbers:
                raw_values[output] = median(numbers)
            else:
                unavailable.append(output)
    for direction in ("dl", "ul"):
        cell = _records(directory / "cell-kpis.jsonl", f"{direction}_measurement")
        numbers = _numeric(cell, f"scheduler.{direction}_prb_utilization")
        if numbers:
            raw_values[f"{direction}_prb_utilization"] = median(numbers)
        else:
            unavailable.append(f"{direction}_prb_utilization")
    derived = _read_json(directory / "derived-kpis.json", {})
    values = {}
    for direction in ("dl", "ul"):
        metrics = derived.get("directions", {}).get(direction, {}).get("metrics", {})
        for source, output in (("delivery_ratio", f"{direction}_delivery_ratio"),
                               ("jain_fairness", f"{direction}_jain_fairness"),
                               ("minimum_delivery_ratio", f"{direction}_minimum_delivery_ratio"),
                               ("mean_lost_percent", f"{direction}_mean_lost_percent"),
                               ("p95_jitter_ms", f"{direction}_p95_jitter_ms"),
                               ("median_bler", f"{direction}_median_bler"),
                               ("harq_retransmission_ratio", f"{direction}_harq_retransmission_ratio"),
                               ("median_prb_utilization", f"{direction}_median_prb_utilization")):
            value = metrics.get(source, {}).get("value") if isinstance(metrics.get(source), dict) else None
            if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
                values[output] = float(value)
            else:
                unavailable.append(output)
    return {"status": "available" if values else "unavailable", "values": values,
            "raw_values": raw_values, "unavailable": sorted(set(unavailable))}


def _range(dimension: str) -> float:
    spec = SPACE[dimension]
    return float(spec["values"][-1] - spec["values"][0]) if spec["kind"] == "lattice" else float(spec["high"] - spec["low"])


def jacobian(center_id: int, dimension: str, lower: dict, upper: dict, baseline: dict) -> list[dict]:
    """Build one record per response metric, including exclusion evidence."""
    x0, x1 = lower["point"][dimension], upper["point"][dimension]
    denominator = float(x1 - x0)
    names = sorted(RESPONSE_FLOORS)
    records = []
    for name in names:
        lo, hi = lower["response"]["values"].get(name), upper["response"]["values"].get(name)
        record = {"center_id": center_id, "dimension": dimension, "metric": name,
                  "lower_sample": lower["sample_id"], "upper_sample": upper["sample_id"],
                  "x_lower": x0, "x_upper": x1, "derivative": None,
                  "y_lower": lo, "y_upper": hi, "input_range": _range(dimension),
                  "baseline_value": baseline.get("values", {}).get(name),
                  "kpi_scale": KPI_SCALES[name], "normalized_derivative": None,
                  "normalized_sensitivity": None, "excluded_reason": None}
        if lower["response"]["status"] != "available" or upper["response"]["status"] != "available":
            record["excluded_reason"] = "perturbation_trial_unavailable"
        elif lo is None or hi is None:
            record["excluded_reason"] = "metric_unavailable"
        elif not denominator:
            record["excluded_reason"] = "zero_parameter_difference"
        else:
            derivative = (hi - lo) / denominator
            base = baseline.get("values", {}).get(name)
            scale = max(abs(base) if base is not None else 0.0, RESPONSE_FLOORS[name])
            record["derivative"] = derivative
            record["normalized_derivative"] = derivative * _range(dimension) / KPI_SCALES[name]
            record["normalized_sensitivity"] = abs(derivative) * _range(dimension) / scale
        records.append(record)
    return records


def roi_candidates(points: list[dict], records: list[dict], multiplier: float = ROI_MULTIPLIER,
                   count: int = CENTER_COUNT) -> tuple[list[dict], float | None]:
    scores = {}
    for record in records:
        value = record.get("normalized_sensitivity")
        if isinstance(value, (int, float)) and math.isfinite(value):
            scores.setdefault(record["center_id"], []).append(abs(value))
    center_scores = {center: sum(values) / len(values) for center, values in scores.items() if values}
    threshold = median(center_scores.values()) * multiplier if center_scores else None
    candidates = []
    for center_id, score in sorted(center_scores.items()):
        if threshold is None or score <= threshold:
            continue
        point = points[center_id]
        bounds = {}
        for name, value in point.items():
            spec = SPACE[name]
            if spec["kind"] == "lattice":
                values, index = spec["values"], spec["values"].index(value)
                bounds[name] = {"low": values[max(0, index - 1)], "high": values[min(len(values) - 1, index + 1)]}
            else:
                half = (spec["high"] - spec["low"]) / count
                bounds[name] = {"low": max(spec["low"], value - half), "high": min(spec["high"], value + half)}
        candidates.append({"center_id": center_id, "score": score, "threshold": threshold,
                           "center": point, "bounds": bounds})
    return candidates, threshold


def _write_json(path: Path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def _append(path: Path, value):
    with path.open("a") as stream:
        stream.write(json.dumps(value, sort_keys=True) + "\n")


def run_campaign(trial_runner: Callable[[dict], dict] = run_trial, *, count: int = CENTER_COUNT,
                 seed: int = SEED, artifacts: Path | None = None, start_center: int = 0,
                 end_center: int | None = None, resume: Path | None = None,
                 echo: Callable[[str], None] = print) -> dict:
    """Run a sequential campaign, optionally over a center range or from an artifact directory."""
    end_center = count - 1 if end_center is None else end_center
    if not 0 <= start_center <= end_center < count:
        raise ValueError(f"center range must satisfy 0 <= start <= end < {count}")
    started = datetime.now(timezone.utc)
    root = Path(artifacts or ROOT / "artifacts")
    points = latin_hypercube(count, seed)
    if resume is None:
        directory = root / f"multi-experiment-{started.strftime('%Y%m%d-%H%M%S')}-{seed}"
        directory.mkdir(parents=True, exist_ok=False)
        campaign = {"schema_version": 1, "seed": seed, "center_count": count,
                    "space": SPACE, "baseline_config": default_config(), "started_at": started.isoformat(),
                    "execution_order": [], "status": "running"}
        _write_json(directory / "campaign.json", campaign)
    else:
        directory = Path(resume)
        campaign = _read_json(directory / "campaign.json", None)
        if not isinstance(campaign, dict):
            raise ValueError(f"resume directory has no readable campaign.json: {directory}")
        if campaign.get("seed") != seed or campaign.get("center_count") != count:
            raise ValueError("resume campaign seed or center count does not match requested campaign")
        campaign["resumed_at"] = started.isoformat()
        campaign["status"] = "running"
    sample_path, response_path, jacobian_path = (directory / "samples.jsonl", directory / "responses.jsonl", directory / "jacobians.jsonl")
    samples = {}
    for line in sample_path.read_text().splitlines() if sample_path.exists() else []:
        try:
            sample = _read_json_line(line)
            samples[sample["sample_id"]] = {**sample, "response": extract_response(sample["result"])}
        except (KeyError, TypeError, json.JSONDecodeError):
            continue
    existing_jacobians = {
        (record.get("center_id", -1), record.get("dimension"), record.get("metric"))
        for line in jacobian_path.read_text().splitlines()
        for record in [_read_json_line(line)]
    } if jacobian_path.exists() else set()

    def dispatch(sample_id, role, point, center_id=None, dimension=None):
        if sample_id in samples:
            echo(f"[cached] {sample_id}")
            return samples[sample_id]
        config = apply_point(default_config(), point)
        echo(f"[{len(samples) + 1}] {sample_id}")
        try:
            result = trial_runner(config)
        except Exception as exc:  # Preserve campaign evidence even for caller errors.
            result = {"status": "failed", "error": f"campaign runner exception: {exc}"}
        response = extract_response(result)
        sample = {"sample_id": sample_id, "role": role, "center_id": center_id,
                  "dimension": dimension, "point": point, "config": config, "result": result}
        samples[sample_id] = {**sample, "response": response}
        campaign["execution_order"].append(sample_id)
        _append(sample_path, sample)
        _append(response_path, {"sample_id": sample_id, "center_id": center_id, "role": role,
                                "dimension": dimension, **response})
        return samples[sample_id]

    baseline = dispatch("baseline", "baseline", {name: _get_path(default_config(), spec["paths"][0]) for name, spec in SPACE.items()})
    for center_id in range(start_center, end_center + 1):
        point = points[center_id]
        dispatch(f"c{center_id}", "center", point, center_id)
        for dimension in SPACE:
            pair = stencil(point, dimension)
            if pair is None:
                # This should be rare, but is explicit evidence if LHS projects to an edge.
                continue
            lower = dispatch(f"c{center_id}-{dimension}-", "perturbation", pair[0], center_id, dimension)
            upper = dispatch(f"c{center_id}-{dimension}+", "perturbation", pair[1], center_id, dimension)
            for record in jacobian(center_id, dimension, lower, upper, baseline["response"]):
                key = record["center_id"], record["dimension"], record["metric"]
                if key not in existing_jacobians:
                    _append(jacobian_path, record)
                    existing_jacobians.add(key)

    jacobians = [_read_json_line(line) for line in jacobian_path.read_text().splitlines()] if jacobian_path.exists() else []
    rois, threshold = roi_candidates(points, jacobians, count=count)
    _write_json(directory / "roi-candidates.json", {"multiplier": ROI_MULTIPLIER, "threshold": threshold,
                                                       "candidates": rois})
    nominal = [s for s in samples.values() if s["role"] == "center"]
    campaign.update(finished_at=datetime.now(timezone.utc).isoformat(), status="completed",
                    baseline_artifact=baseline["result"].get("artifacts"),
                    selected_centers=list(range(start_center, end_center + 1)),
                    valid_nominal_centers=sum(s["result"].get("status") == "passed" for s in nominal),
                    total_trials=len(samples), roi_count=len(rois), roi_threshold=threshold)
    _write_json(directory / "campaign.json", campaign)
    return {"status": "completed" if campaign["valid_nominal_centers"] else "failed",
            "artifacts": str(directory), **{key: campaign[key] for key in ("total_trials", "valid_nominal_centers", "roi_count")}}


def _read_json_line(line: str) -> dict:
    return json.loads(line)
