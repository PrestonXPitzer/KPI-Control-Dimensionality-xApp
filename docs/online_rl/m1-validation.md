# M1 telemetry validation record

## Six-UE heterogeneous DL with MCS and delay histograms, 2026-10-30

- Build: `scripts/build-e2-images.sh` completed from the pinned OAI and FlexRIC
  revisions. OAI patch digest `84be61e559a0`; FlexRIC patch digest
  `071b0f18b5f7`. The runner verified both image labels against these digests.
- Trial: `python3 -m ranlab run --config examples/e2-m1-6ue-traffic.yaml`.
  Artifact directory: `artifacts/ranlab-20261030-032942-fe913f12` (local and
  excluded from Git). Result: passed and stack teardown completed.
- `python3 scripts/check_m1_telemetry.py <artifact-directory>` passed for six
  simultaneous UE contexts. Each had 35 valid measurement intervals, changing
  DRB 1 queue samples, actual grants, and delay-histogram counts. In every
  valid interval, the sum of all 32 DL and UL MCS bins equaled the sum of the
  four round grant counters in that direction, including retransmission grants.
- Across the measured intervals, each UE reported 6,527–9,906 DL grants,
  581–653 UL grants, and 14,676–57,091 completed-SDU delay-bin counts. These
  counts prove the new distributions reached Python; they do not establish
  accuracy against an independent delay clock. The DL traffic profile was
  heterogeneous at 2, 4, 5, 6, 8, and 8 Mbps.
- `python3 -m ranlab.m1_validation <artifact-directory>` passed for all six
  service RNTIs. Per-UE RLC arrival bytes tracked the corresponding iperf
  receiver bytes with ratios 1.0618–1.0621. This is correlation across
  different layers and windows, not byte-for-byte equivalence.
- DL HARQ outcomes were mostly ACKs; two UEs each had one NACK. Their grant
  histograms exceeded resolved feedback by 13 and 14 grants respectively,
  demonstrating that outstanding grants remain unresolved instead of being
  counted as successes. This nominal high-SNR run did not exercise DTX,
  unreliable feedback, or a final transport-block discard path.

## Final HARQ counters captured, 2026-10-30

- Build: OAI patch digest `ec5d9bdbfb2f`; FlexRIC patch digest
  `071b0f18b5f7`. The build completed, and the runner accepted both image
  labels against the current patch fingerprints.
- Trial `ranlab-20261030-034526-658fffc8` collected 274 E2 indications and 240
  valid DL measurement intervals across six UEs. All six configured iperf
  receiver flows completed near their offered DL rates. `DlFinalFailure` and
  `UlFinalFailure` were present in every measured UE record, and each observed
  zero. The derived completion-only final-failure ratio was 0.0 where a
  completed-TB denominator existed. This verifies compilation, KPM transport,
  and Python decoding; it does not exercise a terminal abort or verify a
  nonzero ratio.
- `result.json` is **failed** solely because `docker compose down` timed out
  after 120 seconds while removing the stack. Do not count this as a passed
  run. The command set could no longer reach the local Docker API afterward:
  group membership and socket access were correct, but `_ping`, `docker info`,
  and `docker ps` timed out. A clean run and teardown are still required after
  Docker recovers.
- The bidirectional profile uses `examples/e2-m1-6ue-bidirectional.yaml`; the
  live results are recorded below.

## Six-UE bidirectional BSR and CRC telemetry, 2026-10-30

- Trial `ranlab-20261030-035858-cbdd940e` used
  `examples/e2-m1-6ue-bidirectional.yaml`; `result.json` reports `passed` and
  the stack shut down cleanly.
- `python3 scripts/check_m1_telemetry.py <artifact-directory> --require-ul`
  passed. All six UEs had 31 valid BSR estimate and age samples, changing DL
  queues, 565–598 UL grants, 566–598 UL CRC outcomes, and positive UL receiver
  bytes. Each UL flow delivered about 7.5 MB during the 30-second measurement.
- `python3 -m ranlab.m1_validation <artifact-directory>` passed for all six
  service RNTIs. RLC DL arrival/receiver-byte ratios were 1.0396–1.0430; this
  remains correlation across layers and measurement windows.
- This validates nominal BSR, UL grant, and UL CRC counter transport under
  independent simultaneous DL/UL flows. It does not exercise an UL CRC failure
  or a terminal HARQ discard.

- `examples/e2-m1-6ue-harq-stress.yaml` adds a post-attach impairment profile
  and two-attempt HARQ limit. It is intended to exercise terminal outcomes;
  use `--require-ul --require-final-failure` and treat a failed gate as no
  terminal-failure evidence. The configured RFsim SNR remains distinct from
  measured SINR. This profile also has not yet been run.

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

These trials validate measured subsets under nominal and one-way traffic and
channel setups. M1 is **not complete**. The live evidence now covers MCS grant
distributions, nonempty RLC delay histograms, nominal ACK/NACK accounting, and
BSR/UL grants/CRC outcomes during simultaneous traffic. DTX/unreliable
feedback, UL CRC failures, and terminal HARQ discard remain unvalidated.
Independent timing ground truth for delay bins and RLC bearer reestablishment
within a MAC UE generation also remain open. Keep unobservable UL arrivals
unavailable. The Python online bridge and M2 controls are separate,
still-unfinished work.
