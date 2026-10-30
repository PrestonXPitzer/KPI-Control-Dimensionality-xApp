# M4 scenario and replay validation record

## Live six-UE heterogeneous channel profile replay, 2026-10-30

- Replayed source artifact `artifacts/ranlab-20261030-053112-1abd03f9` with
  `python3 -m ranlab replay ...`. The source used six UEs with concurrent
  2 Mbps DL and UL traffic and an UL measurement channel profile. The source
  config hash matched before replay. Its older normalized channel-profile
  representation was migrated to the current config form; the replay metadata
  confirms normalized inputs match and lists the migration.
- Replay artifact: `artifacts/ranlab-20261030-134844-d5e2526d`. `result.json`
  reports `passed`, six UE IPs, 454 E2 KPM indications, 1,362 per-UE KPM
  records, and all 24 warmup/measurement traffic flows with nonzero receiver
  bytes. The requirement-level M1 telemetry audit also passed on this replay.
- `replay.json` links source and replay IDs, records identical config hashes,
  and marks RF/protocol, scheduler, host, and packet timing as nondeterministic.
  Compose teardown completed and the runner returned normally.

## Live six-UE heterogeneous DL contention replay, 2026-10-30

- Replayed `artifacts/ranlab-20261030-032942-fe913f12`, which offers 2, 4, 5,
  6, 8, and 8 Mbps DL to six UEs concurrently. Replay artifact:
  `artifacts/ranlab-20261030-135452-83f6b13b`.
- `result.json` reports `passed`, six UEs, 236 E2 indications, and 708 UE
  records. Each UE completed its warmup and measurement flow. Measurement
  receiver rates were approximately 2, 4, 5, 6, 8, and 8 Mbps; the two 8 Mbps
  flows reported 0.017% and 0.014% loss. `scripts/check_m1_telemetry.py` and
  `python3 -m ranlab.m1_validation <artifact>` passed; per-UE RLC arrival to
  receiver-byte ratios were 1.0625–1.0627.
- `replay.json` records matching source/replay config hashes and no schema
  migration. Runner teardown completed normally.

## M4 result and boundary

**The six-UE contention, heterogeneous traffic, channel-profile, stable E2
logging, and config-verified replay paths are live-validated.** The channel
profile replay and heterogeneous offered-rate replay are separate profiles;
this record does not claim they were combined in one run. Configured RFsim
channel values are settings, not measured SINR. These are finite trial
episodes. A separate M3 trial has now validated the live Python-to-xApp bridge,
five Python-driven E2 actions, and post-action observation timing; see
`m3-validation.md`. Runner-managed restart/reset, private M1 telemetry in
bridge observations, and selected-MCS reporting through the bridge remain M3
gaps.
