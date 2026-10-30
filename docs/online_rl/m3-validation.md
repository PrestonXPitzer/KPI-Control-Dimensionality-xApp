# M3 Python environment validation record

## Live six-UE external-controller run, 2026-10-30

Trial `ranlab-20261030-143333-3a559646` was started with
`python3 -m ranlab run --config examples/e2-bridge-6ue.yaml`; an independent
process ran `scripts/online_dummy_controller.py --config
docs/online_rl/online-controller.yaml --steps 5`. The runner returned
`status: passed`, collected 174 E2 KPM indications, 522 per-UE KPM records,
and completed all 12 DL/UL traffic flows. Compose teardown completed and no
active trial remained.

The external controller's persisted JSONL files are in
`artifacts/online-m3-dummy-3/`: six cell observations (reset plus five steps),
36 per-UE rows (six UEs per observation), and five action records. All six
reported UEs were present in every bridge observation. The five actions
alternated the cell-wide DL MCS cap 20, 4, 20, 4, 20. For every step:

- The E2 request was acknowledged and the scheduler extension reported
  application confirmed.
- `applied_action` exactly matched both the Python request and E2 effective
  readback.
- The returned observation interval began 1,984.781, 1,989.503, 1,989.125,
  1,000.308, and 987.746 ms after the respective effective timestamp. Each
  therefore exceeds the requested 500 ms post-application duration.
- Observation start/end metadata matched the persisted cell observation.

Recheck the saved artifacts with:

```bash
python3 -m ranlab validate --config examples/e2-bridge-6ue.yaml
python3 -m unittest discover -s tests -p 'test_online_bridge.py' -v
python3 -m unittest discover -s tests -p 'test_config.py' -v
```

The first command validates configuration, not the already completed live
trial. The JSONL and `result.json` files above are the live evidence.

## Boundaries

`reset()` attaches to a fresh report from a trial that the runner has already
started. It does not restart OAI, UEs, RFSim, queues, or traffic, and it does
not apply its optional seed. A second reset on the same bridge is rejected;
the caller must stop and restart the trial externally. The live run therefore
validates attach/reset, fresh `observe()`, repeated `step()`, and `close()`,
but not runner-managed restart-based reset.

This completed run's bridge observation was narrower than the private M1
telemetry schema. The later follow-up below validates the expanded private
payload. Channel values are configured inputs, and measured SINR is explicitly
unavailable. The bridge does not report frame/slot IDs, so these runs do not
prove slot-level timing.

The UE keys in this run were derived from RAN UE IDs. The expanded payload
also includes the current numeric RNTI and MAC UE generation under
`e2.research`, but does not publish authoritative join/departure or
reattachment events; full live identity lifecycle remains unvalidated.
Ten-UE online operation was still unverified at this point. Separate static
M4 traffic, channel-profile, and replay validation is recorded in
`m4-validation.md`.

## Expanded telemetry follow-up attempt, 2026-10-30

Trial `ranlab-20261030-145010-b3e8533b` used an image containing the expanded
private-measurement bridge patch. Its xApp logs contain repeated
`RANLAB_BRIDGE_REPORT` entries, but the trial ended with
`Online xApp produced no acknowledged E2SM-RC action`; the external controller
timed out waiting for a fresh report during initial reset. This attempt is not
counted as end-to-end M3 validation. Reset now accepts a bounded wait timeout,
can be retried until the first successful attach, and the dummy controller
retries only a fresh-report timeout. The controller `close` request now
acknowledges the client without closing the shared broker. The successful
follow-up run below validates these changes.

## Live six-UE expanded telemetry and control run, 2026-10-30

Trial `ranlab-20261030-145741-da630b6f` passed with six attached UEs,
172 E2 KPM indications, 516 per-UE KPM records, and clean Compose teardown.
An independent `scripts/online_dummy_controller.py` process attached with
`reset()`, logged six cell observations (initial plus five steps), 36 UE rows,
and five actions, then closed normally. Each UE row contained all 134 mapped
private research measurements and matching per-field validity. Across the
persisted rows, unavailable measurements were null and had a false validity
flag; the flattener regression test also verifies that a numeric value with a
false validity flag is masked.

