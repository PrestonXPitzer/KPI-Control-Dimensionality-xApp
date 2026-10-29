# M1 telemetry validation record

## Six-UE heterogeneous DL smoke, 2026-10-29

- Build: `scripts/build-e2-images.sh` completed with E2AP V3 and KPM V3.00.
  OAI patch digest `4f8f68bbb391`; FlexRIC patch digest `0e4f47115d00`.
- Trial: `python3 -m ranlab run --config examples/e2-m1-6ue-traffic.yaml`.
  Artifact directory: `artifacts/ranlab-20261029-234841-6edab01f` (local,
  generated and excluded from Git). Result: passed and clean teardown.
- `python3 scripts/check_m1_telemetry.py <artifact-directory>` passed. It found
  six UE contexts in the same KPM report, 38 DL measurement samples per UE,
  nonzero new-grant deltas for each UE, and changing RLC queues for all six.
- `python3 -m ranlab.m1_validation <artifact-directory>` passed: each service's
  logged RNTI matched one E2 RNTI/generation, and RLC arrival counters tracked
  the corresponding iperf receiver bytes. Arrival/receiver ratios ranged from
  1.0259 to 1.0261. These quantities differ in layer and measurement window;
  the comparison is correlation evidence, not byte-for-byte equivalence.
- All six UEs emitted valid HOL samples during DL traffic. Peak reported HOL
  ages ranged from about 12 ms to 10.1 s; peak DRB 1 RLC queue sizes ranged
  from 3,330 to 9,632,652 bytes. This does not establish delay accuracy.

A preceding parallel-attachment run (`ranlab-20261029-234347-bd67a72c`) failed
before its traffic phase: one UE's UPF session lacked a downlink rule and the
AMF reported a missing SMF session URI. The successful run used sequential
attachment and checked each UE's data path before starting the next one.

This validates only the measured subset under one traffic and channel setup.
M1 is **not complete**: among other gaps, the source lacks detailed MCS
distributions, and the newly added distinct DL ACK/NACK/DTX counters are not
yet live validated. Several HARQ and arrival
semantics, percentile delay, and independent bearer lifecycle/reset tracking.
UL traffic and impaired-link feedback need controlled live validation. The
Python online bridge and M2 controls are separate, still-unfinished work.
