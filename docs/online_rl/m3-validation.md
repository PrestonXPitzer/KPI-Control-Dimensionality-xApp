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
Ten-UE online operation is also unverified. Separate static M4 traffic,
channel-profile, and replay validation is recorded in `m4-validation.md`.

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

The saved online logs are in `artifacts/online-m3-telemetry-6/`. Runner-managed
restart/reset, live UE lifecycle events, and ten-UE online operation remain
unverified.
