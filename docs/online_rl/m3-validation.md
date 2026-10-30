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

The current bridge observation is intentionally narrower than the private M1
telemetry schema: per UE it forwards DL/UL goodput, PRB percentage, and mean
RLC SDU delay; cell state includes active UE count and aggregate goodput.
Channel values are configured inputs, and measured SINR is explicitly
unavailable. Private `RANLAB.*` queue, HOL, BSR, HARQ, scheduler-decision,
and resource counters are not yet forwarded by this bridge. The bridge also
does not forward actual selected MCS or frame/slot identifiers, so the M3 run
proves E2 action acknowledgement and effective-value readback, not a selected-
MCS effect or slot-level timing.

The UE keys in this run were derived from RAN UE IDs. The bridge does not yet
publish authoritative UE join/departure and reattachment events; the live
identity lifecycle is therefore not validated. Ten-UE online operation is
also unverified. Separate static M4 traffic, channel-profile, and replay
validation is recorded in `m4-validation.md`.
