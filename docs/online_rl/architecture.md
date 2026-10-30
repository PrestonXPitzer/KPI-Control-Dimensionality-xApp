# Online RL harness architecture inventory

## Current system

| Area | Location | What is present |
|---|---|---|
| Python experiment package | `ranlab/` | YAML validation/rendering, Docker Compose trial lifecycle, traffic orchestration, offline dataset export, OAI and FlexRIC log parsing. `run_trial()` starts a new trial and returns after it finishes. |
| External-controller API | `ranlab/environment.py`, `neural/online_bridge.py`, `neural/sidecar.py`, `docs/online_rl/bridge-protocol.md` | `RanEnvironment` client and versioned TCP bridge broker; six-UE attach, repeated actions, fresh observations, and close passed live validation. Initial reset attaches to a runner-started trial; a second reset requires an external trial restart. |
| Deployment and radio configuration | `ranlab/config.py`, `ranlab/deployment.py`, `vendor/oai/` | Rendered SA RFsim cell, core, UE count, traffic and pinned images. Baseline source revision is `1c2f4d3c2e68181cdef9f426d161163147ad4b77`. |
| E2 deployment | `scripts/build-e2-images.sh`, `vendor/e2/` | Separate E2 build from OAI fork revision `3ee895378d7d0f50120c6912d99ac0338d894161`; FlexRIC submodule `18c3325091ad6890a706ebb2bba38d3c0fb741e5`; `E2AP_V3`, `KPM_V3_00`. The build applies tracked OAI/FlexRIC patches. |
| KPM xApp and indication handling | FlexRIC `examples/xApp/c/monitor/xapp_kpm_moni.c` (modified at image build), `vendor/e2/flexric-online-bridge.patch`, `ranlab/e2_kpm.py` | The monitor subscribes at 1 s. Online mode deep-copies Format-3 reports into a two-entry queue; a worker handles sidecar IPC and RC controls. Source monotonic timestamps preserve indication order across queue delay. |
| RC control | OAI `openair2/E2AP/RAN_FUNCTION/O-RAN/ran_func_rc.c` and NR MAC scheduler (modified at image build); `vendor/e2/oai-rc-control.patch`, `vendor/e2/flexric-rc-control.patch` | Private Ranlab E2SM-RC Style 2, action 65000, five input parameters, seven outcome parameters. It is not standardized E2SM-RC. The action is an atomic, cell-wide snapshot. |
| Legacy runtime control | `ranlab/online.py`, `vendor/oai/patches/gnb-mac-control*.patch` | A separate gNB telnet controller applies an atomic cell-wide snapshot. Config validation forbids combining it with the E2 build. This is not the target E2 transport. |
| MAC telemetry | `vendor/oai/mac-main.c`, `ranlab/metrics.py` | OAI periodic MAC statistics parsed from gNB logs: RNTI, sync state, average RSRP/SINR, PH/PCMAX, DL/UL MCS, moving BLER, HARQ-round/error counters, UL NPRB/SNR, LCID byte counters, and OAI EWMA goodput. Not slot-level telemetry. |
| Trial schemas and output | `ranlab/metrics.py`, `ranlab/e2_kpm.py`, `ranlab/dataset.py` | Legacy records plus schema-v2 UE/cell KPI JSONL; control, channel and trial manifests are separate. E2 identities retain RAN UE ID; its KPM report has no RNTI. |
| Scenarios | `examples/` | Single-UE baseline; six-UE E2/KPM schedule; multi-UE heterogeneous offered-rate examples; ten-UE stress profiles. These are offline trial configurations, not declarative persistent episodes. |

## Confirmed telemetry and semantics

The `vendor/e2/oai-m1-telemetry.patch` adds private `RANLAB.*` KPM
measurements using bounded per-UE snapshots taken under the MAC scheduler
lock. `vendor/e2/flexric-m1-telemetry.patch` handles missing values and
unsigned counters in the monitor and indexes records by cumulative label
count, including for multi-label distributions. The parser preserves these fields in
`e2.research`. The patches have been built and selected DL fields have been
observed in a six-UE traffic trial; the scope of that evidence is in
`m1-validation.md`. Field semantics and reset limitations are in `schema-v2.md`.
The 2026-10-30 six-UE build also live-validated the DL/UL MCS grant
distributions against grant-round counters and observed nonzero bounded DL RLC
SDU delay histograms for every UE. This evidence covers nominal DL traffic;
feedback loss paths, independent delay ground truth, and UL load remain open.

