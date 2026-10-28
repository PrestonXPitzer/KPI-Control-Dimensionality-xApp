#!/usr/bin/env python3
"""Collect a crossed five-axis / variable-SNR E2 dataset and train its policy."""
from __future__ import annotations

import argparse
import csv
from collections import Counter
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from neural.train_controller import aggregate_dataset, train
from ranlab.campaign import default_config
from ranlab.config import load_config
from ranlab.continuous import (E2_SNR_LEVELS, five_axis_e2_schedule,
                               variable_snr_e2_schedule)
from ranlab.dataset import build_dataset_report
from ranlab.runner import run_trial

REPEATS = 3
SETTLE_SECONDS = 2
MEASUREMENT_SECONDS = 12
USE_SEPARATE_ACTION_CLIENT = True


def campaign_config(seed: int = 20261019, offered_rate_mbps: float = .05) -> tuple[dict, list[dict], list[dict]]:
    base = load_config(default_config())
    sweep, profile = variable_snr_e2_schedule(seed=seed)
    base["scenario"]["ue_count"] = 6
    base["e2"]["enabled"] = True
    base["e2"]["control"].update({"mode": "schedule", "settle_seconds": SETTLE_SECONDS,
                                  "measurement_seconds": MEASUREMENT_SECONDS,
                                  "action_chunk_size": 32,
                                  "separate_action_client": USE_SEPARATE_ACTION_CLIENT,
                                  "schedule": [{"epoch_id": item["epoch_id"],
                                                "action": item["action"]} for item in sweep]})
    base["channel"].update({"model": "awgn", "snr_db": 64.0, "noise_power_db": -100.0,
                            "path_loss_db": 20.0, "controller": "rfsim_telnet",
                            "profile": profile})
    base["traffic"]["dl"].update({"enabled": True, "offered_rate_mbps": offered_rate_mbps,
                                  "packet_size_bytes": 512})
    base["traffic"]["ul"].update({"enabled": True, "offered_rate_mbps": offered_rate_mbps,
                                  "packet_size_bytes": 512})
    # E2 continuous mode does not launch warm-up traffic, but the shared
    # configuration validator retains a positive legacy phase value.
    base["traffic"]["warmup_seconds"] = 1
    base["online_controller"].update({"enabled": False, "schedule": []})
    # Leave the channel profile in source form; run_trial normalizes configs
    # again, so returning normalized `effective_channel` entries would make
    # the second validation reject them as unknown input keys.
    return base, sweep, profile


def _float(row: dict, key: str) -> float | None:
    try:
        value = float(row[key])
        return value if math.isfinite(value) else None
    except (KeyError, TypeError, ValueError):
        return None


