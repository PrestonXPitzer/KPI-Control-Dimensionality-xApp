# RAN control and KPI experiment

`ranlab` runs an OAI standalone 5G cell, one or more NR UE containers, a minimal OAI core, and traffic endpoints in Docker on Ubuntu WSL2. RFsimulator transports I/Q samples between the real software PHYs. Python renders the radio controls, starts the stack, sends traffic through UE tunnels, and saves gNB MAC statistics as JSON lines.

Five live trials have passed on this WSL2 host: baseline, lower MCS cap, scheduler tuning, HARQ changes, and a baseline repeat. See [measured results and artifacts](VALIDATION.md). A trial is successful **only** when its `result.json` says `passed`. Unit tests and static configuration validation are not evidence of working UE traffic. The deployment uses normal-priority threads and unlimited container locked-memory limits for the software modems.

## Setup and run

Run host commands in a Linux terminal on the Docker-capable system. The host needs Docker Engine with Compose v2 (>=2.36.0), Python >=3.10, TUN, and SCTP support. The setup script targets Ubuntu/Debian and installs Docker plus the Python YAML dependency; on other Linux distributions, install those prerequisites with the system package manager.

```bash
cd /path/to/KPI-Control-Dimensionality-xApp
bash scripts/setup-host.sh
# Start a new login session if setup added your user to the docker group.
docker info
python3 -m ranlab doctor
python3 -m unittest discover -s tests -v
python3 -m ranlab validate --config examples/baseline.yaml
python3 -m ranlab run --config examples/baseline.yaml
```

The setup script installs Ubuntu's Docker/Compose and Python packages, enables Docker, and loads TUN/SCTP. The harness requires PyYAML 6.x. To use a virtual environment instead of the system PyYAML package:

```bash
python3 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/python -m ranlab doctor
```

Run from this checkout: deployment templates are intentionally kept beside the Python package. The first run pulls pinned images and can take several minutes. Allow approximately 2–4 minutes per subsequent trial. These are operational estimates, not performance guarantees.

Run the acceptance sequence (baseline, MCS cap, scheduler tuning, HARQ, repeat baseline):

```bash
python3 scripts/acceptance.py
```

Run the fixed-seed, sequential sensitivity campaign (105 trials by default):

```bash
python3 scripts/multi_experiment.py
```

Centers are zero-based and deterministic. To run only a later part of the
fixed campaign, use (for example) `--start-center 4 --end-center 7`. To
continue an interrupted campaign without rerunning recorded samples, pass its
artifact directory with `--resume artifacts/multi-experiment-...`; the seed
and center count must match that campaign.

It uses an AWGN Latin-hypercube over six bounded MAC/channel/load controls and
central differences at every sampled center. Individual trials retain their
normal `artifacts/ranlab-*` evidence; the campaign index, responses,
Jacobians, and high-sensitivity ROI candidates are written under
`artifacts/multi-experiment-<timestamp>-20260927/`. Failed perturbations are
recorded but do not stop the campaign or create a derivative.

To test an identified ROI center against additional signal conditions, use the
follow-up script. It keeps the recorded center configuration, applies each
named condition overlay, and estimates a central derivative for every derived
KPI:

```bash
python3 scripts/roi_condition_derivatives.py \
  artifacts/multi-experiment-<timestamp>-20260927 --center-id 1 \
  --conditions examples/roi-signal-conditions.json --repeats 3
```

This creates `roi-followup-c1/` beneath the campaign directory.
`derivatives.jsonl` has one condition/KPI derivative, median-aggregated
across repeats; `samples.jsonl` retains every trial. The script defaults to a
0.25 dB SNR half-step; change `--parameter` and `--step` to differentiate
another finite numeric config value. A single repeat is not a robustness
claim: RFsim channel realizations are not harness-seeded, so use repeats and
compare condition-specific derivatives.

