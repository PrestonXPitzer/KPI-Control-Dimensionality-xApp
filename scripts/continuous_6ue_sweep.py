#!/usr/bin/env python3
"""Run three continuous six-UE online-control trajectories, then analyze them."""
import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ranlab.campaign import default_config
from ranlab.continuous import epoch_schedule, trajectory_config
from ranlab.runner import run_trial


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--output", type=Path, help="campaign directory (default: artifacts/continuous-...)")
    parser.add_argument("--dry-run", action="store_true", help="materialize configs and schedule without RFsim")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    root = args.output or Path("artifacts") / f"continuous-6ue-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}"
    root.mkdir(parents=True, exist_ok=False)
    config = trajectory_config(default_config())
    schedule = epoch_schedule()
    (root / "schedule.json").write_text(json.dumps(schedule, indent=2) + "\n")
    (root / "config.json").write_text(json.dumps(config, indent=2) + "\n")
    if args.dry_run:
        print(json.dumps({"status": "planned", "artifacts": str(root), "epochs_per_run": len(schedule), "runs": args.runs}, indent=2))
        return 0
    artifacts = []
    for index in range(args.runs):
        result = run_trial(config)
        (root / f"run-{index + 1}.json").write_text(json.dumps(result, indent=2) + "\n")
        if result.get("status") != "passed":
            print(json.dumps({"status": "failed", "run": index + 1, "result": result}, indent=2))
            return 1
        artifacts.append(result["artifacts"])
    command = [sys.executable, str(Path(__file__).with_name("analyze_continuous_sweep.py")),
               *artifacts, "--output", str(root / "analysis")]
    subprocess.run(command, check=True)
    print(json.dumps({"status": "completed", "artifacts": str(root), "runs": args.runs}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
