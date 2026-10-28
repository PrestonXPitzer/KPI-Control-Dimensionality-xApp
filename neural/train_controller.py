#!/usr/bin/env python3
"""Train a KPI-optimizing five-axis MAC policy from Ranlab E2 CSV exports.

The smoke-policy objective selects the best *observed* complete action on the
training partition, then fits an MLP to predict that action from aggregated
per-indication KPI and channel-state features. This is intentionally not an
claim of counterfactual or out-of-distribution optimization.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
import statistics
from typing import Iterable


FEATURES = (
    "active_ues", "channel_snr_db", "channel_noise_power_db", "channel_path_loss_db",
    "dl_throughput_mean_mbps", "dl_throughput_std_mbps",
    "ul_throughput_mean_mbps", "ul_throughput_std_mbps",
    "rlc_delay_mean_us", "rlc_delay_p95_us", "dl_prb_mean_pct", "ul_prb_mean_pct",
)
TARGETS = ("dl_max_mcs", "ul_max_mcs", "dl_harq_round_max",
           "ul_harq_round_max", "min_grant_prb")
TARGET_COLUMNS = {
    "dl_max_mcs": "config.mcs.dl_max",
    "ul_max_mcs": "config.mcs.ul_max",
    "dl_harq_round_max": "config.harq.dl_max_rounds",
    "ul_harq_round_max": "config.harq.ul_max_rounds",
    "min_grant_prb": "config.scheduler.min_grant_prb",
}


def _number(row: dict[str, str], key: str) -> float | None:
    try:
        value = float(row[key])
    except (KeyError, TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _mean(values: Iterable[float]) -> float:
    values = list(values)
    return sum(values) / len(values) if values else 0.0


def _std(values: list[float]) -> float:
    return statistics.pstdev(values) if len(values) > 1 else 0.0


def aggregate_dataset(path: str | Path) -> list[dict]:
    """Collapse per-UE CSV rows into one sample per KPM indication timestamp."""
    with Path(path).open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    groups: dict[tuple[str, str], list[dict[str, str]]] = {}
    for row in rows:
        if row.get("trial_status") != "passed" or not row.get("observation.timestamp"):
            continue
        groups.setdefault((row.get("trial_id", ""), row["observation.timestamp"]), []).append(row)

    samples = []
    for (_, timestamp), group in sorted(groups.items(), key=lambda item: item[0][1]):
        first = group[0]
        controls = {name: _number(first, column) for name, column in TARGET_COLUMNS.items()}
        if any(value is None for value in controls.values()):
            continue
        def collect(key):
            return [value for row in group if (value := _number(row, key)) is not None]
        dl = collect("kpi.mac_goodput_mbps.dl")
        ul = collect("kpi.mac_goodput_mbps.ul")
        delay = collect("kpi.e2.DRB.RlcSduDelayDl.value")
        dl_prb = collect("kpi.e2.RRU.PrbTotDl.value")
        ul_prb = collect("kpi.e2.RRU.PrbTotUl.value")
        dl_kbps = collect("kpi.e2.DRB.UEThpDl.value")
        ul_kbps = collect("kpi.e2.DRB.UEThpUl.value")
        # The schema-v2 goodput is in Mbps; use KPM throughput in kbps only
        # when a corresponding schema-v2 value is unavailable.
        if not dl:
            dl = [x / 1000 for x in dl_kbps]
        if not ul:
            ul = [x / 1000 for x in ul_kbps]
        if not dl or not ul:
            continue
        # The top-level channel value is the attach-safe baseline. Use the
        # acknowledged runtime profile when available for variable-SNR runs.
        snr = _number(first, "config.channel_runtime.effective.snr_db")
        if snr is None:
            snr = _number(first, "config.channel.snr_db")
        noise = _number(first, "config.channel.noise_power_db")
        path_loss = _number(first, "config.channel.path_loss_db")
        sample = {
            "trial_id": first.get("trial_id", ""),
            "timestamp": timestamp,
            "epoch_id": first.get("observation.epoch_id"),
            "features": {
                "active_ues": float(len({row.get("ue.logical_id") for row in group})),
                "channel_snr_db": snr if snr is not None else 0.0,
                "channel_noise_power_db": noise if noise is not None else 0.0,
                "channel_path_loss_db": path_loss if path_loss is not None else 0.0,
                "dl_throughput_mean_mbps": _mean(dl), "dl_throughput_std_mbps": _std(dl),
                "ul_throughput_mean_mbps": _mean(ul), "ul_throughput_std_mbps": _std(ul),
                "rlc_delay_mean_us": _mean(delay),
                "rlc_delay_p95_us": _percentile(delay, .95),
                "dl_prb_mean_pct": _mean(dl_prb), "ul_prb_mean_pct": _mean(ul_prb),
            },
            "action": {key: int(value) for key, value in controls.items()},
            "delay_values_us": delay,
            "dl_values_mbps": dl,
            "ul_values_mbps": ul,
        }
        samples.append(sample)
    if len(samples) < 5:
        raise ValueError(f"Need at least five complete timestamped E2 observations; found {len(samples)}")
    return samples


def _percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    values = sorted(values)
    position = (len(values) - 1) * q
    lower = int(position)
    upper = min(lower + 1, len(values) - 1)
    return values[lower] + (values[upper] - values[lower]) * (position - lower)


def balanced_goodput(dl: float, ul: float) -> float:
    return 0.0 if dl <= 0 or ul <= 0 else 2.0 * dl * ul / (dl + ul)


def select_best_action(samples: list[dict], train_fraction: float = .8) -> tuple[dict, dict]:
    """Select the observed action with best balanced goodput under a p95 delay guard."""
    cut = max(1, int(len(samples) * train_fraction))
    train = samples[:cut]
    delay_guard = _percentile([delay for s in train for delay in s["delay_values_us"]], .95)
    grouped: dict[tuple[int, ...], list[dict]] = {}
    for sample in train:
        key = tuple(sample["action"][name] for name in TARGETS)
        grouped.setdefault(key, []).append(sample)
    scored = []
    for key, action_samples in grouped.items():
        delays = [delay for s in action_samples for delay in s["delay_values_us"]]
        p95 = _percentile(delays, .95)
        dl = _mean(value for s in action_samples for value in s["dl_values_mbps"])
        ul = _mean(value for s in action_samples for value in s["ul_values_mbps"])
        scored.append({"action": dict(zip(TARGETS, key)), "balanced_goodput_mbps": balanced_goodput(dl, ul),
                       "dl_mean_mbps": dl, "ul_mean_mbps": ul, "rlc_delay_p95_us": p95,
                       "eligible": p95 <= delay_guard})
    eligible = [item for item in scored if item["eligible"]]
    if not eligible:
        raise ValueError("No observed action satisfies the training-partition RLC-delay guard")
    winner = max(eligible, key=lambda item: item["balanced_goodput_mbps"])
    return winner["action"], {"delay_guard_p95_us": delay_guard, "candidates": scored,
                               "selected": winner}


def select_best_actions_by_snr(samples: list[dict]) -> tuple[dict[float, dict], dict]:
    """Choose one eligible observed action independently at each applied SNR."""
    by_snr: dict[float, list[dict]] = {}
    for sample in samples:
        snr = float(sample["features"]["channel_snr_db"])
        by_snr.setdefault(snr, []).append(sample)
    selected, details = {}, {}
    for snr, snr_samples in sorted(by_snr.items()):
        action, objective = select_best_action(snr_samples, train_fraction=1.0)
        selected[snr] = action
        details[str(snr)] = objective
    if len(selected) < 2:
        raise ValueError("SNR-conditioned training requires observations at two or more applied SNR levels")
    return selected, details


def project_action(values: Iterable[float], candidates: list[dict]) -> dict:
    """Project an MLP output onto the nearest observed complete action."""
    values = list(values)
    if len(values) != len(TARGETS) or not candidates:
        raise ValueError("Expected five output values and at least one observed candidate")
    scales = (28.0, 28.0, 4.0, 4.0, 106.0)
    return min(candidates, key=lambda candidate: sum(
        ((float(values[i]) - candidate[name]) / scales[i]) ** 2
        for i, name in enumerate(TARGETS)))


def plot_loss_history(history: list[dict], output: str | Path) -> Path:
    """Save train/validation MSE by optimizer epoch."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    if not history:
        raise ValueError("Cannot plot an empty loss history")
    epochs = [item["epoch"] for item in history]
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(9, 5.5))
    ax.plot(epochs, [item["train_mse"] for item in history], label="Training MSE")
    ax.plot(epochs, [item["validation_mse"] for item in history], label="Validation MSE")
    ax.set(title="Neural Controller Training Loss", xlabel="Optimizer epoch", ylabel="Mean squared error")
    ax.set_xlim(1, epochs[-1])
    ax.grid(True, alpha=.25)
    ax.legend()
    fig.tight_layout()
    fig.savefig(output, dpi=160)
    plt.close(fig)
    return output