The campaign uses the six-UE RFsim-validated profile: 2 Mbps per UE in each
measured direction, 512-byte UDP packets, and a narrow nominal AWGN SNR sweep
from 63 to 65 dB around the passed 64 dB centre point (20 dB path loss and
-100 dBFS noise). Run `examples/awgn-6ue-bidirectional.yaml` successfully
before a campaign; `examples/awgn-stressed.yaml` exposes the same nominal
profile. Each successful traffic run also writes
`derived-kpis.json`, a versioned multi-UE summary with delivery ratios,
fairness, loss/jitter, MAC, HARQ, and PRB metrics. The legacy KPI streams and
raw iperf summaries remain unchanged; campaign Jacobians use only derived
metrics so configured offered load does not by itself dominate the score.

It stops on the first failure. Trial artifacts are retained under `artifacts/ranlab-*`; `artifacts/acceptance.json` lists the sequence results. Only one trial may run at a time because the RFsim/core IP allocations are fixed. Every trial starts fresh containers and removes its own containers, networks, and database volume on completion. To recover a deployment after a killed harness:

```bash
python3 -m ranlab down
```

## Local control dimension versus H-Score dimension

## Continuous six-UE online-control sweep

`scripts/continuous_6ue_sweep.py` runs three independent DL-only six-UE
trajectories without restarting traffic between MAC actions. It uses eight
deterministic reduced-space LHS centres (`mcs_cap`, `harq_rounds`, and
`min_grant_prb`) and every centre's six finite-difference neighbours (56
acknowledged epochs per trajectory). Attach remains at the validated 64 dB
state; the sole post-attach RFsim transition sets and then holds −38 dB for
the collected dataset. Each epoch excludes a two-second settle interval and
records ten seconds of measurement data.

```bash
python3 scripts/continuous_6ue_sweep.py --dry-run
python3 scripts/continuous_6ue_sweep.py
```

The campaign writes its schedule/configuration and one normal trial artifact
per trajectory. `scripts/analyze_continuous_sweep.py` exports epoch-aware
temporal rows, calculates train and held-out H-Score dimensions plus stacked
finite-difference Jacobian dimensions at 95% and 99% energy, and produces the
three-row/two-column singular-spectrum figure. The live command requires the
custom gNB and RFsim controller images and a passing `python3 -m ranlab doctor`.

Use only passed trial artifacts for dimensionality analysis. A complete
finite-difference campaign writes `jacobians.jsonl`; normalize each control
derivative by its configured range and each KPI by a fixed, metric-specific
scale before applying SVD. The smallest number of singular values retaining
95% of squared singular-value energy is the local control dimension `d_J`.
Compare it to the temporal H-Score/CER dimension `d_H`, but do not treat the
two as interchangeable: `d_J` is an intervention-local property and `d_H` is
a statistical dependence dimension.

The available passed six-UE SNR-ramp trial provides a deliberately restricted
one-control example. It uses controller-acknowledged outer SNR epochs as a
finite-difference stencil and records the limitation in the output. Recreate
its visual comparison with:

```bash
MPLCONFIGDIR=/tmp/ranlab-mpl venv/bin/python scripts/compare_dimensions.py \
  --trial artifacts/ranlab-20261007-014257-02c34932 \
  --hscore Hybrid-Prediction-main/results/cer95_nontrivial_6ue.json \
  --output artifacts/control-dimension-snr-ramp
```

This is an SNR-only `d_J`, so its rank cannot exceed one. Future agents should
prefer a completed multi-control campaign artifact when estimating a general
control dimension; never fill missing Jacobian columns from observational or
failed trials.

For a completed campaign, use its signed `normalized_derivative` entries and
retain only metrics with a passed lower/upper stencil for every control at the
selected centre:

```bash
MPLCONFIGDIR=/tmp/ranlab-mpl venv/bin/python scripts/campaign_svd.py \
  --campaign artifacts/multi-experiment-... --center-id 0 \
  --hscore Hybrid-Prediction-main/results/cer95_nontrivial_6ue.json \
  --output artifacts/control-dimension-campaign-c0
```

