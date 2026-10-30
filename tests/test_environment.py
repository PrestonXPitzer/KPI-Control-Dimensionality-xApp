import json
import io
import unittest
from pathlib import Path
from unittest.mock import patch

from ranlab.environment import (BridgeConfig, EnvironmentError, RanEnvironment,
                                validate_action)


ACTION = {"dl_max_mcs": 12, "ul_max_mcs": 13,
          "dl_harq_round_max": 3, "ul_harq_round_max": 2,
          "min_grant_prb": 5}


def observation(sequence=1):
    return {"schema_version": 1, "episode_id": "ep-1", "trial_id": "trial-1",
            "sequence_id": sequence, "timestamp_ns": 100 * sequence + 90,
            "interval_start_ns": 100 * sequence + 50, "interval_end_ns": 100 * sequence + 90,
            "cell": {"scheduler": {"active_ues": 1}},
            "ues": [{"ue": {"logical_id": "ue-a", "rnti": "1234"}}],
            "ue_events": [],
            "channel_state": {}, "traffic_state": {}, "validity": {}}


def response_for(request):
        kind = request["type"]
        if kind == "capabilities":
            bounds = {"dl_max_mcs": (0, 28), "ul_max_mcs": (0, 28),
                      "dl_harq_round_max": (1, 4), "ul_harq_round_max": (1, 4),
                      "min_grant_prb": (1, 106)}
            actions = {key: {"supported": True, "min": low, "max": high,
                             "scope": "cell", "dynamic": True}
                       for key, (low, high) in bounds.items()}
            payload = {"capabilities": {"control_transport": "e2", "actions": actions}}
        elif kind == "reset":
            payload = {"observation": observation(1), "info": {"episode_status": "running"}}
        elif kind == "observe":
            payload = {"observation": observation(request["after_sequence_id"] + 1)}
        elif kind == "step":
            payload = {"observation": observation(request["after_sequence_id"] + 1),
                       "info": {"requested_action": request["action"],
                                "applied_action": request["action"], "action_status": "applied",
                                "e2_acknowledged": True, "scheduler_application_confirmed": True,
                                "request_id": request["request_id"],
                                "decision_timestamp_ns": 30, "effective_timestamp_ns": 40,
                                "observation_start_ns": 100 * (request["after_sequence_id"] + 1) + 50,
                                "observation_end_ns": 100 * (request["after_sequence_id"] + 1) + 90,
                                "observation_age_ms": 0, "missing_metrics": [],
                                "disconnected_ues": [], "joined_ues": [], "episode_status": "running",
                                "timing_confidence": "unknown"}}
        else:
            payload = {}
        return {"ok": True, "request_id": request["request_id"], **payload}


class FakeStream:
    def __init__(self):
        self.written = b""

    def write(self, value):
        self.written += value

    def flush(self):
        pass

    def readline(self):
        request = json.loads(self.written)
        return (json.dumps(response_for(request)) + "\n").encode()


class FakeSocket:
    def __init__(self):
        self.stream = FakeStream()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def settimeout(self, _):
        pass

    def makefile(self, *_):
        return self.stream


