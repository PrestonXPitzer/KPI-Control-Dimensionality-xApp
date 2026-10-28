#!/usr/bin/env python3
"""SVD of one completed finite-difference campaign centre."""
import argparse
import json
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np


# Kept in sync with ranlab.campaign.KPI_SCALES. This script intentionally
# avoids importing the runner stack so it works in the analysis-only venv.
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


def read_lines(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--campaign", type=Path, required=True)
    parser.add_argument("--center-id", type=int, action="append", required=True,
                        help="center to include; repeat to stack complete local Jacobians")
    parser.add_argument("--hscore", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--energy", type=float, default=.95)
    args = parser.parse_args()

    campaign = json.loads((args.campaign / "campaign.json").read_text())
    dimensions = list(campaign["space"])
    rows = read_lines(args.campaign / "jacobians.jsonl")
    matrices = {}
    for center_id in args.center_id:
        entries = [item for item in rows if item.get("center_id") == center_id
                   and item.get("excluded_reason") is None]
        by_metric = {}
        for item in entries:
            value = item.get("normalized_derivative")
            if value is None and item.get("derivative") is not None:
                value = item["derivative"] * item["input_range"] / KPI_SCALES[item["metric"]]
            if isinstance(value, (int, float)) and np.isfinite(value):
                by_metric.setdefault(item["metric"], {})[item["dimension"]] = value
        matrices[center_id] = by_metric
    metrics = sorted(set.intersection(*[
        {name for name, row in by_metric.items() if all(key in row for key in dimensions)}
        for by_metric in matrices.values()
    ]))
    if not metrics:
        raise ValueError("No complete, passed finite-difference KPI rows common to requested centres")
    matrix = np.vstack([np.array([[matrices[center_id][metric][dimension] for dimension in dimensions]
                                 for metric in metrics]) for center_id in args.center_id])
    left, singular, right = np.linalg.svd(matrix, full_matrices=False)
    energy = singular ** 2 / singular.dot(singular)
    d_j = int(np.searchsorted(np.cumsum(energy), args.energy) + 1)
    hscore = json.loads(args.hscore.read_text())
    d_h = int(hscore["temporal_cross_covariance"]["train"]["cer"])
    args.output.mkdir(parents=True, exist_ok=True)
    summary = {"schema_version": 1, "campaign": str(args.campaign), "center_ids": args.center_id,
               "energy_threshold": args.energy, "controls": dimensions, "metrics": metrics,
               "normalized_jacobian": matrix.tolist(), "singular_values": singular.tolist(),
               "cumulative_energy": np.cumsum(energy).tolist(),
               "left_singular_vectors": left.tolist(), "right_singular_vectors": right.tolist(),
               "d_J": d_j, "d_H": d_h,
               "hscore_source": str(args.hscore), "kpi_scales": {name: KPI_SCALES[name] for name in metrics}}
    (args.output / "campaign-dimension-comparison.json").write_text(json.dumps(summary, indent=2) + "\n")
    figure, axes = plt.subplots(1, 2, figsize=(9, 3.8))
    axes[0].bar(["H-Score\n$d_H$", "Jacobian\n$d_J$"], [d_h, d_j], color=["#4c78a8", "#f58518"])
    axes[0].set_ylim(0, max(d_h, d_j) + 1)
    axes[0].set_ylabel("effective dimension (95% energy)")
    axes[0].set_title("Dependence vs. local control")
    axes[1].stem(range(1, len(singular) + 1), singular, basefmt=" ")
    axes[1].set_xlabel("singular mode")
    axes[1].set_ylabel("normalized singular value")
    axes[1].set_title("Campaign Jacobian")
    figure.tight_layout()
    figure.savefig(args.output / "campaign-dimension-comparison.png", dpi=180)


if __name__ == "__main__":
    main()