The output records the normalized matrix, `U`-ordered singular values, and
right singular vectors in control order. It rejects incomplete stencils rather
than inserting zeros for a failed perturbation.

## Controls

All fields in `examples/baseline.yaml` are defaults. Other example files override just the controls being tested. Unknown keys, duplicate YAML keys, incorrect types, and out-of-range values fail before startup. Configuration changes restart the entire stack; no runtime controller is claimed.

| Input | OAI setting | Supported initial range |
|---|---|---|
| `mcs.dl_min`, `dl_max`, `ul_min`, `ul_max` | `MACRLCs[0].{dl,ul}_{min,max}_mcs` | 0–28, min ≤ max |
| `scheduler.policy` | Upstream PF scheduler | `pf` only |
| `scheduler.min_grant_prb` | `MACRLCs[0].min_grant_prb` | 1–106, within carrier bandwidth; factors 2, 3, 5 only to prevent OAI silently reducing SC-FDMA grants |
| `scheduler.ul_inactivity_frames` | `MACRLCs[0].ulsch_max_frame_inactivity` | 1–1023 radio frames |
| `radio.scs_khz` | Carrier/BWP/TDD reference SCS and UE numerology | 30 baseline; 15 experimental with full profile |
| `radio.bandwidth_rb` | Carrier and initial BWP size, UE `-r` | 106 baseline; alternatives require full profile |
| `radio.tdd.*` | `servingCellConfigCommon` TDD pattern | Baseline: 5 ms, 7 DL slots, 2 UL slots, 6 DL / 4 UL special-slot symbols |
| `harq.dl_max_rounds`, `ul_max_rounds` | `MACRLCs[0].{dl,ul}_harq_round_max` | 1–4 total attempts, including initial transmission |
| `harq.dl_processes` | `gNBs[0].num_dlharq` | 2, 4, 6, 8, 10, 12, 16 |
| `harq.ul_processes` | `gNBs[0].num_ulharq` | 16 |

HARQ feedback remains enabled. The 64-QAM MCS table is held fixed in both directions, making all accepted MCS indices valid for the selected table. These are scheduler bounds: power constraints and retransmissions can influence the actual MCS; observed values are saved and checked against the cap after warm-up. The scheduler control changes its UL grant behavior, not its PF allocation algorithm. A single UE cannot establish scheduler fairness.

TDD changes require `radio.experimental: true`. Numerology or bandwidth changes additionally require `radio.profile_file`, resolved relative to the input YAML. Its structure is `serving_cell` (the complete field set from the vendored baseline serving-cell configuration) and `ue_center_frequency_hz`. The supplied profile must coordinate PRACH, SSB/CORESET, carrier frequency, and other radio dependencies. The renderer applies requested SCS, bandwidth, and TDD consistently to gNB and UE; it verifies the SSB frequency matches the UE. Static checks do **not** certify alternative radio combinations. There is no automatic fallback to the baseline.

## Python and KPI data

### External online controller API (M3 bridge)

`RanEnvironment` is the Python-facing synchronous client for the versioned
JSON-lines xApp bridge. The FlexRIC xApp forwards KPM reports and submits
cell-wide actions through E2SM-RC; it does not connect directly to the gNB
scheduler. The KPM callback enqueues bounded deep copies, while a worker handles
Python IPC and E2 control. Build the updated FlexRIC image with
`scripts/build-flexric-chunk-image.sh`, then run the six-UE trial and controller
in separate terminals:

```bash
python3 -m ranlab run --config examples/e2-bridge-6ue.yaml
python3 scripts/online_dummy_controller.py --config docs/online_rl/online-controller.yaml --steps 5
```

The external client attaches to a trial already started by the runner. Its
first `reset()` waits for a KPM report newer than the reset request. Another
reset on that listener fails clearly unless the client config opts into
runner-managed mode. With `runner_config` set in
`docs/online_rl/online-controller-managed.yaml`, `reset()` gracefully stops
the owned trial, starts a fresh runner process, and attaches to its first KPM
report. This resets OAI/RF state by restarting the trial containers; it does
not apply the requested seed. Intentional stops are recorded with status
`stopped`, and runner logs are saved under `artifacts/managed-runners/`.

