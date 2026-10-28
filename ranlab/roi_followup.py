"""Re-evaluate a recorded ROI center under named signal conditions."""
from __future__ import annotations

from copy import deepcopy
import json
import math
from pathlib import Path
from statistics import median
from typing import Callable

from .campaign import RESPONSE_FLOORS, extract_response
from .config import load_config
from .runner import run_trial


def _merge(target: dict, changes: dict) -> None:
    for key, value in changes.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _merge(target[key], value)
        else:
            target[key] = deepcopy(value)


def _set_path(target: dict, path: str, value) -> None:
    node = target
    parts = path.split(".")
    for part in parts[:-1]:
        if not isinstance(node.get(part), dict):
            node[part] = {}
        node = node[part]
    node[parts[-1]] = value


def _get_path(target: dict, path: str):
    for part in path.split("."):
        if not isinstance(target, dict):
            return None
        target = target.get(part)
    return target


def load_center(campaign: Path, center_id: int) -> dict:
    """Load the canonical config recorded for a nominal campaign center."""
    samples = Path(campaign) / "samples.jsonl"
    if not samples.exists():
        raise ValueError(f"campaign has no samples.jsonl: {campaign}")
    for line in samples.read_text().splitlines():
        try:
            sample = json.loads(line)
        except json.JSONDecodeError:
            continue
        if sample.get("role") == "center" and sample.get("center_id") == center_id:
            config = sample.get("config")
            if isinstance(config, dict):
                return config
    raise ValueError(f"center {center_id} was not recorded in {campaign}")


def read_conditions(path: Path | None) -> list[dict]:
    """Read a condition file, or return the unmodified-center condition.

    The JSON format is an object with a ``conditions`` array.  Each entry has
    a unique ``name`` and optional nested ``overrides`` to merge into the
    recorded config.
    """
    if path is None:
        return [{"name": "recorded", "overrides": {}}]
    try:
        value = json.loads(Path(path).read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read condition file {path}: {exc}") from exc
    conditions = value.get("conditions") if isinstance(value, dict) else value
    if not isinstance(conditions, list) or not conditions:
        raise ValueError("condition file must contain a non-empty conditions array")
    names = set()
    checked = []
    for item in conditions:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"]:
            raise ValueError("each condition needs a non-empty string name")
        if item["name"] in names:
            raise ValueError(f"duplicate condition name: {item['name']}")
        overrides = item.get("overrides", {})
        if not isinstance(overrides, dict):
            raise ValueError(f"condition {item['name']} overrides must be an object")
        names.add(item["name"])
        checked.append({"name": item["name"], "overrides": overrides})
    return checked


def _configured(center: dict, overrides: dict, parameter: str, x: float) -> dict:
    config = deepcopy(center)
    _merge(config, overrides)
    # snr_db is a convenience input; its rendered dBFS noise must be derived
    # again whenever SNR is changed, rather than retaining a recorded value.
    if parameter == "channel.snr_db" or _get_path(overrides, "channel.snr_db") is not None:
        _set_path(config, "channel.noise_power_db", None)
    _set_path(config, parameter, x)
    return load_config(config)


def _aggregate(samples: list[dict], metric: str) -> float | None:
    values = [sample["response"]["values"].get(metric) for sample in samples
              if sample["response"]["status"] == "available"]
    values = [float(value) for value in values
              if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)]
    return median(values) if values else None


def run_followup(campaign: Path, center_id: int, *, parameter: str = "channel.snr_db",
                 step: float = 0.25, conditions: list[dict] | None = None,
                 repeats: int = 1, artifacts: Path | None = None,
                 trial_runner: Callable[[dict], dict] = run_trial,
                 echo: Callable[[str], None] = print) -> dict:
    """Run central differences for one recorded center under signal conditions."""
    if not isinstance(step, (int, float)) or not math.isfinite(step) or step <= 0:
        raise ValueError("step must be a positive finite number")
    if type(repeats) is not int or repeats < 1:
        raise ValueError("repeats must be a positive integer")
    center = load_center(campaign, center_id)
    x_center = _get_path(center, parameter)
    if not isinstance(x_center, (int, float)) or isinstance(x_center, bool) or not math.isfinite(x_center):
        raise ValueError(f"recorded center has no finite numeric {parameter}")
    conditions = conditions or [{"name": "recorded", "overrides": {}}]
    output = Path(artifacts or Path(campaign) / f"roi-followup-c{center_id}")
    output.mkdir(parents=True, exist_ok=False)
    manifest = {"schema_version": 1, "campaign": str(Path(campaign)), "center_id": center_id,
                "parameter": parameter, "center_value": x_center, "step": step,
                "repeats": repeats, "conditions": conditions}
    (output / "followup.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    sample_path = output / "samples.jsonl"
    derivative_path = output / "derivatives.jsonl"
    all_records = []
    for condition in conditions:
        name, overrides = condition["name"], condition.get("overrides", {})
        lower, upper = [], []
        for side, value, collection in (("lower", x_center - step, lower), ("upper", x_center + step, upper)):
            config = _configured(center, overrides, parameter, value)
            for repeat in range(repeats):
                sample_id = f"{name}-{side}-{repeat}"
                echo(f"[{sample_id}] {parameter}={value}")
                try:
                    result = trial_runner(config)
                except Exception as exc:
                    result = {"status": "failed", "error": f"follow-up runner exception: {exc}"}
                sample = {"sample_id": sample_id, "condition": name, "side": side, "repeat": repeat,
                          "parameter": parameter, "parameter_value": value, "config": config,
                          "result": result, "response": extract_response(result)}
                collection.append(sample)
                with sample_path.open("a") as stream:
                    stream.write(json.dumps(sample, sort_keys=True) + "\n")
        for metric in sorted(RESPONSE_FLOORS):
            lo, hi = _aggregate(lower, metric), _aggregate(upper, metric)
            record = {"center_id": center_id, "condition": name, "parameter": parameter,
                      "x_lower": x_center - step, "x_upper": x_center + step,
                      "metric": metric, "y_lower": lo, "y_upper": hi, "derivative": None,
                      "lower_successes": sum(s["response"]["status"] == "available" for s in lower),
                      "upper_successes": sum(s["response"]["status"] == "available" for s in upper),
                      "excluded_reason": None}
            if lo is None or hi is None:
                record["excluded_reason"] = "metric_unavailable_or_trial_failed"
            else:
                record["derivative"] = (hi - lo) / (2 * step)
            all_records.append(record)
            with derivative_path.open("a") as stream:
                stream.write(json.dumps(record, sort_keys=True) + "\n")
    available = [r for r in all_records if r["derivative"] is not None]
    result = {"status": "completed", "artifacts": str(output), "center_id": center_id,
              "parameter": parameter, "conditions": len(conditions), "trials": len(conditions) * 2 * repeats,
              "available_derivatives": len(available), "total_derivatives": len(all_records)}
    (output / "result.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return result
