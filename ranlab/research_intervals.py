"""Derive conservative observation intervals from private E2 KPM snapshots."""
from datetime import datetime


COUNTERS = (
    "dl_opportunities_total", "dl_eligible_total", "ul_opportunities_total", "ul_eligible_total",
    "dl_new_prbs_total", "dl_retx_prbs_total", "ul_new_prbs_total", "ul_retx_prbs_total",
    "dl_new_prb_symbols_total", "dl_retx_prb_symbols_total", "ul_new_prb_symbols_total", "ul_retx_prb_symbols_total",
    "dl_new_tb_bytes_total", "dl_retx_tb_bytes_total", "ul_new_tb_bytes_total", "ul_retx_tb_bytes_total",
    "dl_feedback_success_total", "dl_feedback_failure_total", "dl_feedback_timeout_total",
    "dl_final_failure_total",
    "dl_ack_total", "dl_nack_total", "dl_dtx_total", "dl_feedback_unreliable_total",
    "dl_initial_success_total", "dl_initial_failure_total", "ul_crc_pass_total", "ul_crc_fail_total",
    "ul_initial_pass_total", "ul_initial_fail_total", "ul_feedback_missing_total",
    "ul_final_failure_total",
    "dl_errors_total", "ul_errors_total", "dl_rlc_arrival_bytes_total", "dl_rlc_delivered_bytes_total",
    *(f"{direction}_round_{i}_total" for direction in ("dl", "ul") for i in range(4)),
    *(f"{direction}_mcs_{i:02d}_total" for direction in ("dl", "ul") for i in range(32)),
    *(f"dl_rlc_delay_bin_{i:02d}_total" for i in range(12)),
)
GAUGES = ("dl_queue_bytes", "ul_bsr_estimate_bytes", "dl_rlc_buffer_bytes")
RLC_COUNTERS = frozenset(("dl_rlc_arrival_bytes_total", "dl_rlc_delivered_bytes_total",
                          *(f"dl_rlc_delay_bin_{index:02d}_total" for index in range(12))))


class ResearchIntervalTracker:
    """Track per-UE counter deltas without assuming a reset is a wrap.

    Input records must belong to one trial and be delivered in capture order.
    Wall-clock capture timestamps are used, not scheduler slot boundaries.
    Missing identity, duplicate/out-of-order timestamps, counter decreases and
    missing values produce null deltas. UE generation changes start a new base.
    """

    def __init__(self):
        self._previous = {}

    def add(self, record):
        e2 = record.get("e2", {})
        research = e2.get("research", {})
        ue_id = e2.get("ran_ue_id")
        rnti, generation = research.get("rnti"), research.get("ue_generation")
        result = {"start_timestamp": None, "end_timestamp": record.get("timestamp"),
                  "duration_s": None, "status": "missing_identity",
                  "rlc_generation_changed": None,
                  "counter_deltas": {name.removesuffix("_total"): None for name in COUNTERS},
                  "queue_changes_bytes": {name: None for name in GAUGES},
                  "eligible_not_scheduled": {"dl": None, "ul": None},
                  "resolved_initial_failure_ratio": {"dl": None, "ul": None},
                  "resolved_final_failure_ratio": {"dl": None, "ul": None}}
        if any(type(value) is not int for value in (ue_id, rnti, generation)):
            return result
        if e2.get("timestamp_observed") is not True:
            result["status"] = "invalid_timestamp"
            return result
        try:
            end = datetime.fromisoformat(record["timestamp"].replace("Z", "+00:00"))
            if end.utcoffset() is None:
                raise ValueError("timestamp needs timezone")
        except (AttributeError, KeyError, TypeError, ValueError):
            result["status"] = "invalid_timestamp"
            return result
        key = (ue_id, rnti, generation)
        old = self._previous.get(key)
        if old is not None and end <= old[0]:
            result["status"] = "duplicate_or_out_of_order"
            return result
        self._previous[key] = (end, dict(research), record["timestamp"])
        if old is None:
            result["status"] = "baseline"
            return result
        before, previous, start_timestamp = old
        result.update(start_timestamp=start_timestamp, duration_s=(end - before).total_seconds(), status="valid")
        previous_rlc_generation = previous.get("rlc_bearer_generation")
        current_rlc_generation = research.get("rlc_bearer_generation")
        rlc_generation_matches = (type(previous_rlc_generation) is int
                                  and previous_rlc_generation == current_rlc_generation)
        if type(previous_rlc_generation) is int and type(current_rlc_generation) is int:
            result["rlc_generation_changed"] = previous_rlc_generation != current_rlc_generation
        for name in COUNTERS:
            if name in RLC_COUNTERS and not rlc_generation_matches:
                continue
            a, b = previous.get(name), research.get(name)
            if type(a) is int and type(b) is int and 0 <= a <= b <= 0xffffffff:
                result["counter_deltas"][name.removesuffix("_total")] = b - a
        for name in GAUGES:
            if name == "dl_rlc_buffer_bytes" and not rlc_generation_matches:
                continue
            a, b = previous.get(name), research.get(name)
            if type(a) is int and type(b) is int and 0 <= a <= 0xffffffff and 0 <= b <= 0xffffffff:
                result["queue_changes_bytes"][name] = b - a
        for direction, success, failure in (("dl", "dl_initial_success", "dl_initial_failure"),
                                            ("ul", "ul_initial_pass", "ul_initial_fail")):
            a, b = result["counter_deltas"][success], result["counter_deltas"][failure]
            if a is not None and b is not None and a + b > 0:
                result["resolved_initial_failure_ratio"][direction] = b / (a + b)
        for direction in ("dl", "ul"):
            eligible = result["counter_deltas"][f"{direction}_eligible"]
            grants = [result["counter_deltas"][f"{direction}_round_{i}"] for i in range(4)]
            if eligible is not None and all(value is not None for value in grants) and sum(grants) <= eligible:
                result["eligible_not_scheduled"][direction] = eligible - sum(grants)
        for direction, success, failure in (("dl", "dl_feedback_success", "dl_final_failure"),
                                            ("ul", "ul_crc_pass", "ul_final_failure")):
            a = result["counter_deltas"][success]
            b = result["counter_deltas"][failure]
            if a is not None and b is not None and a + b > 0:
                result["resolved_final_failure_ratio"][direction] = b / (a + b)
        return result