The dummy controller can verify a restart in one process by setting
`--episodes 2`. For example:

```bash
python3 scripts/online_dummy_controller.py \
  --config docs/online_rl/online-controller-managed.yaml \
  --steps 1 --episodes 2 --connect-timeout-s 600 \
  --output "artifacts/online-m3-managed-$(date +%Y%m%d-%H%M%S)"
```

```python
from ranlab import RanEnvironment

with RanEnvironment.from_config("docs/online_rl/online-controller.yaml") as env:
    obs, reset_info = env.reset(seed=42)
    next_obs, info = env.step({
        "dl_max_mcs": 14, "ul_max_mcs": 14,
        "dl_harq_round_max": 3, "ul_harq_round_max": 3,
        "min_grant_prb": 5,
    }, duration_ms=500)
```

The supported controls are currently cell-wide only. An E2 control outcome
with exact values is distinct from slot-level proof of use; current scheduler
instrumentation does not return frame/slot IDs. See
[bridge protocol](docs/online_rl/bridge-protocol.md) and the
[capability matrix](docs/online_rl/capability-matrix.md) before interpreting
this as slot-level synchronization. A live six-UE run completed five external
actions with exact E2 readback and post-action observation windows; see the
[M3 validation record](docs/online_rl/m3-validation.md). Reset still attaches
to a runner-started trial and cannot restart it or apply the seed. The bridge
implementation now maps private `RANLAB.*` values into `ues[].e2.research`
with per-field validity under `ues[].e2.validity`, and the observation
flattener includes those fields in deterministic feature order. That expanded
payload was validated in the later live six-UE run: five actions had exact
readback, and selected MCS confirmed the cap across all six UEs. Frame/slot
identifiers remain unavailable. Reset accepts an optional `timeout_s`, and the
example controller retries only first-report timeouts up to its connection
deadline.

The fixed-action client `scripts/online_dummy_controller.py` records
reset/step data without introducing a neural policy or reward.

```python
import json
from pathlib import Path
from ranlab import run_trial

result = run_trial({"mcs": {"dl_max": 9}})  # or "examples/mcs-cap.yaml"
if result["status"] != "passed":
    raise RuntimeError(result)

for line in (Path(result["artifacts"]) / "kpis.jsonl").read_text().splitlines():
    state = json.loads(line)
    if state["phase"] == "dl_measurement":
        print(state["timestamp"], state["ue_rnti"], state["dl"], state["mac_goodput_mbps"])
```

`run_trial` returns status and artifact locations; invalid input raises `ValueError`, and another active trial raises `TrialError`. Runtime failures return `status: failed` with an error and diagnostic artifacts. CLI failures exit nonzero.

Each trial now emits two analysis-oriented streams: `ue-kpis.jsonl` contains one schema-v2 UE record per gNB MAC-statistics observation, while `cell-kpis.jsonl` contains one schema-v2 aggregate record per aligned statistics cycle. The legacy `kpis.jsonl` remains available for compatibility. UE records include stable logical IDs, RNTI/CU-UE-ID, sync state, radio measurements, MCS/BLER, HARQ totals and valid deltas, MAC bytes, and EWMA goodput. Cell records include active UEs, configured PRB totals, derived per-UE allocation totals where reported, utilization, and aggregate goodput. Missing data is `null`, not zero, and each v2 stream includes availability/count metadata. Partial legacy blocks are retained with `complete: false`. A detected counter decrease starts a new `counter_epoch`; v2 counter deltas are `null` on the first observation or after a reset. Current OAI statistics logs expose UL `NPRB` but not DL allocation, so DL used-PRB and utilization remain `null` until that source is available. Set `scenario.ue_count` to generate multiple UE containers, IMSIs, subscriber rows, traffic namespaces, and aggregate RNTI-keyed KPI records; `examples/awgn-hard.yaml` exercises ten UEs with concurrent 5 Mbps DL/UL application flows.

