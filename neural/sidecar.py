#!/usr/bin/env python3
"""TCP JSON-lines inference sidecar for the Ranlab E2 control xApp."""
from __future__ import annotations

import argparse
import json
import socketserver
from pathlib import Path
import uuid

try:  # support both `python neural/sidecar.py` and package-based tests
    from .train_controller import FEATURES, TARGETS, project_action
except ImportError:
    from train_controller import FEATURES, TARGETS, project_action


def load_controller(path: str | Path):
    try:
        import torch
        from torch import nn
    except ImportError as exc:
        raise RuntimeError("The model sidecar requires PyTorch; install neural/requirements.txt") from exc
    checkpoint = torch.load(path, map_location="cpu", weights_only=False)
    meta = checkpoint["metadata"]
    if tuple(meta.get("features", ())) != FEATURES or tuple(meta.get("targets", ())) != TARGETS:
        raise ValueError("model feature/target schema is incompatible with this sidecar")
    layers = meta["architecture"]
    model = nn.Sequential(nn.Linear(layers[0], layers[1]), nn.ReLU(),
                          nn.Linear(layers[1], layers[2]), nn.ReLU(),
                          nn.Linear(layers[2], layers[3]))
    model.load_state_dict(checkpoint["state_dict"])
    model.eval()
    return torch, model, meta


def infer(payload: dict, runtime) -> dict:
    torch, model, metadata = runtime
    vector = validate_payload(payload)
    norm = metadata["normalization"]
    scaled = [(value - mean) / std for value, mean, std in zip(vector, norm["mean"], norm["std"])]
    with torch.no_grad():
        prediction = model(torch.tensor([scaled], dtype=torch.float32))[0].tolist()
    proposed = [prediction[i] * norm["target_scales"][i] for i in range(len(TARGETS))]
    action = project_action(proposed, metadata["candidate_actions"])
    return {"request_id": payload.get("request_id") or str(uuid.uuid4()),
            "model_version": metadata["model_version"],
            "input_timestamp": payload.get("timestamp"),
            "proposed": {key: proposed[i] for i, key in enumerate(TARGETS)},
            "action": action}


def validate_payload(payload: dict) -> list[float]:
    import math
    values = payload.get("features") if isinstance(payload, dict) else None
    if not isinstance(values, dict) or any(key not in values for key in FEATURES):
        raise ValueError("features must include the complete ordered model feature set")
    try:
        vector = [float(values[key]) for key in FEATURES]
    except (TypeError, ValueError) as exc:
        raise ValueError("feature values must be numeric") from exc
    if not all(math.isfinite(value) for value in vector):
        raise ValueError("feature values must be finite")
    return vector


class _Handler(socketserver.StreamRequestHandler):
    def handle(self):
        for line in self.rfile:
            try:
                payload = json.loads(line)
                result = infer(payload, self.server.runtime)
                print("RANLAB_NEURAL_INFERENCE " + json.dumps(result, separators=(",", ":")), flush=True)
                response = {"ok": True, **result}
            except Exception as exc:  # protocol errors are returned to caller; server remains healthy
                response = {"ok": False, "error": str(exc),
                            "request_id": locals().get("payload", {}).get("request_id")}
            self.wfile.write((json.dumps(response, separators=(",", ":")) + "\n").encode())


class ThreadingServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def serve(model: str | Path, host: str = "0.0.0.0", port: int = 8765):
    server = ThreadingServer((host, port), _Handler)
    server.runtime = load_controller(model)
    print(f"RANLAB_NEURAL_READY model={server.runtime[2]['model_version']} address={host}:{port}", flush=True)
    server.serve_forever()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    serve(args.model, args.host, args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
