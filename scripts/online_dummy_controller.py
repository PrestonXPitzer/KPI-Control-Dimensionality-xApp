#!/usr/bin/env python3
"""Example external policy that exercises RanEnvironment against a live bridge."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ranlab.environment import EnvironmentError, RanEnvironment
from ranlab.online_log import OnlineLog


def scripted_action(capabilities: dict, step_index: int) -> dict:
    """Alternate two bounded cell-wide snapshots without fitting a policy."""
    actions = capabilities.get("actions", {})
    values = {"dl_max_mcs": (20, 4)[step_index % 2], "ul_max_mcs": 20,
              "dl_harq_round_max": 3, "ul_harq_round_max": 3,
              "min_grant_prb": 5}
    for name, value in values.items():
        descriptor = actions.get(name)
        if (not isinstance(descriptor, dict) or descriptor.get("supported") is not True or
                descriptor.get("scope") != "cell" or descriptor.get("dynamic") is not True):
            raise EnvironmentError(f"example needs dynamic cell capability for {name}")
        if not descriptor.get("min", value) <= value <= descriptor.get("max", value):
            raise EnvironmentError(f"scripted value for {name} is outside advertised bounds")
    return values


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="docs/online_rl/online-controller.yaml",
                        help="YAML containing ranlab.bridge host/port settings")
    parser.add_argument("--steps", type=int, default=5)
    parser.add_argument("--duration-ms", type=int, default=500)
    parser.add_argument("--output", type=Path, default=Path("artifacts/online-dummy-controller"))
    args = parser.parse_args()
    if args.steps < 1 or args.duration_ms < 1:
        parser.error("--steps and --duration-ms must be positive")

    args.output.mkdir(parents=True, exist_ok=True)
    with RanEnvironment.from_config(args.config) as env, OnlineLog(args.output) as log:
        capabilities = env.capabilities()
        observation, reset_info = env.reset()
        log.record_observation(observation)
        print(json.dumps({"event": "reset", "observation": observation,
                          "info": reset_info}, separators=(",", ":")), flush=True)
        for index in range(args.steps):
            action = scripted_action(capabilities, index)
            observation, info = env.step(action, duration_ms=args.duration_ms)
            log.record_action(info, episode_id=observation["episode_id"],
                              trial_id=observation["trial_id"])
            log.record_observation(observation)
            print(json.dumps({"event": "step", "index": index, "observation": observation,
                              "info": info}, separators=(",", ":")), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