`ranlab dataset TRIAL... --output dataset.csv` exports a temporal, PCA-ready table rather than one summary row per trial. It emits one row per timestamped UE MAC-statistics observation in the DL or UL measurement phase, repeats the effective active-phase configuration on that row, and joins cell KPIs only when they share the same normalized statistics cycle. The configuration timeline is retained in `config-events.jsonl`; it includes only controls consumed by the renderer or traffic executor, such as MCS/HARQ/scheduler/radio/channel controls and the active direction's offered rate and packet size. The command skips failed trials and reports why each was skipped. Columns are created only for fields actually materialized by selected observations; a value missing in an individual row is blank. This is periodic OAI MAC-statistics fidelity, not frame- or slot-level PHY telemetry.

MAC goodput is OAI's smoothed estimate in Mbps. BLER is OAI's moving estimator. These are distinct from iperf3 receiver throughput, loss, and jitter. The latter are retained in `traffic-summary.json` and original `traffic-*.json` files. Each direction runs a 5-second warm-up followed by 30 seconds measurement at 5 Mbit/s per enabled UE, with each iperf client bound to its UE PDU address and using a dedicated server port. DL runs all UEs concurrently. UL uses bounded two-flow concurrency: each UE has a dedicated external-DN receiver container and traffic-net IP, which starts one one-shot iperf3 server before the phase. This halves the former six-flow serial UL phase while remaining stable on the validated RFsim host. A six-way UL launch caused all control sockets to close during the 30-second phase, so do not raise this limit without a new multi-UE smoke campaign. The original shared external-DN receiver also closes concurrent iperf3 control sockets, so do not collapse these UL receivers back into one container. For UL, receiver results are read from those one-shot servers' JSON logfiles (`traffic-*_ul_*.server.json`) rather than iperf3's `--get-server-output` control response, which also closed during a six-UE phase. Both directions must report positive received bytes, and each measurement phase must provide multiple corresponding MAC records.

The pinned iperf3 3.9 reports uplink receiver data in embedded server JSON. Its server UDP final byte summary can be zero despite successful reception; in that case the harness sums explicit receiver intervals, including the final partial interval. `aggregation` and `receiver_duration_seconds` identify that method and coverage. Sender bytes alone never establish successful delivery.

Artifacts include:

- `requested.json`, rendered gNB/UE/Compose files, and `manifest.json` with hashes, upstream revision, image digests, and radio/thread-mode metadata.
- `doctor.json`, `image-inspect.json`, executed command records, and raw logs from every service. `runtime-config.json` verifies the modem build revision, HARQ process counts, numerology, and TDD against startup logs.
- `phases.json`, traffic JSON, `kpis.jsonl`, mounted-config snapshots, and `result.json`.
- `ue-kpis.jsonl` and `cell-kpis.jsonl` contain the canonical schema-v2 analysis records.
- `config-events.jsonl` records each traffic phase's exact timing and effective active configuration for temporal dataset joins.

## Diagnostics and interpretation

For a failed trial, read `result.json` and the failing service's log first. If a service exits during attachment, the harness reports its exit status and recent log immediately. `compose-ps.json` is captured before cleanup.

The initial failure was `pthread_create(): ret: 11` while the gNB created `MAC_STATS`. Normal-priority scheduling alone did not fix it. OAI calls `mlockall(MCL_CURRENT|MCL_FUTURE)` before creating threads; Docker's finite locked-memory limit allowed the initial lock but prevented subsequent stack allocation. An isolated gNB probe passed thread/PHY initialization with an unlimited `memlock` limit, now set on both modem containers. Removing `SYS_NICE` also selects normal-priority threads for RFsim. These settings do not change host-wide limits or promise hardware real-time performance.

If Docker reports permission denied after setup, restart the WSL login session. Existing processes retain their original group list. If an agent remains in such a process, you can run the acceptance script in your working WSL terminal and let it inspect the artifacts.