The patch also replaces the upstream UE-list-index baselines for RLC
throughput and per-UE PRB percentage with RNTI and MAC-generation baselines.
First samples and decreases are unavailable instead of becoming counter deltas.
These baselines remain shared across KPM subscriptions and must not be treated
as isolated for concurrent subscriptions.

The separate RLC timing patch makes repeated requests to enable averaging
idempotent and marks HOL age invalid when the head SDU lacks an arrival
timestamp or the wall clock moves backwards. It excludes SDUs without an
arrival timestamp from the average. The KPM patch snapshots DRB 1 RLC data
outside the scheduler lock and discards the RLC snapshot when a subsequent
MAC-context generation check detects departure or RNTI reuse. It exposes HOL,
buffer and AM byte counters as private measurements. Those fields were observed
in the recorded six-UE DL trial; bearer reestablishment within an unchanged
MAC context is not independently identified.

The gNB log parser consumes values actually emitted by OAI's periodic MAC statistics, not fields inferred from a service-model specification. DL/UL MCS and BLER are sampled OAI scheduler/link-adaptation statistics; BLER is OAI's moving estimator, not a recomputed initial-transmission ratio. HARQ round and error values are cumulative counters and deltas are null on first sample or detected counter reset. Goodput is OAI's EWMA in Mbps. LCID TX/RX byte values are the counters printed in the same stats block; the harness does not label them as queue occupancy.

The standard E2 parser stores each decoded KPM field with its received unit, scope, timestamp, and raw line. Confirmed mappings include `DRB.UEThpDl`, `DRB.UEThpUl`, `L1M.SS-RSRP`, `MR.NRScSSSINR`, `RRU.PrbTotDl`, and `RRU.PrbTotUl` when present in an indication. These standard fields do not populate MCS, queue depth, HOL delay, CQI, PHR, HARQ outcomes, per-UE PRB grants, or frame/slot timestamps; the separate private Ranlab KPM snapshots supply only the fields catalogued above. KPM collection is once per second and uses wall-clock indication timestamps, so it cannot establish exact scheduler action boundaries.

Logical UE IDs from gNB logs are associated with UE service order using startup RNTI logs. E2 records assign logical IDs using sorted RAN UE IDs observed across the parsed trial. The current offline mapping is stable for a completed capture, but is not an episode-lifetime join/leave tracker and does not resolve reattachments to the same UE identity.

`ranlab.identity.UEIdentityTracker` provides episode-local bookkeeping for a
future bridge that can supply a trustworthy stable source key and explicit
attachment/departure events. It rejects conflicting active RNTI/E2 bindings,
keeps logical IDs across explicit reattachments, and uses attachment generations
to reject stale departures. It does not discover those events or establish a
subscriber identity from an RNTI, and is not connected to the xApp. Its caller
must serialize updates and bind any pending UE action to both the logical ID
and attachment generation; resolving an RNTI alone after reuse is unsafe.

## Supported controls

| Control | Scope and units | Dynamic path | Current evidence / limit |
|---|---|---|---|
| DL MCS cap | Cell-wide integer MCS index, 0–28 | E2 RC atomic snapshot or legacy telnet snapshot | M2 live trial applied cap 20 then 4; all six UEs' actual selected DL MCS fell to and stayed at 4 in the post-application window. E2 outcome matched each requested snapshot. |
| UL MCS cap | Cell-wide integer MCS index, 0–28 | E2 RC atomic snapshot or legacy telnet snapshot | E2 path validates and reads back the value; scheduler effect has not been isolated in a live test. |
| DL/UL HARQ round limits | Cell-wide integer, 1–4 | Same | E2 path validates and reads back both values; scheduler/HARQ effect has not been isolated in a live test. |
| Minimum grant PRB | Cell-wide integer PRBs, validated by configuration | Same | E2 path validates and reads back the value; scheduling effect has not been isolated in a live test. Not per-UE. |
| Per-UE PF weight / priority | Per UE | None | Not implemented. |
| Per-UE MCS cap | Per UE | None | Not implemented. |
| BLER target / scheduler selection / HARQ process count | Cell/configuration | Startup configuration only | No safe online action. |

