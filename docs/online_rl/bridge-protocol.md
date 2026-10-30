# Ranlab xApp bridge protocol, version 1

This is the wire contract for the Python `RanEnvironment` client. It uses
newline-delimited JSON over TCP, one request and one response per connection.
The bridge is part of the FlexRIC xApp and must keep E2 as the sole RAN data
and control path. A standalone Python service that writes scheduler state is
not a conforming implementation.

Every request has `protocol: ranlab-xapp-bridge`, `protocol_version: 1`, a
unique `request_id`, and a `type`. Responses echo the request ID and include
`ok`. Errors use `ok: false` and a diagnostic `error` string.

## Operations

* `capabilities`: return supported actions/telemetry, units, bounds, cadence,
  scope, and application evidence level. Each action descriptor includes
  `supported`, `min`, `max`, `unit`, `scope`, `dynamic`, and
  `expected_latency_ms`.
* `reset`: attach to a newly started trial and wait up to `timeout_s` (default
  10 seconds) for a KPM report newer than the reset request. A timed-out attach
  may be retried until one reset succeeds. The wire broker never resets OAI
  protocol or RF state itself. A response contains `observation` and optional
  `info`. Once an episode has been established, a reset response must change
  the episode or trial ID; the Python client rejects the same pair so a bridge
  cannot present an in-place counter clear as a clean reset. By default, the
  caller starts and stops trials. If `ranlab.bridge.runner_config` is set,
  `RanEnvironment` owns that runner process: each `reset()` gracefully stops
  the current trial and starts a fresh one before attaching, and `close()`
  stops the owned trial. The runner writes intentional stops as
  `status: stopped`; this is a process restart, and the optional seed is not
  applied.
* `observe`: request `timeout_s`, `fresh`, and `after_sequence_id`; return one
  fresh aggregate report or an explicit timeout/error.
* `step`: submit a complete action snapshot, requested post-application
  `duration_ms`, and `after_sequence_id`. Return an observation and lifecycle `info`.
* `close`: acknowledge that the controller has finished. Each request uses a
  separate TCP connection, and the broker is shared by the xApp and any later
  controller connection. Therefore `close` does not stop the broker, xApp, or
  simulation; the trial supervisor owns their lifecycle.

## Observation envelope

`schema_version: 1` contains `episode_id`, `trial_id`, monotonic `sequence_id`,
`timestamp_ns`, `interval_start_ns`, and `interval_end_ns`, a `cell` record,
`ues` records, `ue_events`, `channel_state`, `traffic_state`, and a `validity` mapping.
KPI fields follow schema-v2 names where available. Missing values remain null;
`validity` records availability/reasons. The live xApp derives `ue.logical_id`
from the E2 RAN UE ID. The broker maps those episode-local source IDs to
non-recycled logical IDs, keeps `e2_ue_id`, and adds
`attachment_generation`. It emits `joined`, `departed`, and `reattached` events
with logical ID, E2 UE ID, RNTI when available, generation, and monotonic event
time. A UE missing from one report is retained; departure is emitted after it
is absent from two consecutive reports. If the same E2 UE ID returns, it is
reattached to the same logical ID with an incremented generation. A new E2 UE
ID cannot be proven to represent a previously seen subscriber, so it receives
a new logical ID. Sampled RNTI and MAC UE generation remain available under
`e2.research`. The broker retains lifecycle events across reports so a client
that attaches after initial UE registration still receives the initial
`joined` events on reset; subsequent `observe` and `step` responses include
events newer than the caller's sequence cursor. Reports with duplicate sequence IDs,
missing logical IDs, or stale intervals cannot be returned as fresh
observations.

## Action and timing contract

Version 1 implements only a cell-wide atomic snapshot:

```json
{"dl_max_mcs": 14, "ul_max_mcs": 14,
 "dl_harq_round_max": 3, "ul_harq_round_max": 3,
 "min_grant_prb": 5}
```

These map to the existing private Ranlab E2SM-RC Style 2 action 65000, not a
standardized O-RAN control action. Bounds are MCS 0–28, HARQ rounds 1–4, and
PRB grant 1–106 restricted to factors 2, 3, and 5. UE-scoped actions are not
supported. Unknown keys and invalid values are rejected before E2 submission.

The result's `info` must preserve `requested_action`, `applied_action`,
`action_status`, `request_id`, `decision_timestamp_ns`,
`effective_timestamp_ns`, `observation_start_ns`, `observation_end_ns`,
`observation_age_ms`, `missing_metrics`, `disconnected_ues`, and
`episode_status`. `action_status: applied` requires an E2 outcome and exact
effective-value readback from the gNB extension. It is still distinct from
slot-level proof of scheduler use: current patch reports an applied timestamp
but no frame/slot index. In that case `timing_confidence` must say `boundary`
or `unknown`, never claim slot precision.

The xApp stamps each bounded-queue snapshot with the Linux monotonic clock at
KPM callback receipt. The bridge uses that source timestamp (rather than
worker delivery time) to reject duplicate/out-of-order reports and derive
interval boundaries. Action-effective time is recorded when the xApp's E2
application receipt reaches the broker, so the post-action interval check is
conservative by the receipt transit time.

`step` returns an observation after the effective boundary and does not
silently reuse an overlapping/stale report. A live six-UE run completed five
external actions with exact E2 readback and post-action observations; see
`m3-validation.md`. The bridge must avoid blocking its KPM receive callback on
Python; action requests and logging should use bounded queues and worker
context. The xApp implementation uses a two-entry bounded queue of
deep-copied Format-3 messages, dropping the newest report if full.

The bridge forwards the standard DL/UL goodput, PRB percentage, and mean RLC
SDU delay, along with private `RANLAB.*` queue, HOL, BSR, HARQ,
scheduler-decision, and resource measurements under `ues[].e2.research`; their
availability and validity are preserved under `ues[].e2.validity`. Actual
DL/UL selected MCS and MCS histograms are reported under `ues[].e2.research`;
frame/slot identifiers are not currently reported. Channel settings come from
configuration and measured SINR remains unavailable.
Ten-UE online operation is live validated. Live UE join/departure/reattachment
event tracking is implemented and covered by broker tests, including the
two-report departure debounce and same-E2-ID reattachment. Live six-UE attach
validated forwarding the initial `joined` event for every UE. Departure and
reattachment transitions have not yet been demonstrated in RFsim.

The Python client also rejects duplicate logical UE IDs, out-of-order reports,
step windows overlapping the preceding observation, and step timing metadata
that disagrees with the returned observation. Its feature flattener retains a
separate episode-local slot map for each `(ue_slots, feature_set)` combination;
callers should use the same combination throughout an episode. Reset clears
all of those maps. These checks cannot prove that a bridge's timestamps or
identity mapping reflect the actual scheduler.