All five actions were E2-acknowledged with exact scheduler readback. For each
step, the returned observation began 988–1,995 ms after the effective
timestamp, exceeding the requested 500 ms. The observations exposed actual
`dl_last_mcs` values: the two cap-4 actions were followed by MCS 4 for all six
UEs, while cap-20 actions returned values at or below 20. This directly
confirms the bridge forwarded the selected-MCS telemetry needed to observe the
control effect. Frame/slot synchronization remains unavailable. The latest
trial demonstrates first-report retry and close behavior in operation; a
second controller attaching after close is covered by a broker unit test.

The saved online logs are in `artifacts/online-m3-telemetry-6/`.

## Live ten-UE online scalability run, 2026-10-30

Two initial attempts exposed separate E2AP size limits. Trial
`ranlab-20261030-150544-f02a18b2` confirmed ten gNB UE contexts but aborted in
the gNB E2AP encoder when a private Format-3 indication exceeded its 32 KiB
output buffer. Trial `ranlab-20261030-152158-781a3523` used a 1 MiB encoder
buffer and registered all ten UEs, but the near-RT-RIC exited with code 139
after KPM subscriptions. The receiver used a fixed 32 KiB SCTP buffer. These
failed attempts are retained as diagnostics and are not counted as passed
trials.

The encoder and SCTP receive buffers now both allow 1 MiB, and the OAI build
cache key includes the FlexRIC patch digest so changes to the nested FlexRIC
source cannot silently reuse stale OAI build output. The resulting image was
used by trial `ranlab-20261030-153723-8e0c98ad`, which passed and completed
clean Compose teardown. It recorded 176 E2 KPM indications, 880 per-UE
records, and 176 cell records. The runner manifest labels confirm the pinned
OAI/FlexRIC revisions and updated FlexRIC patch digest `d78ac25a0d87`.

An independent controller process logged six cell observations (reset plus
five steps), 60 per-UE rows, and five action receipts under
`artifacts/online-m3-10ue-receiver-fix-rerun/`. Every cell observation
reported ten active UEs; each observation contained ten UE rows, each with
134 private research values and 134 validity flags. All five controls were
E2-acknowledged and scheduler-readback confirmed, with exact requested/applied
action equality. Each returned interval began after the reported effective
timestamp. The two cap-4 actions were followed by `dl_last_mcs` 4 for all ten
UEs; cap-20 observations remained at or below 20.

Ten-UE attach, observation, control, telemetry transport, and teardown are
live-validated. Departure and reattachment transition events remain unverified
in RFsim.

## Runner-managed reset and shutdown, 2026-10-30

With `docs/online_rl/online-controller-managed.yaml`, one controller process
called `reset()` twice using `--episodes 2`. It produced fresh trial IDs
`ranlab-20261030-154812-8aba0780` and
`ranlab-20261030-155258-9607c58d`, with different bridge episode IDs. Each
trial returned a six-UE reset observation and one applied action with E2
acknowledgement and scheduler readback. The first reset stopped the first
trial before starting the second; both old-runner `result.json` files were
tagged `failed` because intentional interruption was not yet distinguished
from an error, but both have no `cleanup_error`, and all containers were
removed before the next trial started.

Managed stop status was then verified with trial
`ranlab-20261030-155813-85319e1b`. After one applied action, controller
`close()` interrupted the owned trial; its `result.json` records
`status: stopped`, no cleanup error, and no remaining Docker containers. This verifies
the runner's explicit stop path. The seed argument remains unapplied and is
reported as such by the bridge. Runner output is retained in
`artifacts/managed-runners/`.

## Live UE identity event forwarding, 2026-10-30

The updated FlexRIC and gNB images were built from the pinned revisions; their
patch digests are `93a01fe34505` (OAI) and `54ef5f7c7001` (FlexRIC). The broker
now retains lifecycle events by report sequence so an external controller
attaching after UE registration does not miss the initial joins. This fixes a
race observed in trial `ranlab-20261030-161638-d649fdd0`, where the latest
report replaced initial join events before reset attached.

Rerun trial `ranlab-20261030-162039-41738e9c` exercised the updated code with
six live UEs and the runner-managed controller. The controller logged five
observations, 30 UE records, and four actions in
`artifacts/online-m3-lifecycle-integration-rerun/`. The reset observation
contained six `joined` events with distinct episode-local logical IDs, even
though the broker had already received earlier reports. The four actions were
E2 acknowledged and applied. Cell observations reported six active UEs
throughout. The trial was intentionally stopped by `close()` and recorded
`status: stopped`; this validates live initial join forwarding and managed
shutdown, not live departure or reattachment transitions. Those two event
types remain covered by broker unit tests, including the two-report departure
debounce and same-E2-ID generation increment.
