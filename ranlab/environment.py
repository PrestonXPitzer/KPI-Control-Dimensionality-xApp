"""Python client API for a long-running Ranlab xApp bridge.

The client speaks to the FlexRIC xApp bridge, never to OAI scheduler
internals. The bridge contract is documented in
``docs/online_rl/bridge-protocol.md``. Reset attaches to a runner-started
trial; the runner remains responsible for stopping and starting simulations.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
import socket
import time
import uuid

from .config import read_yaml
from .managed_runner import ManagedTrialRunner
from .observation import ObservationFlattener


ACTION_FIELDS = {
    "dl_max_mcs": (0, 28),
    "ul_max_mcs": (0, 28),
    "dl_harq_round_max": (1, 4),
    "ul_harq_round_max": (1, 4),
    "min_grant_prb": (1, 106),
}


class EnvironmentError(RuntimeError):
    """The live xApp bridge is unavailable or violated its protocol."""


def validate_action(action: dict) -> dict:
    if not isinstance(action, dict) or set(action) != set(ACTION_FIELDS):
        raise ValueError(f"action must contain exactly: {', '.join(ACTION_FIELDS)}")
    result = {}
    for field, (low, high) in ACTION_FIELDS.items():
        value = action[field]
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{field} must be an integer in [{low}, {high}]")
        result[field] = value
    grant = result["min_grant_prb"]
    rest = grant
    for factor in (2, 3, 5):
        while rest % factor == 0:
            rest //= factor
    if rest != 1:
        raise ValueError("min_grant_prb must factor into 2, 3, and 5")
    return result


@dataclass(frozen=True)
class BridgeConfig:
    host: str = "127.0.0.1"
    port: int = 8787
    timeout_s: float = 10.0
    expected_ues: int = 6
    trial_id: str | None = None
    runner_config: Path | None = None


class RanEnvironment:
    """Synchronous reset/observe/step facade over a JSON-lines xApp bridge.

    ``step`` reports the E2 action outcome separately from scheduler-side
    application and returns only an observation whose interval begins after
    the reported effective timestamp.  If the bridge cannot establish that
    boundary, it must set ``timing_confidence`` to ``unknown``; the client does
    not infer slot-level synchronization.
    """

    def __init__(self, bridge: BridgeConfig, *, ue_slots: int = 10,
                 feature_set: str = "full", socket_factory=socket.create_connection,
                 runner_factory=ManagedTrialRunner):
        if not 1 <= bridge.port <= 65535 or bridge.timeout_s <= 0 or bridge.expected_ues < 1:
            raise ValueError("invalid bridge configuration")
        self.bridge = bridge
        self._socket_factory = socket_factory
        self._managed_runner = (runner_factory(bridge.runner_config)
                                if bridge.runner_config is not None else None)
        self._flattener = ObservationFlattener(ue_slots, feature_set)
        self._flatteners = {(ue_slots, feature_set): self._flattener}
        self._closed = False
        self._episode_id = None
        self._trial_id = bridge.trial_id
        self._last_sequence = -1
        self._last_interval_end_ns = None
        self._capabilities = None

    @property
    def manages_runner(self):
        """Whether reset/close also owns the simulation runner process."""
        return self._managed_runner is not None

    @classmethod
    def from_config(cls, config_path):
        config = read_yaml(config_path) or {}
        section = config.get("ranlab", {}).get("bridge", {})
        if not isinstance(section, dict):
            raise ValueError("ranlab.bridge must be a mapping")
        allowed = {"host", "port", "timeout_s", "expected_ues", "trial_id", "runner_config",
                   "ue_slots", "feature_set"}
        unknown = set(section) - allowed
        if unknown:
            raise ValueError(f"unknown ranlab.bridge setting(s): {', '.join(sorted(unknown))}")
        bridge_values = {k: section[k] for k in BridgeConfig.__dataclass_fields__ if k in section}
        if "runner_config" in bridge_values:
            runner_config = Path(bridge_values["runner_config"]).expanduser()
            if not runner_config.is_absolute():
                runner_config = Path(config_path).expanduser().resolve().parent / runner_config
            bridge_values["runner_config"] = runner_config.resolve()
        bridge = BridgeConfig(**bridge_values)
        return cls(bridge, ue_slots=section.get("ue_slots", 10),
                   feature_set=section.get("feature_set", "full"))

    def _rpc(self, message, *, timeout_s=None):
        if self._closed:
            raise EnvironmentError("environment is closed")
        request_id = str(uuid.uuid4())
        request = {"protocol": "ranlab-xapp-bridge", "protocol_version": 1,
                   "request_id": request_id, **message}
        try:
            with self._socket_factory((self.bridge.host, self.bridge.port), self.bridge.timeout_s) as sock:
                sock.settimeout(max(self.bridge.timeout_s, timeout_s or 0))
                stream = sock.makefile("rwb")
                stream.write((json.dumps(request, allow_nan=False) + "\n").encode())
                stream.flush()
                line = stream.readline()
        except (OSError, TimeoutError) as exc:
            raise EnvironmentError(f"xApp bridge {self.bridge.host}:{self.bridge.port} unavailable: {exc}") from exc
        if not line:
            raise EnvironmentError("xApp bridge closed without a response")
        try:
            response = json.loads(line)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise EnvironmentError("xApp bridge returned invalid JSON") from exc
        if response.get("request_id") != request_id:
            raise EnvironmentError("xApp bridge response request_id mismatch")
        if response.get("ok") is not True:
            raise EnvironmentError(response.get("error", "xApp bridge rejected request"))
        return response

    def capabilities(self):
        response = self._rpc({"type": "capabilities"})
        caps = response.get("capabilities")
        if not isinstance(caps, dict):
            raise EnvironmentError("bridge omitted capabilities")
        if caps.get("actions") is not None and not isinstance(caps["actions"], dict):
            raise EnvironmentError("bridge capabilities.actions must be a mapping")
        self._capabilities = caps
        return caps

    def reset(self, seed=None, timeout_s=10.0):
        """Attach to a new runner-started episode; this does not reset OAI/RF state.

        ``timeout_s`` bounds the wait for a first fresh KPM report. A timeout
        may be retried until this client has successfully attached.
        """
        if seed is not None and (type(seed) is not int or seed < 0):
            raise ValueError("seed must be a non-negative integer or None")
        if (isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or
                not math.isfinite(timeout_s) or timeout_s <= 0):
            raise ValueError("timeout_s must be finite and positive")
        request = {"type": "reset", "seed": seed, "timeout_s": float(timeout_s)}
        if self._managed_runner is None:
            response = self._rpc(request, timeout_s=float(timeout_s) + 1)
        else:
            self._managed_runner.start()
            deadline = time.monotonic() + float(timeout_s)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    detail = self._managed_runner.failure_detail()
                    raise EnvironmentError(
                        f"timed out waiting for managed trial bridge; runner log: "
                        f"{self._managed_runner.log_path}\n{detail}")
                request["timeout_s"] = remaining
                try:
                    response = self._rpc(request, timeout_s=remaining + 1)
                    break
                except EnvironmentError as exc:
                    process = self._managed_runner.process
                    if process is None or process.poll() is not None:
                        detail = self._managed_runner.failure_detail()
                        code = None if process is None else process.returncode
                        raise EnvironmentError(
                            f"managed trial runner exited before bridge attach (exit {code}); "
                            f"runner log: {self._managed_runner.log_path}\n{detail}") from exc
                    if " unavailable:" not in str(exc):
                        raise
                    time.sleep(min(1.0, max(0.0, remaining)))
        observation = _validate_observation(response.get("observation"))
        if (self._episode_id is not None and observation["episode_id"] == self._episode_id and
                observation["trial_id"] == self._trial_id):
            raise EnvironmentError("reset returned the same episode and trial; bridge did not restart the simulation")
        self._episode_id = observation["episode_id"]
        self._trial_id = observation["trial_id"]
        self._last_sequence = observation["sequence_id"]
        self._last_interval_end_ns = observation["interval_end_ns"]
        for flattener in self._flatteners.values():
            flattener.reset()
        return observation, response.get("info", {})

    def observe(self, timeout_s=5.0, fresh=True):
        if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or not math.isfinite(timeout_s) or timeout_s <= 0:
            raise ValueError("timeout_s must be finite and positive")
        if type(fresh) is not bool:
            raise ValueError("fresh must be a boolean")
        response = self._rpc({"type": "observe", "timeout_s": float(timeout_s), "fresh": bool(fresh),
                              "after_sequence_id": self._last_sequence}, timeout_s=float(timeout_s) + 1)
        observation = _validate_observation(response.get("observation"))
        self._accept_identity(observation)
        if fresh and observation["sequence_id"] <= self._last_sequence:
            raise EnvironmentError("bridge returned a stale observation")
        if observation["sequence_id"] < self._last_sequence:
            raise EnvironmentError("bridge returned an out-of-order observation")
        self._last_sequence = observation["sequence_id"]
        self._last_interval_end_ns = observation["interval_end_ns"]
        return observation

    def step(self, action, duration_ms=500):
        applied = validate_action(action)
        if type(duration_ms) is not int or duration_ms < 1:
            raise ValueError("duration_ms must be a positive integer")
        caps = self._capabilities if self._capabilities is not None else self.capabilities()
        advertised = caps.get("actions", {})
        for field, value in applied.items():
            capability = advertised.get(field)
            if not isinstance(capability, dict) or capability.get("supported") is not True:
                raise EnvironmentError(f"xApp does not advertise dynamic control {field}")
            low, high = capability.get("min"), capability.get("max")
            if type(low) is not int or type(high) is not int or not low <= value <= high:
                raise EnvironmentError(f"{field} is outside the xApp-advertised bounds")
            if capability.get("scope") != "cell" or capability.get("dynamic") is not True:
                raise EnvironmentError(f"{field} is not advertised as a dynamic cell control")
        response = self._rpc({"type": "step", "action": applied, "duration_ms": duration_ms,
                              "after_sequence_id": self._last_sequence},
                             timeout_s=duration_ms / 1000 + self.bridge.timeout_s)
        observation = _validate_observation(response.get("observation"))
        self._accept_identity(observation)
        if observation["sequence_id"] <= self._last_sequence:
            raise EnvironmentError("step did not return a fresh observation")
        info = response.get("info")
        if not isinstance(info, dict):
            raise EnvironmentError("step response omitted timing/action info")
        if info.get("requested_action") != applied:
            raise EnvironmentError("bridge action correlation mismatch")
        if info.get("action_status") not in ("applied", "accepted_unconfirmed", "rejected", "failed", "unknown"):
            raise EnvironmentError("bridge returned invalid action_status")
        required_info = {"request_id", "applied_action", "e2_acknowledged", "scheduler_application_confirmed",
                         "decision_timestamp_ns", "effective_timestamp_ns", "observation_start_ns",
                         "observation_end_ns", "observation_age_ms", "missing_metrics",
                         "disconnected_ues", "joined_ues", "episode_status", "timing_confidence"}
        if not required_info <= set(info):
            raise EnvironmentError("step response omitted lifecycle/timing fields")
        if info["request_id"] != response["request_id"]:
            raise EnvironmentError("bridge action request_id mismatch")
        if (info["observation_start_ns"] != observation["interval_start_ns"] or
                info["observation_end_ns"] != observation["interval_end_ns"]):
            raise EnvironmentError("step timing metadata does not match observation")
        if self._last_interval_end_ns is not None and observation["interval_start_ns"] < self._last_interval_end_ns:
            raise EnvironmentError("step observation overlaps the previous observation")
        if info["action_status"] == "applied":
            if (info["e2_acknowledged"] is not True or
                    info["scheduler_application_confirmed"] is not True or
                    info["request_id"] != response["request_id"] or
                    info["applied_action"] != applied or
                    type(info["effective_timestamp_ns"]) is not int):
                raise EnvironmentError("applied status requires E2 acknowledgement and exact scheduler readback")
            if observation["interval_start_ns"] < info["effective_timestamp_ns"]:
                raise EnvironmentError("returned observation overlaps the action-effective boundary")
        self._last_sequence = observation["sequence_id"]
        self._last_interval_end_ns = observation["interval_end_ns"]
        return observation, info

    def iter_observations(self, timeout_s=5.0, stop_event=None):
        """Yield fresh reports until ``stop_event`` is set or the bridge errors."""
        while stop_event is None or not stop_event.is_set():
            yield self.observe(timeout_s=timeout_s, fresh=True)

    def flatten_observation(self, obs, feature_set=None, ue_slots=None):
        slots = self._flattener.ue_slots if ue_slots is None else ue_slots
        features = self._flattener.feature_set if feature_set is None else feature_set
        key = (slots, features)
        if key not in self._flatteners:
            self._flatteners[key] = ObservationFlattener(slots, features)
        return self._flatteners[key].flatten(obs)

    def _accept_identity(self, obs):
        if self._episode_id is not None and obs["episode_id"] != self._episode_id:
            raise EnvironmentError("observation episode_id changed; call reset")
        if self._trial_id is not None and obs["trial_id"] != self._trial_id:
            raise EnvironmentError("observation trial_id changed unexpectedly")

    def close(self):
        if not self._closed:
            try:
                self._rpc({"type": "close"})
            except EnvironmentError:
                # The protocol uses one connection per request, so there is
                # no persistent client session to release when the bridge is
                # already gone. Do not mask the original controller error.
                pass
            finally:
                self._closed = True
                if self._managed_runner is not None:
                    try:
                        self._managed_runner.stop()
                    except RuntimeError as exc:
                        raise EnvironmentError(str(exc)) from exc

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()


def _validate_observation(obs):
    if not isinstance(obs, dict):
        raise EnvironmentError("bridge omitted observation")
    required = {"schema_version", "episode_id", "trial_id", "sequence_id",
                "timestamp_ns", "interval_start_ns", "interval_end_ns",
                "cell", "ues", "ue_events", "channel_state", "traffic_state", "validity"}
    if not required <= set(obs) or obs["schema_version"] != 1:
        raise EnvironmentError("observation does not satisfy online schema version 1")
    for key in ("sequence_id", "timestamp_ns", "interval_start_ns", "interval_end_ns"):
        if type(obs[key]) is not int or obs[key] < 0:
            raise EnvironmentError(f"observation.{key} must be a non-negative integer")
    if obs["interval_end_ns"] < obs["interval_start_ns"]:
        raise EnvironmentError("observation interval is reversed")
    if obs["timestamp_ns"] < obs["interval_end_ns"]:
        raise EnvironmentError("observation timestamp precedes its interval end")
    if not isinstance(obs["ues"], list) or not isinstance(obs["cell"], dict):
        raise EnvironmentError("observation cell/ues have invalid types")
    if not all(isinstance(obs[key], dict) for key in ("channel_state", "traffic_state")):
        raise EnvironmentError("observation channel/traffic state must be mappings")
    if not all(isinstance(obs[key], str) and obs[key] for key in ("episode_id", "trial_id")):
        raise EnvironmentError("observation episode/trial IDs must be nonempty strings")
    identities = set()
    for ue in obs["ues"]:
        ue_identity = ue.get("ue") if isinstance(ue, dict) else None
        identity = ue_identity.get("logical_id") if isinstance(ue_identity, dict) else None
        if not isinstance(identity, str) or not identity:
            raise EnvironmentError("each UE record needs an episode-stable logical_id")
        if identity in identities:
            raise EnvironmentError("observation contains duplicate UE identities")
        identities.add(identity)
    if not isinstance(obs["ue_events"], list):
        raise EnvironmentError("observation.ue_events must be a list")
    for event in obs["ue_events"]:
        if (not isinstance(event, dict) or event.get("type") not in {"joined", "departed", "reattached"} or
                not all(isinstance(event.get(key), str) and event[key]
                        for key in ("logical_id", "e2_ue_id")) or
                type(event.get("attachment_generation")) is not int or
                type(event.get("timestamp_ns")) is not int):
            raise EnvironmentError("each UE lifecycle event must identify its type, UE, generation, and time")
    if not isinstance(obs["validity"], dict):
        raise EnvironmentError("observation.validity must be a mapping")
    return obs

