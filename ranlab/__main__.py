import argparse
import json
import sys
from .config import load_config
from .doctor import doctor
from .runner import TrialError, down, replay_trial, run_trial
from .dataset import build_dataset_report


def main():
    parser = argparse.ArgumentParser(description="OAI RFsimulator experiment harness")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor", help="Check the local host runtime")
    commands.add_parser("down", help="Clean up only the active ranlab deployment")
    dataset = commands.add_parser("dataset", help="Export temporal UE KPI observations from passed trials")
    dataset.add_argument("trials", nargs="+", help="Trial artifact directories")
    dataset.add_argument("--output", required=True)
    replay = commands.add_parser("replay", help="Repeat a recorded trial from its verified config")
    replay.add_argument("trial", help="Source trial artifact directory")
    for name in ("validate", "run"):
        command = commands.add_parser(name)
        command.add_argument("--config", required=True)
    args = parser.parse_args()
    try:
        if args.command == "dataset":
            report = build_dataset_report(args.trials, args.output)
            result = {"status": "written", "output": args.output, "rows": len(report["rows"]),
                      "skipped": report["skipped"]}
            code = 0
        elif args.command == "replay":
            result = replay_trial(args.trial)
            code = 0 if result["status"] == "passed" else 1
        elif args.command == "doctor":
            result = doctor()
            code = 0 if result["ok"] else 1
        elif args.command == "validate":
            result = {"status": "valid", "config": load_config(args.config), "note": "Static validation does not prove radio-profile connectivity"}
            code = 0
        elif args.command == "run":
            result = run_trial(args.config)
            code = 0 if result["status"] == "passed" else 1
        else:
            result = down()
            code = 0
    except (ValueError, OSError, TrialError) as exc:
        result, code = {"status": "failed", "error": str(exc)}, 1
    print(json.dumps(result, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