Experiments use one stationary UE and the direct RFsim I/Q path. Without
channel.model: awgn, no channel impairment is enabled and near-zero BLER is
possible. Host scheduling affects wall-clock throughput; the output alone
cannot establish field-network performance or compressibility of the general
PHY/L2-to-KPI relationship.

When channel.model: awgn is selected, ranlab enables OAI RFsim's
rfsimulator.[0].options=chanmod at the UE RFsim endpoint and renders the
channelmod section into the generated ue.yaml. The pinned modem build also
uses full-rate RFsim samples; the -E three-quarter-sampling option is
disabled for AWGN because it prevents PBCH decoding with channelmod. The supported
controls are OAI's normalized path loss (ploss_dB) and noise power
(noise_power_dB), plus the channel-model forgetfact and offset parameters.
OAI interprets noise_power_dB as dBFS. ranlab uses the pinned RFsim
transmit reference of -36 dBFS, so channel.snr_db is rendered as
noise_power_dB = -36 - snr_db. This is a nominal RFsim boundary SNR, not a
calibrated received waveform or per-resource-element SNR.

The pinned RFsim/channelmod interface has important limits: it does not
provide a harness-level random-seed control, so channel.seed is recorded for
provenance but cannot make OAI's channel realization deterministic;
ds_tdl is not exposed as a general delay-spread/Doppler interface by this
configuration; and richer TDL, arbitrary tap, Doppler, path-loss trajectory,
and external time-varying channel inputs are not currently wired. Such
parameters must not be interpreted as available RF impairments without a
runtime controller that applies and records them.

## Time-varying RFsim channel profiles

`channel.profile` is now a validated controller contract for time-varying AWGN
impairments. Each point names a traffic phase (`dl_warmup`, `dl_measurement`,
`ul_warmup`, or `ul_measurement`), a non-negative `at_seconds` offset from the
start of that phase, and one or both of `snr_db` and `path_loss_db`. Offsets
must strictly increase within a phase; values inherit the static `channel`
baseline until overridden by a later point. An `snr_db` point derives its
effective RFsim noise power as `-36 - snr_db`.

Profiles require `channel.controller: rfsim_telnet` and the local custom UE
image built with `scripts/build-rfsim-controller-image.sh`. The patch is a
small extension to RFsimulator's existing queued telnet command path; it does
not modify the scheduler or protocol stack. Ranlab starts the controller only
after UE attachment, sends every phase epoch to every UE, and accepts an epoch
only after OAI acknowledges `RFSIM_IMPAIRMENT_APPLIED`. Those confirmations
are stored in `channel-events.jsonl`. The temporal dataset joins each KPI row
to the latest acknowledged event in the same phase, so its dynamic channel
columns describe applied—not merely requested—configuration.

Run `python -m ranlab run --config examples/channel-profile-planned.yaml`
after building the image. `channel-profile.json` remains the requested
schedule; `channel-events.jsonl` is the runtime provenance record.

## Upstream provenance

The configuration and reference source revision is `1c2f4d3c2e68181cdef9f426d161163147ad4b77`. Public image tags were resolved once into architecture-specific immutable digests in `vendor/oai/images.lock.json`; trials never resolve moving tags. `scripts/resolve-images.py` is an explicit maintenance tool, not part of normal execution.

## E2 KPM collection

The optional E2 path uses a separately pinned OAI/FlexRIC build (E2AP v3, KPM v3.00); it does not replace the baseline gNB, core, or UE images. Build the local gNB and Near-RT RIC/xApp images once with:

```bash
scripts/build-e2-images.sh
```

Then run the six-UE collection profile:

```bash
python3 -m ranlab run --config examples/e2-6ue-kpm.yaml
```

The profile adds FlexRIC services to the rendered Compose deployment and configures the gNB's E2 agent. The monitor subscribes to every KPM report style advertised by the OAI node at the pinned 1-second interval. The example also runs two ordered, acknowledged E2SM-RC action epochs while bidirectional DL/UL traffic remains active. The five independent controls are DL/UL MCS caps, DL/UL HARQ retransmission limits, and shared minimum PRB grant. Configure additional epochs under `e2.control.schedule`; every epoch must supply the complete five-value snapshot. `e2.control.settle_seconds` and `measurement_seconds` set the excluded settle and measured windows.