class EnvironmentTests(unittest.TestCase):
    def make_env(self):
        return RanEnvironment(BridgeConfig(), socket_factory=lambda *_: FakeSocket())

    def test_reset_observe_step_and_capabilities(self):
        with self.make_env() as env:
            obs, _ = env.reset(seed=42, timeout_s=3)
            self.assertEqual(obs["episode_id"], "ep-1")
            self.assertEqual(env.capabilities()["control_transport"], "e2")
            next_obs, info = env.step(ACTION, duration_ms=500)
            self.assertEqual(next_obs["sequence_id"], 2)
            self.assertEqual(info["applied_action"], ACTION)
            self.assertEqual(env.observe()["sequence_id"], 3)

    def test_managed_reset_starts_fresh_trials_and_retries_bridge_startup(self):
        class Process:
            returncode = None
            def poll(self):
                return self.returncode

        class Runner:
            def __init__(self, _config):
                self.starts = 0
                self.process = Process()
                self.log_path = Path("runner.log")
            def start(self):
                self.starts += 1
            def failure_detail(self):
                return ""
            def stop(self):
                self.process.returncode = 130

        runner = Runner(None)
        env = RanEnvironment(BridgeConfig(runner_config=Path("managed.yaml")),
                             socket_factory=lambda *_: FakeSocket(),
                             runner_factory=lambda _config: runner)
        reset_count = 0
        rpc_calls = 0

        def rpc(message, *, timeout_s=None):
            nonlocal reset_count, rpc_calls
            rpc_calls += 1
            if rpc_calls == 1:
                raise EnvironmentError("xApp bridge 127.0.0.1:8787 unavailable: refused")
            reset_count += 1
            obs = observation()
            obs["episode_id"] = f"ep-{reset_count}"
            obs["trial_id"] = f"trial-{reset_count}"
            return {"observation": obs, "info": {"seed_applied": False}}

        env._rpc = rpc
        try:
            with patch("ranlab.environment.time.sleep", return_value=None):
                first, _ = env.reset(timeout_s=5)
                second, _ = env.reset(timeout_s=5)
            self.assertEqual(first["trial_id"], "trial-1")
            self.assertEqual(second["trial_id"], "trial-2")
            self.assertEqual(runner.starts, 2)
            self.assertEqual(rpc_calls, 3)
        finally:
            env.close()

    def test_reset_timeout_is_validated_and_sent_to_bridge(self):
        env = self.make_env()
        try:
            with self.assertRaises(ValueError):
                env.reset(timeout_s=float("inf"))
            response = env._rpc
            captured = {}
            def capture(message, *, timeout_s=None):
                captured.update(message)
                return response(message, timeout_s=timeout_s)
            env._rpc = capture
            env.reset(timeout_s=2.5)
            self.assertEqual(captured["timeout_s"], 2.5)
        finally:
            env.close()

    def test_close_is_best_effort_when_the_bridge_has_already_stopped(self):
        def unavailable(*_):
            raise OSError("connection refused")
        env = RanEnvironment(BridgeConfig(), socket_factory=unavailable)
        env.close()
        self.assertTrue(env._closed)

    def test_reset_rejects_bridge_response_without_a_new_episode_or_trial(self):
        env = self.make_env()
        try:
            env.reset()
            with self.assertRaisesRegex(EnvironmentError, "did not restart"):
                env.reset()
        finally:
            env.close()

    def test_action_must_be_advertised_dynamic_and_in_scope(self):
        env = self.make_env()
        try:
            env.reset()
            bounds = {"dl_max_mcs": (0, 28), "ul_max_mcs": (0, 28),
                      "dl_harq_round_max": (1, 4), "ul_harq_round_max": (1, 4),
                      "min_grant_prb": (1, 106)}
            env._capabilities = {"actions": {key: {"supported": True, "min": low, "max": high,
                "scope": "ue", "dynamic": True} for key, (low, high) in bounds.items()}}
            with self.assertRaises(EnvironmentError):
                env.step(ACTION)
        finally:
            env.close()

    def test_action_validation_rejects_incomplete_unsafe_and_nonfinite(self):
        with self.assertRaises(ValueError):
            validate_action({**ACTION, "unsupported": 1})
        with self.assertRaises(ValueError):
            validate_action({**ACTION, "dl_max_mcs": 29})
        with self.assertRaises(ValueError):
            validate_action({**ACTION, "dl_max_mcs": float("nan")})
        with self.assertRaises(ValueError):
            validate_action({**ACTION, "min_grant_prb": 7})

    def test_observation_requires_explicit_identity_and_fresh_sequence(self):
        env = self.make_env()
        try:
            env.reset()
            bad = observation(1)
            with self.assertRaises(EnvironmentError):
                from ranlab.environment import _validate_observation
                _validate_observation({**bad, "ues": [{"ue": {"logical_id": ""}}]})
        finally:
            env.close()

    def test_explicit_flatten_options_keep_slots_after_departure(self):
        env = self.make_env()
        first = observation()
        first["ues"] = [{"ue": {"logical_id": "a"}, "dl": {"mcs": 4}},
                        {"ue": {"logical_id": "b"}, "dl": {"mcs": 8}}]
        env.flatten_observation(first, feature_set="ue", ue_slots=2)
        second = {**first, "ues": [first["ues"][1]]}
        values, mask, names = env.flatten_observation(second, feature_set="ue", ue_slots=2)
        self.assertFalse(mask[names.index("ue_slot_0.dl.mcs")])
        self.assertEqual(values[names.index("ue_slot_1.dl.mcs")], 8)

    def test_duplicate_ue_identity_is_rejected(self):
        from ranlab.environment import _validate_observation
        obs = observation()
        obs["ues"].append(obs["ues"][0])
        with self.assertRaises(EnvironmentError):
            _validate_observation(obs)

    def test_step_rejects_overlap_and_inconsistent_timing(self):
        from unittest.mock import patch
        env = self.make_env()
        env.reset()
        real = response_for
        def bad_response(request):
            result = real(request)
            if request["type"] == "step":
                result["observation"]["interval_start_ns"] = 180
                result["info"]["observation_start_ns"] = 180
            return result
        with patch(__name__ + ".response_for", side_effect=bad_response):
            with self.assertRaisesRegex(EnvironmentError, "overlaps"):
                env.step(ACTION)


if __name__ == "__main__":
    unittest.main()
