import threading
import time
import unittest
import subprocess
import sys
from ranlab.environment import BridgeConfig, RanEnvironment
from neural.sidecar import ThreadingServer, _Handler

from neural.online_bridge import OnlineBridge


ACTION = {"dl_max_mcs": 12, "ul_max_mcs": 13, "dl_harq_round_max": 3,
          "ul_harq_round_max": 2, "min_grant_prb": 5}


def report(ue_count=2):
    return {"cell": {"scheduler": {"active_ues": ue_count}},
            "ues": [{"ue": {"logical_id": f"ran:{index}"}, "dl": {"goodput_mbps": 1.0}}
                    for index in range(ue_count)],
            "channel_state": {}, "traffic_state": {}, "validity": {}}


class OnlineBridgeTests(unittest.TestCase):
    def test_bridge_sidecar_import_does_not_load_neural_training_module(self):
        subprocess.run([sys.executable, "-c",
                        "import sys, neural.sidecar; assert 'neural.train_controller' not in sys.modules"],
                       check=True)

    def test_environment_client_round_trips_over_sidecar_tcp_server(self):
        bridge = OnlineBridge("trial-1", 2)
        server = ThreadingServer(("127.0.0.1", 0), _Handler)
        server.bridge = bridge
        server.runtime = None
        serving = threading.Thread(target=server.serve_forever, daemon=True)
        serving.start()
        env = RanEnvironment(BridgeConfig(port=server.server_address[1], timeout_s=2))
        try:
            self.assertEqual(env.capabilities()["control_transport"], "e2")
            first = {}
            publisher = threading.Thread(target=lambda: (time.sleep(0.02), bridge.publish_report(report())))
            publisher.start()
            observation, _ = env.reset()
            publisher.join(1)
            first["sequence_id"] = observation["sequence_id"]

            result = {}
            def run_step():
                result["observation"], result["info"] = env.step(ACTION, duration_ms=1)
            stepper = threading.Thread(target=run_step)
            stepper.start()
            time.sleep(0.02)
            delivered = bridge.publish_report(report())
            bridge.complete_action({"request_id": delivered["action"]["request_id"],
                                    "action_status": "applied", "applied_action": ACTION,
                                    "e2_acknowledged": True,
                                    "scheduler_application_confirmed": True})
            time.sleep(0.003)
            bridge.publish_report(report())
            time.sleep(0.003)
            bridge.publish_report(report())
            stepper.join(2)
            self.assertFalse(stepper.is_alive())
            self.assertEqual(first["sequence_id"], 1)
            self.assertEqual(result["observation"]["sequence_id"], 4)
            self.assertEqual(result["info"]["action_status"], "applied")
        finally:
            env.close()
            server.shutdown()
            server.server_close()
            serving.join(1)

    def test_capabilities_and_initial_reset_wait_for_first_e2_report(self):
        bridge = OnlineBridge("trial-1", 2)
        result = {}
        waiter = threading.Thread(target=lambda: result.update(bridge.dispatch({"type": "reset", "seed": 17})))
        waiter.start()
        time.sleep(0.02)
        bridge.publish_report(report())
        waiter.join(1)
        self.assertFalse(waiter.is_alive())
        self.assertEqual(result["observation"]["sequence_id"], 1)
        self.assertFalse(result["info"]["seed_applied"])
        self.assertEqual(bridge.dispatch({"type": "capabilities"})["capabilities"]["control_transport"], "e2")
        with self.assertRaisesRegex(RuntimeError, "stop and restart"):
            bridge.dispatch({"type": "reset", "seed": None})

    def test_reset_can_retry_after_wait_timeout_until_first_attach_succeeds(self):
        bridge = OnlineBridge("trial-1", 2)
        with self.assertRaisesRegex(TimeoutError, "fresh E2 KPM report"):
            bridge.dispatch({"type": "reset", "timeout_s": 0.01})
        result = {}
        waiter = threading.Thread(target=lambda: result.update(
            bridge.dispatch({"type": "reset", "timeout_s": 0.5})))
        waiter.start()
        time.sleep(0.02)
        bridge.publish_report(report())
        waiter.join(1)
        self.assertFalse(waiter.is_alive())
        self.assertEqual(result["observation"]["sequence_id"], 1)
        with self.assertRaisesRegex(RuntimeError, "stop and restart"):
            bridge.dispatch({"type": "reset", "timeout_s": 0.1})

    def test_step_waits_for_e2_readback_and_nonoverlapping_fresh_report(self):
        bridge = OnlineBridge("trial-1", 2)
        bridge.publish_report(report())
        result = {}
        request = {"type": "step", "request_id": "controller-request-1", "action": ACTION,
                   "duration_ms": 1, "after_sequence_id": 1}
        waiter = threading.Thread(target=lambda: result.update(bridge.dispatch(request)))
        waiter.start()
        time.sleep(0.02)
        delivered = bridge.publish_report(report())
        self.assertEqual(delivered["action"]["request_id"], request["request_id"])
        bridge.complete_action({"request_id": request["request_id"], "action_status": "applied",
                                "applied_action": ACTION, "e2_acknowledged": True,
                                "scheduler_application_confirmed": True})
        time.sleep(0.002)
        bridge.publish_report(report())
        time.sleep(0.002)
        bridge.publish_report(report())
        waiter.join(1)
        self.assertFalse(waiter.is_alive())
        self.assertEqual(result["observation"]["sequence_id"], 4)
        self.assertEqual(result["info"]["request_id"], request["request_id"])
        self.assertTrue(result["info"]["scheduler_application_confirmed"])
        self.assertGreaterEqual(result["info"]["observation_start_ns"],
                                result["info"]["effective_timestamp_ns"])
        self.assertGreaterEqual(result["info"]["observation_start_ns"] -
                                result["info"]["effective_timestamp_ns"], 1_000_000)

    def test_bridge_rejects_unsupported_actions_and_reports_over_max_ue_count(self):
        bridge = OnlineBridge("trial-1", 2)
        with self.assertRaises(ValueError):
            bridge.dispatch({"type": "step", "request_id": "x", "action": {"dl_max_mcs": 1},
                             "duration_ms": 1, "after_sequence_id": -1})
        with self.assertRaisesRegex(ValueError, "configured maximum"):
            bridge.publish_report(report(3))

    def test_bridge_reports_join_departure_and_reattachment_after_two_missing_reports(self):
        bridge = OnlineBridge("trial-1", 2)
        bridge.publish_report(report(2))
        first = bridge.dispatch({"type": "observe", "after_sequence_id": -1,
                                 "timeout_s": 0.1, "fresh": True})["observation"]
        self.assertEqual([event["type"] for event in first["ue_events"]], ["joined", "joined"])
        stable_id = first["ues"][1]["ue"]["logical_id"]
        self.assertEqual(first["ues"][1]["ue"]["e2_ue_id"], "ran:1")

        bridge.publish_report(report(1))
        second = bridge.dispatch({"type": "observe", "after_sequence_id": 1,
                                  "timeout_s": 0.1, "fresh": True})["observation"]
        self.assertEqual(second["ue_events"], [])
        bridge.publish_report(report(1))
        third = bridge.dispatch({"type": "observe", "after_sequence_id": 2,
                                 "timeout_s": 0.1, "fresh": True})["observation"]
        self.assertEqual([event["type"] for event in third["ue_events"]], ["departed"])
        self.assertEqual(third["ue_events"][0]["logical_id"], stable_id)

        bridge.publish_report(report(2))
        fourth = bridge.dispatch({"type": "observe", "after_sequence_id": 3,
                                  "timeout_s": 0.1, "fresh": True})["observation"]
        self.assertEqual([event["type"] for event in fourth["ue_events"]], ["reattached"])
        returned = next(ue for ue in fourth["ues"] if ue["ue"]["e2_ue_id"] == "ran:1")
        self.assertEqual(returned["ue"]["logical_id"], stable_id)
        self.assertEqual(returned["ue"]["attachment_generation"], 2)

    def test_reset_preserves_join_events_reported_before_controller_attaches(self):
        bridge = OnlineBridge("trial-1", 2)
        bridge.publish_report(report(2))
        next_report = threading.Thread(target=lambda: (time.sleep(0.02),
                                                       bridge.publish_report(report(2))))
        next_report.start()
        attached = bridge.dispatch({"type": "reset", "timeout_s": 0.2})
        next_report.join(1)
        self.assertEqual(attached["observation"]["sequence_id"], 2)
        self.assertEqual([event["type"] for event in attached["observation"]["ue_events"]],
                         ["joined", "joined"])

    def test_bridge_rejects_duplicate_or_out_of_order_source_timestamps(self):
        bridge = OnlineBridge("trial-1", 2)
        first = report()
        first["source_monotonic_ns"] = 100
        bridge.publish_report(first)
        duplicate = report()
        duplicate["source_monotonic_ns"] = 100
        with self.assertRaisesRegex(ValueError, "duplicate or out of order"):
            bridge.publish_report(duplicate)
        stale = report()
        stale["source_monotonic_ns"] = 99
        with self.assertRaisesRegex(ValueError, "duplicate or out of order"):
            bridge.publish_report(stale)

    def test_close_acknowledges_controller_without_closing_shared_broker(self):
        bridge = OnlineBridge("trial-1", 2)
        self.assertEqual(bridge.dispatch({"type": "close"}), {"closed": True})
        bridge.publish_report(report())
        observation = bridge.dispatch({"type": "observe", "after_sequence_id": -1,
                                       "timeout_s": 0.1, "fresh": True})["observation"]
        self.assertEqual(observation["sequence_id"], 1)


if __name__ == "__main__":
    unittest.main()