The MAC action is a private Ranlab E2SM-RC Style 2 extension (style 2, action 65000; parameter IDs 65001–65005), not a standardized OAI control. The build script applies the tracked patches in `vendor/e2/` to the pinned OAI and FlexRIC commits and labels both images with the extension revision. Actions are only accepted when runtime discovery confirms the advertised action and all five parameter IDs. The gNB applies a complete snapshot at a scheduler boundary and returns effective values, status, and application time; the xApp fails visibly on a missing acknowledgement or mismatched readback. **M2 cell-wide control is live-validated** with a binding DL MCS cap and a subsequent selected-MCS check for all six UEs. Reproduce it with `python3 -m ranlab run --config examples/e2-m2-6ue-control.yaml`, then `python3 scripts/check_m2_live_control.py <trial-artifact-directory>`. Full results are in the [M2 validation record](docs/online_rl/m2-validation.md). The external Python bridge uses the same E2 path and remains cell-wide. E2 mode remains incompatible with the legacy `online_controller`.

The build also includes experimental private `RANLAB.*` KPM snapshots for scheduler-visible queues and cumulative scheduler counters. **M1 telemetry is validated** for six simultaneous UEs under controlled traffic. The requirement-level audit checks buffer, scheduler, HARQ, resource, delay-histogram, and per-UE evidence against a live capture. Run `python3 scripts/audit_m1_telemetry.py <trial-artifact-directory>` to repeat it. Evidence, counter totals, and measurement limits are recorded in the [M1 validation record](docs/online_rl/m1-validation.md); field semantics are in the [schema dictionary](docs/online_rl/schema-v2.md).

The runner checks image labels against the current ordered OAI and FlexRIC patch digests before starting an E2 trial. Rebuild both images after changing any tracked E2 patch.

The latest requirement-level audit capture used `examples/e2-m1-6ue-ul-crc-stress.yaml`. The earlier `--require-dl-unreliable` result came from a telemetry build that misclassified some DTX as unreliable feedback; it is not evidence of unreliable-feedback events. The corrected capture observed DL ACK/NACK/DTX and UL CRC outcomes, including nonzero failures, with retransmission resource use and terminal failures in both directions. Independent delay ground truth and an observed RLC bearer reestablishment remain follow-up checks, not M1 acceptance requirements. UL arrivals are unavailable, and candidate-opportunity counts are not physical-slot counts.
Run `python3 -m ranlab.m1_validation <trial-artifact-directory>` to compare per-UE E2 RLC arrival counters against the corresponding traffic captures using each UE's logged RNTI.
The scenario enables `scenario.sequential_attach`, which waits for each UE's registration and data-path ping before starting the next UE. The default remains parallel attachment.

To repeat a completed trial from its artifact, run `python3 -m ranlab replay artifacts/<trial-id>`. Replay verifies that `requested.json` matches the source manifest's recorded SHA-256 and normalized configuration before starting a new trial. The new artifact gets `replay.json` linking source and replay IDs and declaring the matched input hash. This reproduces declared configuration and pinned runtime inputs; RF/protocol state, scheduler decisions, attach timing, host timing, and packet outcomes remain nondeterministic. Existing low-load, multi-UE contention, and heterogeneous channel/traffic profiles are individually selectable under `examples/`; a replay is a new trial, not restoration of an earlier live episode.

Artifacts include `near-rt-ric.log`, `kpm-xapp.log` (including action request/ack/readback and timing evidence), `oai-gnb.log`, `e2-control-events.jsonl`, and raw decoded `e2-indications.jsonl`. `ue-kpis.jsonl` and `cell-kpis.jsonl` contain the E2-derived schema-v2 records used by existing analysis commands; unavailable KPIs remain null. The gNB-log-derived equivalents are retained separately as `gnb-ue-kpis.jsonl` and `gnb-cell-kpis.jsonl`. UE identifiers in E2 records preserve the RAN UE ID and use a stable per-run logical ordering; RNTI is null because this KPM report does not carry it. A scheduled-action run is marked successful only if all requested epochs are acknowledged with exact readback and KPM indications overlap the measurement windows.

