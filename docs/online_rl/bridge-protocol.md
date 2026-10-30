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
* `reset`: request explicit teardown and start of a new trial/episode. It must
  not claim to reset OAI protocol or RF state unless the stack was actually
  restarted. Response contains `observation` and optional `info`. Once an
  episode has been established, a reset response must change the episode or
  trial ID; the Python client rejects the same pair so a bridge cannot present
  an in-place counter clear as a clean reset.
* `observe`: request `timeout_s`, `fresh`, and `after_sequence_id`; return one
  fresh aggregate report or an explicit timeout/error.
* `step`: submit a complete action snapshot, requested `duration_ms`, and
  `after_sequence_id`. Return an observation and lifecycle `info`.
* `close`: release this controller session; it does not implicitly stop the
  shared simulation unless explicitly configured by the bridge.

## Observation envelope

`schema_version: 1` contains `episode_id`, `trial_id`, monotonic `sequence_id`,
`timestamp_ns`, `interval_start_ns`, and `interval_end_ns`, a `cell` record,
`ues` records, `channel_state`, `traffic_state`, and a `validity` mapping.
KPI fields follow schema-v2 names where available. Missing values remain null;
`validity` records availability/reasons. Each UE has a stable episode-local
`ue.logical_id`, with current RNTI/E2 identity separately represented. Reports
with duplicate sequence IDs, unknown UE identity, or stale intervals cannot
be returned as fresh observations.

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

`step` returns an observation after the effective boundary and does not
silently reuse an overlapping/stale report. The bridge must avoid blocking its
KPM receive callback on Python; action requests and logging should use bounded
queues and worker context. The M2 schedule-driven control path has been
live-validated separately: the xApp submits a cell-wide snapshot over E2,
receives scheduler readback, and the MCS cap is visible in later KPM
selected-MCS fields. The present xApp patch still has neither this listener
nor an on-demand action queue. Thus this M2 result and protocol/client unit
tests do not imply live interoperability with `RanEnvironment`; that requires
the C bridge to be implemented and rebuilt.

The Python client also rejects duplicate logical UE IDs, out-of-order reports,
step windows overlapping the preceding observation, and step timing metadata
that disagrees with the returned observation. Its feature flattener retains a
separate episode-local slot map for each `(ue_slots, feature_set)` combination;
callers should use the same combination throughout an episode. Reset clears
all of those maps. These checks cannot prove that a bridge's timestamps or
identity mapping reflect the actual scheduler.
