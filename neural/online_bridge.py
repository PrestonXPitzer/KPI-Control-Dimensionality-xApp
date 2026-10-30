"""Bounded request broker shared by the Ranlab sidecar and FlexRIC xApp."""
from __future__ import annotations

import math
import threading
import time
import uuid

try:
    from ranlab.identity import UEIdentityTracker
except ImportError:  # container mounts this module beside online_bridge.py
    from identity import UEIdentityTracker


ACTION_BOUNDS = {
    "dl_max_mcs": (0, 28), "ul_max_mcs": (0, 28),
    "dl_harq_round_max": (1, 4), "ul_harq_round_max": (1, 4),
    "min_grant_prb": (1, 106),
}


def validate_bridge_action(action):
    if not isinstance(action, dict) or set(action) != set(ACTION_BOUNDS):
        raise ValueError("action must contain exactly the five supported cell controls")
    for name, (low, high) in ACTION_BOUNDS.items():
        value = action[name]
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{name} must be an integer in [{low}, {high}]")
    grant = action["min_grant_prb"]
    remainder = grant
    for factor in (2, 3, 5):
        while remainder % factor == 0:
            remainder //= factor
    if remainder != 1:
        raise ValueError("min_grant_prb must factor into 2, 3, and 5")
    return dict(action)