The implementation adapts the [OAI RFsimulator deployment](https://github.com/OPENAIRINTERFACE/openairinterface5g/tree/1c2f4d3c2e68181cdef9f426d161163147ad4b77/ci-scripts/yaml_files/5g_rfsimulator). Controls and measurements follow its [MAC guide](https://github.com/OPENAIRINTERFACE/openairinterface5g/blob/1c2f4d3c2e68181cdef9f426d161163147ad4b77/doc/MAC/mac-usage.md) and pinned source. Vendored files retain their upstream license notices; see `vendor/oai/LICENSE`. Test statistics taken from the MAC guide are parser fixtures, not captured local measurements.

## Online RL interface status

The E2 integration includes scheduled trials and a live external Python request bridge for cell-wide controls. By default, `reset()` attaches to the current runner trial; the optional runner-managed mode restarts the trial and has been live-validated. Per-UE actions are unavailable. Initial six-UE join events are live-validated; departure and reattachment transitions are unit-tested but not yet live-validated. Six-UE and ten-UE Python observation/control runs have passed, including selected-MCS cap effects. The old `online_controller` uses a local gNB telnet path and is not an E2 bridge. See the [architecture inventory](docs/online_rl/architecture.md), [capability matrix](docs/online_rl/capability-matrix.md), and [M5 validation record](docs/online_rl/m5-validation.md) for evidence and remaining work.

`python3 scripts/online_dummy_controller.py --config docs/online_rl/online-controller.yaml` provides a fixed scripted external policy and writes observations and action receipts through the bounded online logger. The script checks bridge-advertised capabilities before submitting actions.

For the ten-UE online scalability run, start `python3 -m ranlab run --config examples/e2-bridge-10ue.yaml`, then in a second terminal run `python3 scripts/online_dummy_controller.py --config docs/online_rl/online-controller-10ue.yaml --steps 5 --output "artifacts/online-m3-10ue-$(date +%Y%m%d-%H%M%S)" --connect-timeout-s 600`. The matched ten-UE image build and live result are recorded in [m3-validation.md](docs/online_rl/m3-validation.md).

Six-UE contention and heterogeneous offered-rate trials, a changing channel-profile trial, and config-verified artifact replay have passed live runs. Their traffic, KPM, telemetry-audit, and replay-provenance evidence is in the [M4 validation record](docs/online_rl/m4-validation.md). The changing-channel and heterogeneous-rate cases were validated as separate trial profiles. The separate M3 live Python API evidence is in [m3-validation.md](docs/online_rl/m3-validation.md).

For deterministic masked feature vectors from existing schema-v2 records, use `ranlab.ObservationFlattener` across a stream (call `reset()` between episodes) or `ranlab.flatten_observation()` for a single snapshot. Missing and padded fields have value `0.0` only with a false validity mask; the mask must be applied by consumers. This utility is an observation adapter, not a live simulation client.

`ranlab.OnlineLog` provides bounded asynchronous JSONL logging for online observations and action receipts. It stores separate cell, UE, and action files and reports dropped submissions when its queue is full. It is independent of the existing offline trial export and does not itself provide a live bridge; see the [schema dictionary](docs/online_rl/schema-v2.md).

The live bridge maps E2 UE IDs to episode-local IDs and forwards join, departure, and same-E2-ID reattachment events. Initial six-UE join forwarding is live-validated; departure and reattachment transitions are unit-tested and remain to be demonstrated in RFsim. Departure is debounced across two missing reports. A different E2 UE ID does not prove subscriber continuity. See the [bridge protocol](docs/online_rl/bridge-protocol.md) and [capability matrix](docs/online_rl/capability-matrix.md).