def train(dataset: str | Path, output: str | Path, epochs: int = 250, seed: int = 70) -> dict:
    try:
        import torch
        from torch import nn
    except ImportError as exc:
        raise RuntimeError("Training requires PyTorch; install neural/requirements.txt") from exc

    samples = aggregate_dataset(dataset)
    split = max(1, int(len(samples) * .8))
    if split >= len(samples):
        split = len(samples) - 1
    train_samples, val_samples = samples[:split], samples[split:]
    selected_by_snr, objectives = select_best_actions_by_snr(train_samples)
    candidates = []
    for details in objectives.values():
        for item in details["candidates"]:
            if item["eligible"] and item["action"] not in candidates:
                candidates.append(item["action"])
    x_train = [[s["features"][key] for key in FEATURES] for s in train_samples]
    x_val = [[s["features"][key] for key in FEATURES] for s in val_samples]
    means = [sum(row[i] for row in x_train) / len(x_train) for i in range(len(FEATURES))]
    stds = [math.sqrt(sum((row[i] - means[i]) ** 2 for row in x_train) / len(x_train)) or 1.0
            for i in range(len(FEATURES))]
    x_train = [[(row[i] - means[i]) / stds[i] for i in range(len(FEATURES))] for row in x_train]
    x_val = [[(row[i] - means[i]) / stds[i] for i in range(len(FEATURES))] for row in x_val]
    target_scales = [28.0, 28.0, 4.0, 4.0, 106.0]
    targets = [[selected_by_snr[float(s["features"]["channel_snr_db"])][key] / target_scales[i]
                for i, key in enumerate(TARGETS)] for s in train_samples]
    val_targets = [[selected_by_snr[float(s["features"]["channel_snr_db"])][key] / target_scales[i]
                    for i, key in enumerate(TARGETS)] for s in val_samples]
    torch.manual_seed(seed)
    model = nn.Sequential(nn.Linear(len(FEATURES), 128), nn.ReLU(),
                          nn.Linear(128, 64), nn.ReLU(), nn.Linear(64, len(TARGETS)))
    optimizer = torch.optim.AdamW(model.parameters(), lr=1e-3, weight_decay=1e-4)
    loss_fn = nn.MSELoss()
    tx = torch.tensor(x_train, dtype=torch.float32)
    ty = torch.tensor(targets, dtype=torch.float32)
    vx = torch.tensor(x_val, dtype=torch.float32)
    vy = torch.tensor(val_targets, dtype=torch.float32)
    loss_history = []
    for epoch in range(1, epochs + 1):
        model.train()
        optimizer.zero_grad()
        loss_fn(model(tx), ty).backward()
        optimizer.step()
        model.eval()
        with torch.no_grad():
            loss_history.append({"epoch": epoch,
                                 "train_mse": float(loss_fn(model(tx), ty)),
                                 "validation_mse": float(loss_fn(model(vx), vy))})
    model.eval()
    with torch.no_grad():
        train_loss = float(loss_fn(model(tx), ty))
        val_loss = float(loss_fn(model(vx), vy))
        train_prediction = model(tx).mean(0).tolist()
        val_prediction = model(vx).mean(0).tolist()
    metadata = {
        "schema_version": 1, "model_version": "ranlab-kpi-control-mlp-v1",
        "features": list(FEATURES), "targets": list(TARGETS),
        "normalization": {"mean": means, "std": stds, "target_scales": target_scales},
        "architecture": [len(FEATURES), 128, 64, len(TARGETS)],
        "objective": "maximize harmonic mean DL/UL throughput subject to training p95 RLC delay",
        "objective_details_by_snr": objectives, "candidate_actions": candidates,
        "selected_actions_by_snr": {str(snr): action for snr, action in selected_by_snr.items()},
        "selected_action": selected_by_snr[min(selected_by_snr)],
        "train_observations": len(train_samples),
        "validation_observations": len(val_samples), "source_dataset": str(Path(dataset).resolve()),
        "seed": seed, "optimizer": "AdamW", "epochs": epochs,
        "train_mse": train_loss, "validation_mse": val_loss,
        "loss_history": loss_history,
        "train_prediction": train_prediction, "validation_prediction": val_prediction,
        "torch_version": torch.__version__,
    }
    out = Path(output)
    out.parent.mkdir(parents=True, exist_ok=True)
    loss_plot = plot_loss_history(loss_history, out.with_name(out.stem + "-loss.png"))
    metadata["loss_plot"] = str(loss_plot)
    torch.save({"state_dict": model.state_dict(), "metadata": metadata}, out)
    out.with_suffix(".json").write_text(json.dumps(metadata, indent=2) + "\n")
    return metadata


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--output", type=Path, default=Path("artifacts/neural/controller.pt"))
    parser.add_argument("--epochs", type=int, default=250)
    parser.add_argument("--seed", type=int, default=70)
    args = parser.parse_args()
    print(json.dumps(train(args.dataset, args.output, args.epochs, args.seed), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
