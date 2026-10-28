#!/usr/bin/env python3
"""Compare a passed-trial local SNR Jacobian with the saved H-Score dimension."""
import argparse
import json
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np


# These are fixed analysis scales, not trial-dependent standard deviations.
KPI_SCALES = {
    "dl_mcs": 16.0,
    "dl_bler": 0.10,
    "dl_mac_goodput_mbps": 10.0,
    "ul_pusch_snr_db": 20.0,
}


def records(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def value(record, path):
    current = record
    for key in path:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current if isinstance(current, (int, float)) and np.isfinite(current) else None


def segment_kpis(ue_records, start, end):
    selected = [record for record in ue_records
                if isinstance(record.get("phase_time_s"), (int, float))
                and start <= record["phase_time_s"] < end]
    paths = {
        "dl_mcs": ("dl", "mcs"),
        "dl_bler": ("dl", "bler"),
        "dl_mac_goodput_mbps": ("mac_goodput_mbps", "dl"),
        "ul_pusch_snr_db": ("radio_measurements", "pusch_snr_db"),
    }
    result = {}
    for name, path in paths.items():
        values = [value(record, path) for record in selected]
        values = [item for item in values if item is not None]
        if not values:
            raise ValueError(f"No {name} observations in SNR segment [{start}, {end})")
        result[name] = float(np.median(values))
    return result, len(selected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trial", type=Path, required=True, help="Passed SNR-ramp trial artifact")
    parser.add_argument("--hscore", type=Path, required=True, help="CER/H-Score JSON artifact")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--energy", type=float, default=.95)
    args = parser.parse_args()

    result = json.loads((args.trial / "result.json").read_text())
    if result.get("status") != "passed":
        raise ValueError("--trial must be a passed trial")
    events = [event for event in records(args.trial / "channel-events.jsonl")
              if event.get("phase") == "dl_measurement" and "snr_db" in event.get("effective_channel", {})]
    events.sort(key=lambda event: event["actual_phase_time_s"])
    if len(events) < 3:
        raise ValueError("Need at least three acknowledged DL SNR epochs")
    # The ramp is intentionally ordered -38, -40, -41 dB. Its outer states
    # form the finite-difference stencil; the middle state is retained as
    # provenance, not used to manufacture a second control direction.
    low, middle, high = sorted(events, key=lambda event: event["effective_channel"]["snr_db"])
    phase_end = max(record["phase_time_s"] for record in records(args.trial / "ue-kpis.jsonl")
                    if record.get("phase") == "dl_measurement" and record.get("phase_time_s") is not None) + 1
    by_snr = {}
    for index, event in enumerate(events):
        start = event["actual_phase_time_s"]
        end = events[index + 1]["actual_phase_time_s"] if index + 1 < len(events) else phase_end
        by_snr[event["effective_channel"]["snr_db"]] = segment_kpis(
            [record for record in records(args.trial / "ue-kpis.jsonl") if record.get("phase") == "dl_measurement"], start, end)

    x0, x1 = low["effective_channel"]["snr_db"], high["effective_channel"]["snr_db"]
    control_range = float(x1 - x0)
    names = list(KPI_SCALES)
    raw = np.array([(by_snr[x1][0][name] - by_snr[x0][0][name]) / control_range for name in names])
    normalized = raw * control_range / np.array([KPI_SCALES[name] for name in names])
    _, singular, right = np.linalg.svd(normalized.reshape(-1, 1), full_matrices=False)
    energy = singular ** 2 / np.sum(singular ** 2)
    d_j = int(np.searchsorted(np.cumsum(energy), args.energy) + 1)

    hscore = json.loads(args.hscore.read_text())
    d_h = int(hscore["temporal_cross_covariance"]["train"]["cer"])
    args.output.mkdir(parents=True, exist_ok=True)
    summary = {
        "schema_version": 1,
        "trial": str(args.trial),
        "trial_id": result.get("trial_id"),
        "method": "central finite difference across controller-acknowledged outer DL SNR epochs",
        "scope": "SNR-only local control dimension; not a substitute for a complete multi-control campaign",
        "energy_threshold": args.energy,
        "control": {"name": "channel.profile.effective_channel.snr_db", "range_db": control_range,
                    "lower_db": x0, "middle_db": middle["effective_channel"]["snr_db"], "upper_db": x1,
                    "right_singular_vectors": right.tolist()},
        "kpi_scales": KPI_SCALES,
        "segments": {str(snr): {"kpis": values, "ue_observations": count}
                     for snr, (values, count) in by_snr.items()},
        "jacobian": {"rows": names, "raw_derivative_per_db": raw.tolist(),
                     "normalized": normalized.tolist()},
        "singular_values": singular.tolist(), "cumulative_energy": np.cumsum(energy).tolist(),
        "d_J": d_j,
        "d_H": d_h,
        "hscore_source": str(args.hscore),
    }
    (args.output / "dimension-comparison.json").write_text(json.dumps(summary, indent=2) + "\n")

    figure, axes = plt.subplots(1, 2, figsize=(9, 3.8))
    axes[0].bar(["H-Score\n$d_H$", "SNR Jacobian\n$d_J$"], [d_h, d_j], color=["#4c78a8", "#f58518"])
    axes[0].set_ylabel("effective dimension (95% energy)")
    axes[0].set_ylim(0, max(d_h, d_j) + 1)
    axes[0].set_title("Dependence vs. local control")
    axes[1].stem(range(1, len(singular) + 1), singular, basefmt=" ")
    axes[1].set_xlabel("singular mode")
    axes[1].set_ylabel("normalized singular value")
    axes[1].set_title("SNR-only normalized Jacobian")
    figure.suptitle(f"Passed trial {result.get('trial_id')}: $d_H={d_h}$, $d_J={d_j}$", fontsize=11)
    figure.tight_layout()
    figure.savefig(args.output / "dimension-comparison.png", dpi=180)


if __name__ == "__main__":
    main()
