#!/usr/bin/env python3
"""TCP JSON-lines inference sidecar for the Ranlab E2 control xApp."""
from __future__ import annotations

import argparse
import json
import socketserver
from pathlib import Path
import uuid

try:
    from .online_bridge import OnlineBridge
except ImportError:
    from online_bridge import OnlineBridge


def _model_helpers():
    """Load neural-only code on demand so bridge deployments stay minimal."""
    try:  # support both `python neural/sidecar.py` and package-based tests
        from .train_controller import FEATURES, TARGETS, project_action
    except ImportError:
        from train_controller import FEATURES, TARGETS, project_action
    return FEATURES, TARGETS, project_action


def load_controller(path: str | Path):
    features, targets, _ = _model_helpers()
    try:
        import torch
        from torch import nn
    except ImportError as exc:
        raise RuntimeError("The model sidecar requires PyTorch; install neural/requirements.txt") from exc
    checkpoint = torch.load(path, map_location="cpu", weights_only=False)
    meta = checkpoint["metadata"]
    if tuple(meta.get("features", ())) != features or tuple(meta.get("targets", ())) != targets:
        raise ValueError("model feature/target schema is incompatible with this sidecar")
    layers = meta["architecture"]
    model = nn.Sequential(nn.Linear(layers[0], layers[1]), nn.ReLU(),
                          nn.Linear(layers[1], layers[2]), nn.ReLU(),
                          nn.Linear(layers[2], layers[3]))
    model.load_state_dict(checkpoint["state_dict"])
    model.eval()
    return torch, model, meta


def infer(payload: dict, runtime) -> dict:
    features, targets, project_action = _model_helpers()
    torch, model, metadata = runtime
    vector = validate_payload(payload)
    norm = metadata["normalization"]
    scaled = [(value - mean) / std for value, mean, std in zip(vector, norm["mean"], norm["std"])]
    with torch.no_grad():
        prediction = model(torch.tensor([scaled], dtype=torch.float32))[0].tolist()
    proposed = [prediction[i] * norm["target_scales"][i] for i in range(len(targets))]
    action = project_action(proposed, metadata["candidate_actions"])
    return {"request_id": payload.get("request_id") or str(uuid.uuid4()),
            "model_version": metadata["model_version"],
            "input_timestamp": payload.get("timestamp"),
            "proposed": {key: proposed[i] for i, key in enumerate(targets)},
            "action": action}


def validate_payload(payload: dict) -> list[float]:
    import math
    features, _, _ = _model_helpers()
    values = payload.get("features") if isinstance(payload, dict) else None
    if not isinstance(values, dict) or any(key not in values for key in features):
        raise ValueError("features must include the complete ordered model feature set")
    try:
        vector = [float(values[key]) for key in features]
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
                if self.server.bridge is not None:
                    kind = payload.get("type")
                    if kind == "ran_report":
                        result = self.server.bridge.publish_report(payload)
                    elif kind == "ran_action_result":
                        self.server.bridge.complete_action(payload)
                        result = {"accepted": True}
                    else:
                        if (payload.get("protocol") != "ranlab-xapp-bridge" or
                                payload.get("protocol_version") != 1 or
                                not isinstance(payload.get("request_id"), str)):
                            raise ValueError("invalid Ranlab bridge envelope")
                        result = self.server.bridge.dispatch(payload)
                    response = {"ok": True, **result}
                else:
                    result = infer(payload, self.server.runtime)
                    print("RANLAB_NEURAL_INFERENCE " + json.dumps(result, separators=(",", ":")), flush=True)
                    response = {"ok": True, **result}
                response.setdefault("request_id", payload.get("request_id"))
            except Exception as exc:  # protocol errors are returned to caller; server remains healthy
                response = {"ok": False, "error": str(exc),
                            "request_id": locals().get("payload", {}).get("request_id")}
            self.wfile.write((json.dumps(response, separators=(",", ":")) + "\n").encode())


class ThreadingServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def serve(model: str | Path | None = None, host: str = "0.0.0.0", port: int = 8765,
          *, bridge_trial_id: str | None = None, expected_ues: int = 6):
    server = ThreadingServer((host, port), _Handler)
    if model is None and bridge_trial_id is None:
        raise ValueError("model or bridge_trial_id is required")
    server.runtime = load_controller(model) if model is not None else None
    server.bridge = (OnlineBridge(bridge_trial_id, expected_ues)
                     if bridge_trial_id is not None else None)
    mode = "bridge" if server.bridge is not None else f"model={server.runtime[2]['model_version']}"
    print(f"RANLAB_NEURAL_READY mode={mode} address={host}:{port}", flush=True)
    server.serve_forever()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--model", type=Path)
    mode.add_argument("--bridge", action="store_true")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--trial-id")
    parser.add_argument("--expected-ues", type=int, default=6)
    args = parser.parse_args()
    if args.bridge and not args.trial_id:
        parser.error("--bridge requires --trial-id")
    serve(args.model, args.host, args.port,
          bridge_trial_id=args.trial_id if args.bridge else None,
          expected_ues=args.expected_ues)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
