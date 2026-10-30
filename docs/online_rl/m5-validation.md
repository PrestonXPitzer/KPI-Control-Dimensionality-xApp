# M5 final validation record, 2026-10-30

## Checks completed

- `python3 -m unittest discover -s tests -v`: **139 passed, 2 optional skips**.
- `python3 -m ranlab validate --config examples/baseline.yaml`: **valid**.
- `python3 -m ranlab doctor`: all required host checks passed; Docker 29.9.2
  and Compose 5.6.1 are available.
- `python3 -m ranlab run --config examples/e2-m2-6ue-control.yaml`:
  **passed** as trial `ranlab-20261030-163315-bd0fff78`, with six UEs and 74
  E2 KPM indications. `python3 scripts/check_m2_live_control.py
  artifacts/ranlab-20261030-163315-bd0fff78` passed every check: exact
  scheduler readback and selected DL MCS 20 to 4 for all six UEs.
- The latest M3 live bridge run is recorded in `m3-validation.md` and includes
  six live initial-join events and four acknowledged Python actions.

## Legacy RFsim smoke failure

The documented full sequence, `python3 scripts/acceptance.py`, stopped at its
first baseline trial. A direct baseline retry and the next MCS-cap profile
failed at the same point:

| Profile | Trial | Result |
|---|---|---|
| baseline | `ranlab-20261030-162835-57a1f658` | Failed before UE registration; zero KPM records |
| baseline retry | `ranlab-20261030-163056-1c765690` | Same failure; zero KPM records |
| mcs-cap | `ranlab-20261030-163750-b82c56e5` | Same failure; zero KPM records |

Each `result.json` reports `No progress waiting for oai-nr-ue registration,
PDU session, and tunnel address for 45s`. Captured logs show that the gNB
connected to the AMF and the UE opened its RFsim TCP connection to the gNB, but
the UE repeatedly failed PBCH decode and never registered. Docker, SCTP, host
resource, and baseline static-configuration checks passed. The required RFsim
compatibility path therefore remains unvalidated; the scheduler and HARQ
profiles and final baseline repeat were not reached by the acceptance script.

The live E2 M2 trial passed in the same environment. That separates the
successful patched E2 control path from the failing stock-image legacy path,
but it does not identify the root cause. Preserve the failed artifacts above
and investigate the legacy stock OAI gNB/UE RFsim synchronization before
claiming M5 complete. Once corrected, rerun the entire five-trial acceptance
sequence and verify the legacy `kpis.jsonl` stream in its passed baseline
artifact.

## M5 status

**M5 is not yet validated.** Unit, configuration, host, and live E2 control
checks passed. The full legacy smoke/compatibility acceptance is blocked at
stock-image RFsim synchronization, so a complete acceptance report must wait
for a passing end-to-end sequence. The capability matrix records the current
feature evidence and known limitations.
