#!/usr/bin/env python3
"""Analyze continuous online-control trajectories and draw a 3x2 spectrum plot."""
import argparse
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ranlab.continuous import REDUCED_DIMENSIONS, epoch_schedule
from ranlab.dataset import build_dataset_report

CONTROLS = ("config.mcs.dl_max", "config.harq.dl_max_rounds", "config.scheduler.min_grant_prb")
CONTROL_RANGE = np.array([10.0, 3.0, 19.0])
KPI_SCALES = {"kpi.dl.bler": .10, "kpi.dl.mcs": 28.0,
              "kpi.mac_goodput_mbps.dl": 20.0, "cell.aggregate_goodput_mbps.dl": 120.0,
              "cell.scheduler.active_ues": 6.0, "cell.scheduler.dl_prb_utilization": 1.0}


def number(value):
    try:
        value = float(value)
        return value if np.isfinite(value) else None
    except (TypeError, ValueError):
        return None


def dimension(values, threshold):
    energy = values ** 2
    if not len(energy) or energy.sum() <= 0:
        raise ValueError("zero singular-value energy")
    return int(np.searchsorted(np.cumsum(energy) / energy.sum(), threshold) + 1)


def hscore(rows):
    streams = defaultdict(list)
    metrics = [name for name in KPI_SCALES if any(number(row.get(name)) is not None for row in rows)]
    for row in rows:
        controls = [number(row.get(name)) for name in CONTROLS]
        targets = [number(row.get(name)) for name in metrics]
        if None not in controls and None not in targets:
            streams[row.get("ue.logical_id") or row.get("ue.rnti")].append((row["observation.timestamp"], controls, targets))
    samples, labels = [], []
    for stream, observations in streams.items():
        observations.sort()
        for index in range(28, len(observations)):
            samples.append(([item[1] for item in observations[index - 28:index]], observations[index][2]))
            labels.append(stream)
    if len(set(labels)) < 2 or not samples:
        raise ValueError("continuous H-Score needs complete 29-record histories from at least two UE streams")
    x, y = np.asarray([item[0] for item in samples]), np.asarray([item[1] for item in samples])
    names = sorted(set(labels)); rng = np.random.default_rng(70); rng.shuffle(names)
    train_names = set(names[:max(1, min(len(names) - 1, int(np.floor(2 * len(names) / 3))))])
    train = np.array([label in train_names for label in labels]); test = ~train
    mean_x, scale_x = x[train].mean(0, keepdims=True), x[train].std(0, keepdims=True)
    mean_y, scale_y = y[train].mean(0, keepdims=True), y[train].std(0, keepdims=True)
    x, y = (x - mean_x) / np.where(scale_x > 1e-8, scale_x, 1), (y - mean_y) / np.where(scale_y > 1e-8, scale_y, 1)
    def spectrum(mask):
        return np.linalg.svd(x[mask].reshape(mask.sum(), -1).T @ y[mask] / mask.sum(), compute_uv=False)
    train_values, test_values = spectrum(train), spectrum(test)
    return {"metrics": metrics, "samples": len(samples), "train_streams": sorted(train_names),
            "test_streams": sorted(set(names) - train_names), "train_singular_values": train_values.tolist(),
            "test_singular_values": test_values.tolist(),
            "d_H_95": dimension(train_values, .95), "d_H_99": dimension(train_values, .99),
            "heldout_d_H_95": dimension(test_values, .95), "heldout_d_H_99": dimension(test_values, .99)}


def jacobian(rows):
    values = defaultdict(lambda: defaultdict(list))
    metrics = [name for name in KPI_SCALES if any(number(row.get(name)) is not None for row in rows)]
    for row in rows:
        epoch = row.get("observation.epoch_id")
        if epoch:
            for metric in metrics:
                value = number(row.get(metric))
                if value is not None: values[epoch][metric].append(value)
    medians = {epoch: {metric: float(np.median(items)) for metric, items in fields.items()}
               for epoch, fields in values.items()}
    blocks = []
    excluded = []
    for center in range(8):
        columns = []
        for dimension_name, range_ in zip(REDUCED_DIMENSIONS, CONTROL_RANGE):
            lo, hi = f"c{center}-{dimension_name}-", f"c{center}-{dimension_name}+"
            common = sorted(set(medians.get(lo, {})) & set(medians.get(hi, {})))
            if not common:
                excluded.append({"center_id": center, "dimension": dimension_name, "reason": "no_common_kpis"})
                continue
            point_lo = next(item["point"] for item in epoch_schedule() if item["epoch_id"] == lo)
            point_hi = next(item["point"] for item in epoch_schedule() if item["epoch_id"] == hi)
            delta = point_hi[dimension_name] - point_lo[dimension_name]
            columns.append({metric: (medians[hi][metric] - medians[lo][metric]) / delta * range_ / KPI_SCALES[metric]
                            for metric in common})
        common = sorted(set.intersection(*(set(column) for column in columns))) if len(columns) == 3 else []
        if common:
            blocks.extend([[column[metric] for column in columns] for metric in common])
        else:
            excluded.append({"center_id": center, "reason": "incomplete_stencil"})
    if not blocks:
        raise ValueError("no complete local Jacobian rows")
    singular = np.linalg.svd(np.asarray(blocks), compute_uv=False)
    return {"normalized_jacobian": blocks, "singular_values": singular.tolist(), "excluded": excluded,
            "d_J_95": dimension(singular, .95), "d_J_99": dimension(singular, .99)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trajectories", nargs="+", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    reports = []
    for index, artifact in enumerate(args.trajectories, 1):
        csv_path = args.output / f"trajectory-{index}.csv"
        report = build_dataset_report([artifact], csv_path)
        if report["skipped"]:
            raise ValueError(f"{artifact}: {report['skipped']}")
        result = {"trajectory": str(artifact), "hscore": hscore(report["rows"]), "jacobian": jacobian(report["rows"])}
        (args.output / f"trajectory-{index}.json").write_text(json.dumps(result, indent=2) + "\n")
        reports.append(result)
    fig, axes = plt.subplots(len(reports), 2, figsize=(9, 2.8 * len(reports)), squeeze=False)
    for index, report in enumerate(reports):
        for axis, values, title, keys in ((axes[index, 0], np.asarray(report["hscore"]["train_singular_values"]), "H-Score", ("d_H_95", "d_H_99")),
                                          (axes[index, 1], np.asarray(report["jacobian"]["singular_values"]), "Jacobian", ("d_J_95", "d_J_99"))):
            axis.semilogy(range(1, len(values) + 1), values / values[0], "o-")
            axis.set_title(f"Run {index + 1}: {title} (95%={report['hscore'].get(keys[0], report['jacobian'].get(keys[0]))}, 99%={report['hscore'].get(keys[1], report['jacobian'].get(keys[1]))})")
            axis.set_xlabel("Singular mode"); axis.set_ylabel(r"$\sigma_k/\sigma_1$"); axis.grid(True, which="both", alpha=.3)
    fig.tight_layout(); fig.savefig(args.output / "continuous-spectra.png", dpi=180)
    (args.output / "summary.json").write_text(json.dumps({"runs": reports}, indent=2) + "\n")


if __name__ == "__main__":
    main()
