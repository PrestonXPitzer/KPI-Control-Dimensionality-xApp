# M2 live control validation record

## Six-UE cell-wide DL MCS cap over E2, 2026-10-30

- Profile: `examples/e2-m2-6ue-control.yaml`. It applies an initial cell-wide
  cap of 20, then lowers the DL cap to 4 while six UEs run bidirectional UDP
  traffic at 50 kbps each. The actions use private Ranlab E2SM-RC Style 2,
  Action 65000, over E2. They are loaded into the xApp before the trial; this
  is not a live Python request socket.
- Build: OAI revision `3ee895378d7d0f50120c6912d99ac0338d894161`, OAI patch
  digest `93a01fe34505`; FlexRIC revision
  `18c3325091ad6890a706ebb2bba38d3c0fb741e5`, patch digest `071b0f18b5f7`.
- Trial: `artifacts/ranlab-20261030-133523-0336933c`. `result.json` reports
  `passed`, collected 78 E2 indications, and records clean runner teardown.
  All 12 per-UE DL/UL traffic flows completed with nonzero receiver bytes and
  zero reported loss.
- `kpm-xapp.log` records discovery of Style 2 / Action 65000. The `baseline-cap`
  request returned status 0 and exact effective-value readback (DL/UL MCS 20,
  HARQ limits 3, minimum grant 5 PRBs). `binding-dl-cap` returned status 0 and
  exact readback of the same snapshot except DL MCS cap 4. Each action has
  requested, acknowledged, and scheduler-applied timestamps. The runner stored
  both action outcomes and measurement windows in `e2-control-events.jsonl`.
- `python3 scripts/check_m2_live_control.py <trial-directory>` passed all
  checks. In the baseline window, every UE had ten actual DL MCS observations
  between 17 and 20. In the post-application window, every UE had eleven
  observations and every selected DL MCS was 4. The proof is the gNB's actual
  selected-MCS KPM field after the action's scheduler-side application time,
  not a comparison of requested values or throughput.
- A first exploratory trial used 2 Mbps per UE with the same cap transition.
  The E2 acknowledgements/readbacks and MCS effect were present, but the run
  failed because a reverse DL iperf client timed out. That artifact is excluded
  from success evidence; the committed profile uses the lower load and passes
  the full run and teardown.

## M2 milestone result

**M2 is validated for the currently supported cell-wide MAC snapshot.** The
E2 service model registers the private action, validates a complete bounded
snapshot, applies it under the MAC scheduler lock at a scheduler boundary,
returns effective values/status/application time, and the six-UE end-to-end
trial confirms the cap in subsequent scheduler-selected MCS values.

The existing xApp consumes preloaded action schedules and serializes requests.
The external Python-to-xApp listener, runtime request queue and duplicate or
stale request protocol are not implemented; they remain for M3 integration.
Per-UE priority/weight and MCS actions are also unsupported. The action remains
a cell-wide research extension, not a standardized E2SM-RC control style.
