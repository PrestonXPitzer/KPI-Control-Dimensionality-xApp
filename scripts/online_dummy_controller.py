#!/usr/bin/env python3
"""Exercise the Python-to-xApp transport using a fixed scripted action.

This is transport validation only: it contains no model, learning rule, or
research reward. It requires a compatible bridge as described in
docs/online_rl/bridge-protocol.md.
"""
import argparse
import json
from pathlib import Path
import time

from ranlab import RanEnvironment


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="docs/online_rl/online-controller.yaml")
    parser.add_argument("--steps", type=int, default=5)
    parser.add_argument("--duration-ms", type=int, default=500)
    parser.add_argument("--output", default="artifacts/online-dummy-controller.jsonl")
    args = parser.parse_args()
    if args.steps < 1:
        parser.error("--steps must be positive")
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    action = {"dl_max_mcs": 14, "ul_max_mcs": 14,
              "dl_harq_round_max": 3, "ul_harq_round_max": 3,
              "min_grant_prb": 5}
    with RanEnvironment.from_config(args.config) as env, output.open("w") as stream:
        capabilities = env.capabilities()
        observation, reset_info = env.reset(seed=42)
        stream.write(json.dumps({"type": "reset", "observation": observation,
                                 "info": reset_info, "capabilities": capabilities}) + "\n")
        for index in range(args.steps):
            observation, info = env.step(action, duration_ms=args.duration_ms)
            stream.write(json.dumps({"type": "step", "index": index,
                                     "observation": observation, "info": info}) + "\n")
            stream.flush()
            time.sleep(0.01)
    print(json.dumps({"status": "complete", "steps": args.steps, "output": str(output)}))


if __name__ == "__main__":
    main()