class OnlineBridge:
    """Coordinate external API calls with xApp KPM reports and E2 receipts.

    The xApp calls :meth:`publish_report` from its KPM worker and then applies
    any returned action through E2. It must call :meth:`complete_action` with
    the scheduler outcome. External clients use :meth:`dispatch`. Queue size
    is one by design: a controller cannot pile stale actions behind a slow RAN.
    """

    def __init__(self, trial_id, expected_ues, *, report_period_ms=1000):
        if not isinstance(trial_id, str) or not trial_id:
            raise ValueError("trial_id must be a nonempty string")
        if type(expected_ues) is not int or expected_ues < 1:
            raise ValueError("expected_ues must be positive")
        if type(report_period_ms) is not int or report_period_ms < 1:
            raise ValueError("report_period_ms must be positive")
        self.trial_id = trial_id
        self.expected_ues = expected_ues
        self.report_period_ns = report_period_ms * 1_000_000
        self.episode_id = str(uuid.uuid4())
        self._condition = threading.Condition()
        self._sequence = 0
        self._last_report_ns = None
        self._observation = None
        self._pending = None
        self._reset_attached = False
        self._identity_tracker = UEIdentityTracker()
        self._active_identity_sources = set()
        self._missing_report_counts = {}
        self._ue_event_history = []

    @property
    def capabilities(self):
        return {
            "protocol_version": 1, "control_transport": "e2",
            "observation_transport": "e2_kpm",
            "reset_scope": "attach_new_trial",
            "actions": {name: {"supported": True, "min": bounds[0], "max": bounds[1],
                                "unit": "index" if "mcs" in name else
                                        ("prb" if name == "min_grant_prb" else "rounds"),
                                "scope": "cell", "dynamic": True,
                                "expected_latency_ms": self.report_period_ns // 1_000_000}
                        for name, bounds in ACTION_BOUNDS.items()},
        }

    def publish_report(self, payload):
        """Accept one decoded KPM snapshot and return an optional pending action."""
        if not isinstance(payload, dict):
            raise ValueError("xApp report must be a mapping")
        required = {"cell", "ues", "channel_state", "traffic_state", "validity"}
        if not required <= set(payload):
            raise ValueError("xApp report omitted observation fields")
        if (not isinstance(payload["ues"], list) or not payload["ues"] or
                len(payload["ues"]) > self.expected_ues):
            raise ValueError("xApp report must contain between one and the configured maximum UE count")
        now = payload.get("source_monotonic_ns", time.monotonic_ns())
        if type(now) is not int or now < 0:
            raise ValueError("xApp report has an invalid source monotonic timestamp")
        identities = set()
        for ue in payload["ues"]:
            identity = ue.get("ue", {}).get("logical_id") if isinstance(ue, dict) else None
            if not isinstance(identity, str) or not identity or identity in identities:
                raise ValueError("xApp report contains missing or duplicate UE identity")
            identities.add(identity)
        with self._condition:
            previous = self._last_report_ns
            if previous is not None and now <= previous:
                raise ValueError("xApp report timestamp is duplicate or out of order")
            ues, ue_events = self._update_ue_lifecycle(payload["ues"], now)
            self._sequence += 1
            self._last_report_ns = now
            self._ue_event_history.extend((self._sequence, event) for event in ue_events)
            self._observation = {
                "schema_version": 1, "episode_id": self.episode_id,
                "trial_id": self.trial_id, "sequence_id": self._sequence,
                "timestamp_ns": now,
                "interval_start_ns": previous if previous is not None else max(0, now - self.report_period_ns),
                "interval_end_ns": now,
                "cell": payload["cell"], "ues": ues, "ue_events": ue_events,
                "channel_state": payload["channel_state"],
                "traffic_state": payload["traffic_state"], "validity": payload["validity"],
            }
            pending = self._pending
            action = None
            if pending is not None and not pending["delivered"]:
                pending["delivered"] = True
                pending["report_sequence_id"] = self._sequence
                pending["decision_timestamp_ns"] = now
                action = {"request_id": pending["request_id"], "action": pending["action"]}
            self._condition.notify_all()
            return {"action": action, "observation_sequence_id": self._sequence}

    @staticmethod
    def _rnti_for(ue):
        research = ue.get("e2", {}).get("research", {}) if isinstance(ue, dict) else {}
        value = research.get("rnti")
        if type(value) is int and value >= 0:
            return f"{value:04x}"
        if isinstance(value, str) and value:
            return value
        return None

    @staticmethod
    def _ue_event(kind, identity, timestamp_ns, *, reason=None, previous_rnti=None):
        event = {"type": kind, "logical_id": identity.logical_id,
                 "e2_ue_id": identity.source_key, "rnti": identity.rnti,
                 "attachment_generation": identity.generation,
                 "timestamp_ns": timestamp_ns}
        if reason is not None:
            event["reason"] = reason
        if previous_rnti is not None:
            event["previous_rnti"] = previous_rnti
        return event

    def _update_ue_lifecycle(self, rows, timestamp_ns):
        """Map RAN UE IDs to episode IDs and debounce one-report omissions."""
        current_sources = set()
        mapped = []
        events = []
        for row in rows:
            identity_fields = dict(row["ue"])
            source_key = identity_fields["logical_id"]
            rnti = self._rnti_for(row)
            tracked = self._identity_tracker.get(source_key)
            if tracked is not None and tracked.connected and (tracked.rnti != rnti or
                                                               tracked.e2_ue_id != source_key):
                previous_rnti = tracked.rnti
                self._identity_tracker.depart(source_key, generation=tracked.generation)
                tracked = self._identity_tracker.attach(source_key, rnti=rnti,
                                                        e2_ue_id=source_key)
                events.append(self._ue_event("reattached", tracked, timestamp_ns,
                                             reason="radio_identity_changed",
                                             previous_rnti=previous_rnti))
            elif tracked is None:
                tracked = self._identity_tracker.attach(source_key, rnti=rnti,
                                                        e2_ue_id=source_key)
                events.append(self._ue_event("joined", tracked, timestamp_ns,
                                             reason="first_seen"))
            elif not tracked.connected:
                tracked = self._identity_tracker.attach(source_key, rnti=rnti,
                                                        e2_ue_id=source_key)
                events.append(self._ue_event("reattached", tracked, timestamp_ns,
                                             reason="e2_ue_id_returned"))
            current_sources.add(source_key)
            self._missing_report_counts.pop(source_key, None)
            identity_fields.update(logical_id=tracked.logical_id,
                                   e2_ue_id=source_key,
                                   attachment_generation=tracked.generation)
            mapped.append({**row, "ue": identity_fields})

        for source_key in self._active_identity_sources - current_sources:
            self._missing_report_counts[source_key] = self._missing_report_counts.get(source_key, 0) + 1
            if self._missing_report_counts[source_key] < 2:
                continue
            tracked = self._identity_tracker.get(source_key)
            if tracked is not None and tracked.connected:
                events.append(self._ue_event("departed", tracked, timestamp_ns,
                                             reason="missing_from_two_reports"))
                self._identity_tracker.depart(source_key, generation=tracked.generation)
            self._active_identity_sources.discard(source_key)
            self._missing_report_counts.pop(source_key, None)

        self._active_identity_sources.update(current_sources)
        return mapped, events

    def complete_action(self, result):
        """Complete the in-flight action using the E2 xApp's scheduler receipt."""
        if not isinstance(result, dict):
            raise ValueError("action result must be a mapping")
        with self._condition:
            pending = self._pending
            if pending is None or result.get("request_id") != pending["request_id"]:
                raise ValueError("action result request_id is not pending")
            status = result.get("action_status")
            if status not in {"applied", "accepted_unconfirmed", "rejected", "failed", "unknown"}:
                raise ValueError("invalid action_status")
            pending["result"] = dict(result)
            pending["effective_timestamp_ns"] = time.monotonic_ns()
            self._condition.notify_all()

    def dispatch(self, request):
        """Handle one external RanEnvironment request."""
        if not isinstance(request, dict):
            raise ValueError("request must be a mapping")
        request_type = request.get("type")
        if request_type == "capabilities":
            return {"capabilities": self.capabilities}
        if request_type == "reset":
            return self._reset(request)
        if request_type == "observe":
            return {"observation": self._wait_report(
                request.get("after_sequence_id", -1), request.get("timeout_s", 5.0),
                fresh=request.get("fresh", True))}
        if request_type == "step":
            return self._step(request)
        if request_type == "close":
            # The wire protocol uses one TCP connection per request, so close
            # releases no persistent client resource. In particular, it must
            # not close the shared xApp broker or affect another controller.
            return {"closed": True}
        raise ValueError(f"unsupported request type: {request_type}")

    def _reset(self, request):
        seed = request.get("seed")
        if seed is not None and (type(seed) is not int or seed < 0):
            raise ValueError("seed must be a non-negative integer or None")
        timeout_s = request.get("timeout_s", 10.0)
        with self._condition:
            if self._reset_attached:
                raise RuntimeError("reset requires the trial supervisor to stop and restart OAI/FlexRIC")
            # Reset attaches to the episode the runner just started. Require a
            # report newer than the reset request so the first state is not a
            # cached sample from before the controller connected.
            observation = self._wait_report_locked(self._sequence, timeout_s, True)
            self._reset_attached = True
            # Initial joins may have arrived before reset attached. Preserve
            # those lifecycle events in the first client-visible snapshot.
            observation = self._observation_with_events_since(observation, -1)
            return {"observation": observation, "info": {"episode_status": "running",
                    "reset_scope": "attach_new_trial", "seed_applied": False}}

    def _observation_with_events_since(self, observation, after_sequence):
        snapshot = dict(observation)
        snapshot["ue_events"] = [event for sequence, event in self._ue_event_history
                                 if sequence > after_sequence]
        return snapshot

    def _wait_report_locked(self, after_sequence, timeout_s, fresh):
        if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or not math.isfinite(timeout_s) or timeout_s <= 0:
            raise ValueError("timeout_s must be finite and positive")
        deadline = time.monotonic() + timeout_s
        while self._observation is None or self._sequence < after_sequence + int(bool(fresh)):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("timed out waiting for a fresh E2 KPM report")
            self._condition.wait(remaining)
        return self._observation_with_events_since(self._observation, after_sequence)

    def _wait_report(self, after_sequence, timeout_s, fresh):
        if type(after_sequence) is not int or after_sequence < -1 or type(fresh) is not bool:
            raise ValueError("invalid observation sequence or fresh flag")
        with self._condition:
            return self._wait_report_locked(after_sequence, timeout_s, fresh)

    def _step(self, request):
        action = validate_bridge_action(request.get("action"))
        duration_ms = request.get("duration_ms")
        after_sequence = request.get("after_sequence_id")
        if type(duration_ms) is not int or duration_ms < 1:
            raise ValueError("duration_ms must be positive")
        if type(after_sequence) is not int or after_sequence < -1:
            raise ValueError("after_sequence_id must be an integer >= -1")
        request_id = request.get("request_id")
        if not isinstance(request_id, str) or not request_id:
            raise ValueError("step request_id is required")
        deadline = time.monotonic() + duration_ms / 1000 + 10
        with self._condition:
            if self._pending is not None:
                raise RuntimeError("another E2 action is still pending")
            if self._sequence < after_sequence:
                raise ValueError("after_sequence_id is ahead of the current report")
            pending = {"request_id": request_id, "action": action, "delivered": False,
                       "submitted_at_ns": time.monotonic_ns(), "result": None}
            self._pending = pending
            try:
                while pending["result"] is None:
                    self._wait_until(deadline)
                if pending["result"].get("action_status") != "applied":
                    result = pending["result"]
                    raise RuntimeError(f"E2 action was not confirmed applied: {result}")
                effective = pending["effective_timestamp_ns"]
                # duration_ms is a post-application interval. Start its clock
                # at the conservative effective boundary, not request submit.
                earliest_ns = effective + duration_ms * 1_000_000
                while (self._observation is None or
                       self._observation["sequence_id"] <= pending["report_sequence_id"] or
                       self._observation["interval_start_ns"] < earliest_ns):
                    self._wait_until(deadline)
                observation = self._observation_with_events_since(self._observation,
                                                                 after_sequence)
                result = pending["result"]
                disconnected_ues = [event["logical_id"] for event in observation["ue_events"]
                                    if event["type"] == "departed"]
                joined_ues = [event["logical_id"] for event in observation["ue_events"]
                              if event["type"] in {"joined", "reattached"}]
                info = {"requested_action": action, "applied_action": result.get("applied_action"),
                        "action_status": "applied", "request_id": request_id,
                        "e2_acknowledged": result.get("e2_acknowledged"),
                        "scheduler_application_confirmed": result.get("scheduler_application_confirmed"),
                        "decision_timestamp_ns": pending["decision_timestamp_ns"],
                        "effective_timestamp_ns": effective,
                        "observation_start_ns": observation["interval_start_ns"],
                        "observation_end_ns": observation["interval_end_ns"],
                        "observation_age_ms": 0.0, "missing_metrics": result.get("missing_metrics", []),
                        "disconnected_ues": disconnected_ues,
                        "joined_ues": joined_ues,
                        "episode_status": "running", "timing_confidence": "boundary"}
                if result.get("e2_acknowledged") is not True or result.get("scheduler_application_confirmed") is not True or result.get("applied_action") != action:
                    raise RuntimeError("E2 action lacks acknowledgement or exact scheduler readback")
                return {"observation": observation, "info": info}
            finally:
                self._pending = None

    def _wait_until(self, deadline):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("timed out waiting for xApp action application and fresh KPM")
        self._condition.wait(remaining)
