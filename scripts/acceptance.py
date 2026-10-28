#!/usr/bin/env python3
"""Run real trials; stop at first failure and retain the full evidence."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ranlab import run_trial
from ranlab.config import ROOT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trials", nargs="+", choices=("baseline", "mcs-cap", "scheduler", "harq"),
                        default=["baseline", "mcs-cap", "scheduler", "harq", "baseline"])
    args = parser.parse_args()
    results = []
    for name in args.trials:
        print(f"Running {name}...", flush=True)
        result = run_trial(ROOT / "examples" / f"{name}.yaml")
        results.append({"example": name, **result})
        print(json.dumps(result, indent=2), flush=True)
        (ROOT / "artifacts/acceptance.json").write_text(json.dumps(results, indent=2) + "\n")
        if result["status"] != "passed":
            return 1
    print("All requested trials passed.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
