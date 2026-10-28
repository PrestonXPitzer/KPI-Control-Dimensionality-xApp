#!/usr/bin/env python3
"""Run the fixed-seed Latin-hypercube sensitivity campaign."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ranlab.campaign import run_campaign


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-center", type=int, default=0,
                        help="first zero-based LHS center to run (default: 0)")
    parser.add_argument("--end-center", type=int,
                        help="last zero-based LHS center to run (default: final center)")
    parser.add_argument("--resume", type=Path,
                        help="reuse an existing multi-experiment artifact directory; cached samples are not rerun")
    args = parser.parse_args()
    try:
        result = run_campaign(start_center=args.start_center, end_center=args.end_center,
                              resume=args.resume)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
