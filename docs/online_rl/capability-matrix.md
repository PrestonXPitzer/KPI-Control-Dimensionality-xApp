# Online RL capability matrix

Status describes code and evidence currently in this repository. Unit fixtures and historical baseline runs are not evidence of a live E2 Python control loop.

| Capability | Status | Evidence / limitation |
|---|---|---|
| Reproducible static RFsim trials | Implemented; historical live validation | `ranlab/runner.py`, pinned configuration/images, `VALIDATION.md`; no fresh live trial has been verified in this session. |
| Multi-UE configuration and traffic orchestration | Implemented | UE services and per-UE rate configuration; existing artifacts include multi-UE stress runs. Stability depends on load/channel and host; six-way UL traffic has documented limitations. |
| gNB periodic MAC log parsing | Implemented and unit-tested | `ranlab/metrics.py`; counters and available fields only, not queue/HOL or slot-level decisions. |
| FlexRIC KPM subscription and log parsing | Implemented in patched image workflow; parser unit-tested | `scripts/build-e2-images.sh`, `ranlab/e2_kpm.py`; current repository has no live E2 capture to verify now. |
| Private E2SM-RC cell-wide MAC controls | Implemented in patch set; prior harness supports scheduled actions | Style 2/action 65000 with outcome/readback. This is not standardized RC. No on-demand Python submission. |
| Live application receipt from scheduler | Partially implemented | E2 control outcome contains effective values/application time. No request lifecycle bridge to an external Python caller. |
| Per-UE scheduler controls | Unavailable | No per-UE weight, priority, or MCS cap. Existing controls are cell-wide. |
| Live Python `reset/observe/step/close` API | Unavailable | Existing `run_trial()` is synchronous trial orchestration; `online.py` is a telnet action helper, and E2 xApp actions are preloaded schedules. |
| Python `RanEnvironment` client and wire protocol | Implemented/tested against mock only | `ranlab/environment.py`, `docs/online_rl/bridge-protocol.md`; no compatible live xApp listener exists yet, so this is not end-to-end online control. |
| Stable live UE identity and reattachment tracking | Partially implemented; not live-integrated | `ranlab/identity.py` tracks explicitly identified attachments and detects conflicts and stale departures. The E2 bridge does not supply trustworthy source keys or lifecycle events. Offline RNTI/service or RAN UE ID ordering is not a live identity map. |
| Deterministic masked flattening | Implemented | `ranlab/observation.py`; stateful slots preserve identity across shuffled/missing UE rows. |
| Bounded online JSONL logging | Implemented and unit-tested; not live-integrated | `ranlab/online_log.py` records normalized cell, UE and action data without blocking producers on disk writes; queue overflow is reported. |
| P0 queue, grant, HARQ-feedback and delay telemetry | Partially built and live-tested | Private per-UE snapshots expose queue/HOL, arrivals, grants, MCS histograms, RLC delay histograms, and selected HARQ outcomes through E2. Six-UE heterogeneous DL validation is recorded in `m1-validation.md`; DTX/unreliable feedback, final HARQ discard, independent delay ground truth, UL traffic/BSR behavior, and bearer reset edges remain unvalidated. |
| Private per-UE queue and scheduler counter KPM snapshots | Built; MCS and delay histograms live-validated | The smoke gate checks per-UE queue/grant presence, MCS-bin/grant agreement, and nonempty delay histograms. See `m1-validation.md`; this does not complete M1. |
| Three scenario categories | Partially implemented | `examples/baseline.yaml`, `examples/awgn-hard.yaml` / `examples/e2-6ue-kpm.yaml`, and heterogeneous-rate configs exist. Not yet unified under episode manifests. |
| Declarative bridge client example | Implemented as config/protocol example | `examples/online-controller.yaml`; cannot attach until the FlexRIC bridge listener is added. |
| Full live six/ten-UE online-control validation | Not demonstrated | Docker is reachable, but the live Python bridge is absent and an end-to-end episode has not been verified. |