The M2 E2 control path is live-validated for cell-wide snapshots: the xApp discovers the private action, submits complete actions through E2, and records the action epoch, acknowledgement, scheduler outcome and effective-value readback. The gNB applies at the scheduler boundary and subsequent actual MCS telemetry confirms the cap. M3 adds a TCP request bridge and bounded pending-action broker; the live six-UE run completed five external Python actions with exact effective readback and post-action observation windows. These M3 observations do not include actual selected MCS, so scheduler behavior effect is not demonstrated by the bridge run. Reset still attaches to a runner-started trial and does not restart OAI/RF state or apply a seed.

## Build and runtime dependencies

- Python 3.10+, PyYAML 6; optional NumPy/matplotlib for analysis.
- Docker Compose and the pinned image references in `vendor/oai/images.lock.json` for baseline experiments.
- For E2, run `scripts/build-e2-images.sh`; it clones the pinned OAI fork and submodule and builds patched OAI/FlexRIC images. The script also builds a research neural sidecar, which is separate from the RAN telemetry and control bridge.
- RFsim is the I/Q transport. OAI core services and traffic generators run as Docker services; supported UE count is rendered from `scenario.ue_count`.

## Missing measurements and limitations

M1 telemetry passed the six-UE requirement-level audit recorded in `m1-validation.md`. The trial includes changing queue/HOL/BSR state, scheduler decisions, feedback outcomes and resource counters with per-UE identity separation. Remaining measurement limits are independent delay ground truth, no observed unreliable-feedback case, and no live bearer-reestablishment event; these are disclosed but do not block the original M1 criteria. Other P1 gaps include cell scheduling-opportunity denominators, measured UL SINR, CSI/CQI report age, and a stable live UE identity map. UL arrivals are unavailable, and traffic offered rate comes from experiment configuration, not a gNB observation. The RFsim AWGN configuration is not an instantaneous measured SINR.

E2 service model and xApp changes are patch artifacts applied during image construction; the checkout at `../openairinterface5g` is a separate upstream working tree and does not contain the Ranlab patch set. The 2026-10-30 M1 trial built and launched the patched images, collected 458 E2 indications, and completed clean teardown. The M3 trial `ranlab-20261030-143333-3a559646` exercised the external Python bridge against six live UEs, collecting 174 E2 indications and completing five actions before clean teardown. Detailed evidence and limits are recorded in `m3-validation.md`.

## Implementation plan and feasibility

| Priority | Change | Feasibility / dependency |
|---|---|---|
| P0 | Add a versioned live observation/identity model and masked deterministic flattening | Python-only; the flattening utility is implemented in `ranlab/observation.py`. |
| P0 | M1 scheduler, buffer, HARQ, and resource telemetry | Validated against a controlled six-UE live capture with per-UE field, counter, identity, and traffic checks; remaining accuracy and lifecycle limits are documented in `m1-validation.md`. |
| P0 | M2 cell-wide E2 scheduler control | Validated for DL MCS cap 20→4 with exact E2 readback and post-application selected-MCS evidence across six UEs; see `m2-validation.md`. External Python request IPC and per-UE actions are not part of this validation. |
| P0 | Add xApp request IPC, request IDs, bounded queues, duplicate/stale rejection, action receipts, and concurrent KPM receive | Implemented and live exercised for five external Python actions in a six-UE trial; bridge queue and timing evidence is in `m3-validation.md`. |
| P0 | Per-UE weights and MCS caps with stable UE identity and scheduler-boundary application | Requires scheduler changes and identity lifecycle hooks; currently unsupported. High effort. |
| P1 | Complete `RanEnvironment` lifecycle/streaming API and non-overlapping monotonic measurement windows over the bridge | Synchronous methods, iterator, schema checks, source-monotonic windows, and bounded online logging are implemented and exercised live. The controller attaches to a runner-started trial; restart-based reset remains to be integrated. Bridge telemetry still needs private M1 fields and actual selected-MCS reporting. |
| P1 | Declarative episode manifests, restart-based reset, asynchronous bounded logging, and dummy transport policy example | Bridge trial config and fixed scripted controller are implemented. Runner-managed restart/reset and live validation remain. |
| P2 | Expand PHY/channel, starvation, percentile delay and resource accounting | Instrument only when source values and timing are validated; do not infer from static configuration. |

