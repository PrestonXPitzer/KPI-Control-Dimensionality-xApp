#!/usr/bin/env python3
"""Create an IEEE-style Jacobian versus H-Score singular-spectrum figure."""

import argparse
import json
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np


def effective_dimension(values, threshold):
    energy = values ** 2
    return int(np.searchsorted(np.cumsum(energy) / energy.sum(), threshold) + 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jacobian", type=Path, required=True,
                        help="campaign-dimension-comparison.json")
    parser.add_argument("--hscore", type=Path, required=True,
                        help="CER/H-Score JSON artifact")
    parser.add_argument("--output", type=Path, required=True,
                        help="output path without extension")
    parser.add_argument("--threshold", type=float, default=0.95)
    args = parser.parse_args()

    jacobian = json.loads(args.jacobian.read_text())
    hscore = json.loads(args.hscore.read_text())
    j_values = np.asarray(jacobian["singular_values"], dtype=float)
    h_values = np.asarray(
        hscore["temporal_cross_covariance"]["train"]["singular_values"], dtype=float)
    # Retain numerical modes only; the H-Score decomposition includes exact zeros.
    h_values = h_values[h_values > h_values[0] * 1e-12]
    d_j = effective_dimension(j_values, args.threshold)
    d_h = effective_dimension(h_values, args.threshold)

    plt.rcParams.update({
        "font.family": "serif", "font.serif": ["Times New Roman", "Times", "DejaVu Serif"],
        "font.size": 8, "axes.labelsize": 8, "axes.titlesize": 8,
        "legend.fontsize": 7, "xtick.labelsize": 7, "ytick.labelsize": 7,
        "axes.linewidth": 0.6, "lines.linewidth": 1.1, "pdf.fonttype": 42,
        "ps.fonttype": 42,
    })
    colors = {"jacobian": "#0072BD", "hscore": "#D95319"}
    mode_j = np.arange(1, len(j_values) + 1)
    mode_h = np.arange(1, len(h_values) + 1)
    e_j = np.cumsum(j_values ** 2) / np.sum(j_values ** 2)
    e_h = np.cumsum(h_values ** 2) / np.sum(h_values ** 2)

    fig, axes = plt.subplots(1, 2, figsize=(7.16, 2.45), constrained_layout=True)
    ax = axes[0]
    ax.semilogy(mode_j, j_values / j_values[0], "o-", color=colors["jacobian"],
                markersize=3.5, label="Finite-difference Jacobian")
    ax.semilogy(mode_h, h_values / h_values[0], "s--", color=colors["hscore"],
                markersize=3.2, markerfacecolor="white", label="H-Score cross-covariance")
    ax.set_xlabel("Mode index")
    ax.set_ylabel(r"Normalized singular value, $\sigma_k/\sigma_1$")
    ax.set_title("(a) Singular-value spectrum", loc="left", fontweight="bold")
    ax.set_xlim(0.7, max(len(j_values), len(h_values)) + .3)
    ax.grid(True, which="both", color="0.88", linewidth=.45)
    ax.legend(frameon=False, loc="upper right", handlelength=1.8)

    ax = axes[1]
    ax.plot(mode_j, e_j, "o-", color=colors["jacobian"], markersize=3.5,
            label="Finite-difference Jacobian")
    ax.plot(mode_h, e_h, "s--", color=colors["hscore"], markersize=3.2,
            markerfacecolor="white", label="H-Score cross-covariance")
    ax.axhline(args.threshold, color="0.25", linewidth=.8, linestyle=":")
    ax.axvline(d_j, color=colors["jacobian"], linewidth=.8, linestyle=":")
    ax.axvline(d_h, color=colors["hscore"], linewidth=.8, linestyle=":")
    ax.annotate(rf"$d_J={d_j}$", (d_j, args.threshold), xytext=(3, -14),
                textcoords="offset points", color=colors["jacobian"])
    ax.annotate(rf"$d_H={d_h}$", (d_h, args.threshold), xytext=(3, 4),
                textcoords="offset points", color=colors["hscore"])
    ax.set_xlabel("Mode index")
    ax.set_ylabel("Cumulative squared-singular-value energy")
    ax.set_title("(b) Effective dimension at 95% energy", loc="left", fontweight="bold")
    ax.set_xlim(0.7, max(len(j_values), len(h_values)) + .3)
    ax.set_ylim(0, 1.04)
    ax.grid(True, color="0.88", linewidth=.45)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(args.output.with_suffix(".pdf"), bbox_inches="tight")
    fig.savefig(args.output.with_suffix(".png"), dpi=600, bbox_inches="tight")
    (args.output.with_suffix(".json")).write_text(json.dumps({
        "jacobian_source": str(args.jacobian), "hscore_source": str(args.hscore),
        "spectrum": "H-Score temporal cross-covariance (train)",
        "normalization": "each spectrum divided by its leading singular value",
        "energy": "squared singular values normalized to unit sum",
        "threshold": args.threshold, "d_J": d_j, "d_H": d_h,
    }, indent=2) + "\n")


if __name__ == "__main__":
    main()
