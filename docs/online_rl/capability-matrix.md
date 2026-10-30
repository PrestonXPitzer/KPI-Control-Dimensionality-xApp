# Online RL capability matrix

Status describes code and evidence currently in this repository. Unit fixtures and historical baseline runs are not evidence of a live E2 Python control loop.

| Capability | Status | Evidence / limitation |
|---|---|---|
| Reproducible static RFsim trials | Implemented; live validated | `ranlab/runner.py`, pinned configuration/images, and the passed six-UE trial `ranlab-20261030-053112-1abd03f9`; teardown completed cleanly. |
| Multi-UE configuration and traffic orchestration | Implemented; six-UE live validated | UE services and per-UE rate configuration; the M1 capture completed DL and UL receiver flows for all six UEs. Stability remains profile- and host-dependent. |
| gNB periodic MAC log parsing | Implemented and unit-tested | `ranlab/metrics.py`; counters and available fields only, not queue/HOL or slot-level decisions. |
| FlexRIC KPM subscription and log parsing | Implemented; M1 KPM live-audited | `scripts/build-e2-images.sh`, `ranlab/e2_kpm.py`, and the 458-indication M1 capture; this verifies the exercised private fields, not every standard KPM metric. |
| M2 private E2SM-RC cell-wide MAC controls | Implemented; DL MCS cap live-validated | Style 2/action 65000 applied DL MCS cap 20→4 while six UEs ran; exact outcome and all six post-action selected-MCS values are checked by `scripts/check_m2_live_control.py`. Other snapshot parameters have readback coverage but no isolated scheduler-effect test. This is not standardized RC and uses a preloaded schedule. |
| Scheduler application receipt for scheduled E2 actions | Live-validated | Each action has requested/effective snapshot, E2 status, acknowledgement time and scheduler application time in `e2-control-events.jsonl`; no external Python request lifecycle bridge yet. |
| Per-UE scheduler controls | Unavailable | No per-UE weight, priority, or MCS cap. Existing controls are cell-wide. |
| Live Python `reset/observe/step/close` API | Unavailable | Existing `run_trial()` is synchronous trial orchestration; `online.py` is a telnet action helper, and E2 xApp actions are preloaded schedules. |
| Python `RanEnvironment` client and wire protocol | Implemented/tested against mock only | `ranlab/environment.py`, `docs/online_rl/bridge-protocol.md`; no compatible live xApp listener exists yet, so this is not end-to-end online control. |
| Stable live UE identity and reattachment tracking | Partially implemented; not live-integrated | `ranlab/identity.py` tracks explicitly identified attachments and detects conflicts and stale departures. The E2 bridge does not supply trustworthy source keys or lifecycle events. Offline RNTI/service or RAN UE ID ordering is not a live identity map. |
| Deterministic masked flattening | Implemented | `ranlab/observation.py`; stateful slots preserve identity across shuffled/missing UE rows. |
| Bounded online JSONL logging | Implemented and unit-tested; not live-integrated | `ranlab/online_log.py` records normalized cell, UE and action data without blocking producers on disk writes; queue overflow is reported. |
| M1 scheduler, buffer, HARQ, and resource telemetry | Validated for six UEs in a controlled live trial | `scripts/audit_m1_telemetry.py` passes queue/BSR/HOL, actual scheduler and resource counters, HARQ feedback/failures, delay histograms, traffic correlation, and per-UE isolation checks. See `m1-validation.md` for exact totals and limitations. |
| Private per-UE queue and scheduler counter KPM snapshots | Built and requirement-level live-audited | 31 complete DL intervals per UE; MCS-bin totals match grant rounds; DL and UL retransmission resources, candidate counts, and RLC bearer generations reached Python. Independent delay ground truth and a live bearer-reestablishment edge remain unobserved. |
| Three scenario categories | Implemented as static trial profiles; M4 live interaction validation remains incomplete | `examples/baseline.yaml`, `examples/awgn-hard.yaml` / `examples/e2-6ue-kpm.yaml`, and heterogeneous-rate configs cover low-load, contention, and heterogeneous traffic/channel inputs. They use ordinary trial manifests, not persistent online episodes. |
| Config-verified trial replay metadata | Implemented; replay execution not yet live-validated | `python3 -m ranlab replay artifacts/<trial-id>` checks the source config hash and normalized config, starts a new trial, and writes `replay.json` with source linkage and nondeterminism disclosures. |
| Declarative bridge client example | Implemented as config/protocol example | `examples/online-controller.yaml`; cannot attach until the FlexRIC bridge listener is added. |
| Full live six/ten-UE Python online-control validation | Not demonstrated | The six-UE scheduled E2 cell-wide control test is live-validated (M2), but the external Python bridge and continuous Python-to-E2 action/observation loop remain absent. Ten-UE online control is also unverified. |

