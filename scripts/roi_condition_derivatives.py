#!/usr/bin/env python3
"""Compute local KPI derivatives for a recorded ROI center under signal conditions."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ranlab.roi_followup import read_conditions, run_followup


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("campaign", type=Path, help="multi-experiment artifact directory")
    parser.add_argument("--center-id", type=int, required=True, help="recorded ROI center ID")
    parser.add_argument("--parameter", default="channel.snr_db", help="numeric config path to differentiate")
    parser.add_argument("--step", type=float, default=.25, help="central-difference half-step (default: 0.25)")
    parser.add_argument("--conditions", type=Path, help="JSON conditions file; defaults to the recorded signal condition")
    parser.add_argument("--repeats", type=int, default=1, help="trials per side and condition (default: 1)")
    parser.add_argument("--artifacts", type=Path, help="output directory (default: inside campaign artifacts)")
    args = parser.parse_args()
    try:
        result = run_followup(args.campaign, args.center_id, parameter=args.parameter, step=args.step,
                              conditions=read_conditions(args.conditions), repeats=args.repeats,
                              artifacts=args.artifacts)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