def make_goodput_plot(dataset: str | Path, output: str | Path) -> dict:
    """Plot aligned six-UE DL/UL/balanced goodput with observed SNR changes."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    with Path(dataset).open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    grouped: dict[tuple[str, str], list[dict]] = {}
    for row in rows:
        if row.get("trial_status") == "passed" and row.get("observation.timestamp"):
            grouped.setdefault((row.get("trial_id", ""), row["observation.timestamp"]), []).append(row)
    trajectories: dict[str, list[dict]] = {}
    for (trial_id, stamp), group in grouped.items():
        try:
            timestamp = datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
        dl = [_float(row, "kpi.mac_goodput_mbps.dl") for row in group]
        ul = [_float(row, "kpi.mac_goodput_mbps.ul") for row in group]
        dl = [v for v in dl if v is not None]
        ul = [v for v in ul if v is not None]
        if not dl or not ul:
            continue
        dl_sum, ul_sum = sum(dl), sum(ul)
        snrs = [_float(row, "config.channel_runtime.effective.snr_db") for row in group]
        snrs = [v for v in snrs if v is not None]
        active = [_float(row, "cell.scheduler.active_ues") for row in group]
        active = [v for v in active if v is not None]
        trajectories.setdefault(trial_id, []).append({
            "timestamp": timestamp, "dl": dl_sum, "ul": ul_sum,
            "balanced": 0.0 if dl_sum <= 0 or ul_sum <= 0 else 2*dl_sum*ul_sum/(dl_sum+ul_sum),
            "snr": snrs[0] if snrs else None,
            "active_ues": sum(active)/len(active) if active else math.nan,
        })
    if len(trajectories) < 1:
        raise ValueError("No timestamped DL/UL goodput observations are available to plot")

    aligned: dict[int, dict[str, list[float]]] = {}
    snr_at: dict[int, list[float]] = {}
    transition_bins = set()
    for values in trajectories.values():
        values.sort(key=lambda item: item["timestamp"])
        origin = values[0]["timestamp"]
        previous_snr = None
        for value in values:
            second = max(0, int(value["timestamp"] - origin))
            bucket = second // 14
            bucket_data = aligned.setdefault(bucket, {"dl": [], "ul": [], "balanced": [], "active_ues": []})
            for metric in bucket_data:
                bucket_data[metric].append(value[metric])
            if value["snr"] is not None:
                snr_at.setdefault(bucket, []).append(value["snr"])
                if previous_snr is not None and value["snr"] != previous_snr:
                    transition_bins.add(bucket)
                previous_snr = value["snr"]

    x = sorted(aligned)
    fig, ax = plt.subplots(figsize=(13, 6.5))
    colors = {"dl": "#2474b5", "ul": "#d95f02", "balanced": "#25855a"}
    labels = {"dl": "DL goodput", "ul": "UL goodput", "balanced": "Balanced goodput"}
    for metric in ("dl", "ul", "balanced"):
        means = [sum(aligned[b][metric])/len(aligned[b][metric]) for b in x]
        ax.plot([b*14/60 for b in x], means, color=colors[metric], label=labels[metric], linewidth=1.8)
    ue_axis = ax.twinx()
    ue_counts = [sum(v for v in aligned[b]["active_ues"] if math.isfinite(v)) /
                 sum(math.isfinite(v) for v in aligned[b]["active_ues"])
                 if any(math.isfinite(v) for v in aligned[b]["active_ues"]) else math.nan for b in x]
    if any(math.isfinite(value) for value in ue_counts):
        ue_axis.step([b*14/60 for b in x], ue_counts, where="mid", color="#4b5563",
                     linestyle=":", linewidth=1.4, label="Active UEs")
        ue_axis.set_ylim(0, 6.5)
        ue_axis.set_ylabel("Active UEs (cell KPM)")
    for bucket in sorted(transition_bins):
        ax.axvline(bucket*14/60, color="#6b7280", linestyle="--", linewidth=.9, alpha=.65)
    # Label observed SNR segments rather than assuming a complete campaign;
    # this keeps short validation traces correctly annotated too.
    snr_modes = {bucket: Counter(values).most_common(1)[0][0]
                 for bucket, values in snr_at.items() if values}
    observed_snrs = sorted(set(snr_modes.values()))
    for snr in observed_snrs:
        bins = [bucket for bucket, mode in snr_modes.items() if mode == snr]
        if bins:
            midpoint = (min(bins)+max(bins))/2*14/60
            ax.text(midpoint, .98, f"{snr:g} dB", transform=ax.get_xaxis_transform(),
                    ha="center", va="top", fontsize=9, color="#374151")
    ax.set(title="Six-UE E2 Goodput During Crossed Control / SNR Sweep",
           xlabel="Elapsed collection time (minutes)", ylabel="Aggregate goodput (Mbps)")
    ax.grid(True, alpha=.22)
    handles, legend_labels = ax.get_legend_handles_labels()
    ue_handles, ue_labels = ue_axis.get_legend_handles_labels()
    ax.legend(handles+ue_handles, legend_labels+ue_labels, loc="best")
    fig.tight_layout()
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output, dpi=160)
    plt.close(fig)
    return {"plot": str(output), "timestamp_groups": sum(map(len, trajectories.values())),
            "trajectories": len(trajectories), "snr_transition_bins": sorted(transition_bins)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path,
                        default=Path("artifacts") / f"e2-variable-snr-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}")
    parser.add_argument("--seed", type=int, default=20261019)
    parser.add_argument("--runs", type=int, default=REPEATS)
    parser.add_argument("--reuse-artifact", type=Path, action="append", default=[],
                        help="reuse a prior passed trajectory with the same schedule/SNR profile")
    parser.add_argument("--epochs", type=int, default=50)
    parser.add_argument("--offered-rate-mbps", type=float, default=.05,
                        help="offered rate per UE per direction (default matches the established E2 example)")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.runs < 1 or args.epochs < 1:
        parser.error("--runs and --epochs must be positive")
    if len(args.reuse_artifact) > args.runs:
        parser.error("--reuse-artifact count cannot exceed --runs")
    args.output.mkdir(parents=True, exist_ok=False)
    if not math.isfinite(args.offered_rate_mbps) or args.offered_rate_mbps <= 0:
        parser.error("--offered-rate-mbps must be a positive finite value")
    config, schedule, profile = campaign_config(args.seed, args.offered_rate_mbps)
    (args.output / "schedule.json").write_text(json.dumps(schedule, indent=2) + "\n")
    (args.output / "config.json").write_text(json.dumps(config, indent=2) + "\n")
    estimated_active = len(schedule)*(SETTLE_SECONDS+MEASUREMENT_SECONDS) + 10
    manifest = {"status": "planned", "runs": args.runs, "epochs_per_snr": len(five_axis_e2_schedule()),
                "snr_levels_db": list(E2_SNR_LEVELS), "schedule_epochs_per_run": len(schedule),
                "separate_action_client": USE_SEPARATE_ACTION_CLIENT,
                "settle_seconds": SETTLE_SECONDS, "measurement_seconds": MEASUREMENT_SECONDS,
                "estimated_active_seconds": estimated_active,
                "acquisition_snr_db": 64, "channel_profile": profile, "seed": args.seed,
                "offered_rate_mbps_per_ue_per_direction": args.offered_rate_mbps,
                "training_epochs": args.epochs, "trials": []}
    (args.output / "campaign.json").write_text(json.dumps(manifest, indent=2) + "\n")
    if args.dry_run:
        print(json.dumps(manifest, indent=2))
        return 0

    trial_dirs = []
    for run_number, artifact_dir in enumerate(args.reuse_artifact, 1):
        result_path = artifact_dir / "result.json"
        if not result_path.is_file():
            raise RuntimeError(f"reused trajectory has no result.json: {artifact_dir}")
        result = json.loads(result_path.read_text())
        if result.get("status") != "passed":
            raise RuntimeError(f"only passed trajectories can be reused: {artifact_dir}")
        trial_dirs.append(str(artifact_dir.resolve()))
        manifest["trials"].append({"run": run_number, "trial_id": result.get("trial_id"),
                                   "status": result.get("status"),
                                   "artifacts": str(artifact_dir.resolve()), "reused": True})
    if trial_dirs:
        manifest["status"] = "collecting"
        (args.output / "campaign.json").write_text(json.dumps(manifest, indent=2) + "\n")
    for run_number in range(len(args.reuse_artifact)+1, args.runs+1):
        print(f"Starting trajectory {run_number}/{args.runs} ({len(schedule)} control epochs)", flush=True)
        result = run_trial(config)
        (args.output / f"run-{run_number}.json").write_text(json.dumps(result, indent=2) + "\n")
        manifest["trials"].append({"run": run_number, "trial_id": result.get("trial_id"),
                                   "status": result.get("status"), "artifacts": result.get("artifacts"),
                                   "reused": False})
        manifest["status"] = "collecting"
        (args.output / "campaign.json").write_text(json.dumps(manifest, indent=2) + "\n")
        if result.get("status") != "passed":
            manifest["status"] = "failed"
            manifest["error"] = result.get("error", "trajectory failed")
            (args.output / "campaign.json").write_text(json.dumps(manifest, indent=2) + "\n")
            print(json.dumps(manifest, indent=2))
            return 1
        trial_dirs.append(result["artifacts"])

    dataset_path = args.output / "e2-dataset.csv"
    export = build_dataset_report(trial_dirs, dataset_path)
    export_summary = {"rows": len(export.get("rows", [])), "skipped": export.get("skipped", [])}
    (args.output / "dataset-export.json").write_text(json.dumps(export_summary, indent=2) + "\n")
    samples = aggregate_dataset(dataset_path)
    # Several stencil rows deliberately share the same effective five-axis
    # snapshot. A chunk-reconnect can also push a boundary epoch just beyond
    # the timed SNR switch, while that same action snapshot was already
    # measured within the intended SNR block. Validate experimental coverage
    # by distinct action/SNR pairs, not the trace-label epoch ID.
    observed = {(item["trial_id"], float(item["features"]["channel_snr_db"]),
                 tuple(sorted(item["action"].items()))) for item in samples}
    trial_ids = [entry["trial_id"] for entry in manifest["trials"]]
    expected = {(trial_id, float(item["snr_db"]), tuple(sorted(item["action"].items())))
                for trial_id in trial_ids for item in schedule}
    missing = sorted(expected - observed)
    if missing:
        raise RuntimeError(f"Dataset is missing {len(missing)} distinct SNR/action snapshots; first: {missing[:5]}")
    model_path = args.output / "controller.pt"
    metadata = train(dataset_path, model_path, epochs=args.epochs, seed=args.seed)
    (args.output / "training-report.json").write_text(json.dumps(metadata, indent=2) + "\n")
    plot = make_goodput_plot(dataset_path, args.output / "goodput-over-time.png")
    manifest.update({"status": "completed", "dataset": str(dataset_path),
                     "observations": len(samples), "checkpoint": str(model_path),
                     "training_epochs": metadata["epochs"], "training": metadata,
                     "goodput_plot": plot, "missing_snr_action_snapshots": missing})
    (args.output / "campaign.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps({"status": manifest["status"], "output": str(args.output),
                      "observations": len(samples), "checkpoint": str(model_path),
                      "goodput_plot": plot}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
