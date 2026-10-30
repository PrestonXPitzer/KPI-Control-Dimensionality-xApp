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

## Six-UE impaired-link terminal HARQ validation, 2026-10-30

- Trial `ranlab-20261030-042331-f3e26c86` used
  `examples/e2-m1-6ue-harq-stress.yaml`. `result.json` reports `passed` with
  `cleanup_error: null`. A preceding run at -50 dB failed its DL iperf phase
  before telemetry validation; it is not counted as evidence. The committed
  profile uses -40 dB, a tested traffic boundary.
- `channel-events.jsonl` records the -40 dB AWGN impairment actually applied
  to all six UEs in both directions during measurement. This is configured
  RFsim channel state, not measured instantaneous SINR.
- `python3 scripts/check_m1_telemetry.py <artifact-directory> --require-ul
  --require-final-failure` passed. Six simultaneous UE contexts each had 43
  valid intervals, valid BSR samples, UL grants and CRC outcomes, and positive
  UL receiver bytes (about 7.5 MB per UE). MCS-bin totals matched grant-round
  deltas in DL and UL, and every UE had a nonempty DL RLC delay histogram.
- The run observed one terminal DL HARQ discard for UE record RAN UE ID 4,
  RNTI 26693. Its completion-only final-failure ratio in the interval was
  0.00658. The other five UE records had no terminal DL failure; no UL terminal
  failures were observed. This validates a nonzero terminal-failure path and
  its completed-only denominator under this profile.
- This run does not validate UL CRC failures, DL DTX/unreliable feedback, or
  independent delay-bin accuracy. It also does not validate RLC bearer reset
  tracking within one MAC UE generation.

## Six-UE UL CRC failure and DL DTX validation, 2026-10-30

- Rebuilt the E2 images after correcting the DL feedback classification in OAI
  patch digest `d638c03226c4`. Upstream OAI marks PUCCH 0/1 DTX with
  `harq_confidence == 1`; the prior patch had classified `harq_value == 2` as
  DTX and therefore mislabeled some confidence events as unreliable feedback.
- Trial `ranlab-20261030-050454-5586def2` used
  `examples/e2-m1-6ue-ul-crc-stress.yaml`, which keeps DL at nominal channel
  conditions and applies -44 dB AWGN only during the UL measurement phase.
  `result.json` reports `passed`; teardown completed cleanly.
- The channel event record confirms the UL-only impairment was applied. All
  six UL receiver flows completed at approximately 2 Mbps, with about 7.5 MB
  received per UE. E2 collected 454 indications and the RLC arrival/traffic
  validation command passed.
- `python3 scripts/check_m1_telemetry.py <artifact-directory> --require-ul
  --require-ul-crc-failure --require-dl-dtx --require-final-failure` passed.
  It observed 26 UL CRC failures: UE contexts 1–6 reported 7, 6, 1, 3, 5, and
  4 failures. It also observed two DL DTX events, one each for UE contexts 3
  and 5, plus six terminal DL and eleven terminal UL HARQ failures across the
  capture. No unreliable feedback events were observed in this corrected run.
- The earlier `ranlab-20261030-044428-6b784201` capture used the old
  classification and is not evidence for DTX or unreliable-feedback counts.
- The -42 dB profile retained all flows but produced no CRC failures. A -45 dB
  probe did produce failures but lost UE6's UL data path, so it failed the
  trial and is excluded from validation evidence.

## Requirement-level M1 audit with RLC bearer generation, 2026-10-30

- Build: `scripts/build-e2-images.sh` completed from OAI revision
  `3ee895378d7d0f50120c6912d99ac0338d894161` with gNB patch digest
  `93a01fe34505`; the FlexRIC patch digest remained `071b0f18b5f7`.
- Trial: `python3 -m ranlab run --config
  examples/e2-m1-6ue-ul-crc-stress.yaml`. Artifact directory:
  `artifacts/ranlab-20261030-053112-1abd03f9`. Result passed and the runner
  collected 458 E2 indications before clean teardown.
- The command `python3 scripts/audit_m1_telemetry.py <artifact-directory>`
  passed every requirement check. Every UE had 31 complete DL measurement
  intervals, simultaneous reporting, changing DL queue and queue deltas,
  valid HOL samples, nonempty delay histograms, BSR values and ages, outstanding
  TB snapshots, actual DL/UL MCS and table values, and complete scheduler,
  HARQ, PRB/PRB-symbol, and TB-byte counters. The per-UE RLC bearer-generation
  values were 4, 8, 12, 16, 20, and 24, each stable across its capture.
- Per-interval MCS-bin sums matched grant-round counts in both directions.
  Candidate-opportunity and eligible-not-scheduled deltas were available and
  nonnegative. All six UEs had nonzero queue growth, HOL observations, and
  DL/UL receiver traffic. `python3 -m ranlab.m1_validation <artifact-directory>`
  also passed: RLC arrivals tracked each UE's DL receiver bytes, with ratios
  from 1.0588 to 1.0621.
- Across the complete capture, the audit observed 83,724 DL feedback successes,
  368 NACKs, six DTX events, 19 UL CRC failures, 10 terminal DL failures, and
  eight terminal UL failures. It observed DL retransmission usage of 20,535
  PRB-symbols and 35,595 TB bytes, and UL retransmission usage of 3,592
  PRB-symbols and 11,913 TB bytes. Initial resolved failure rates were 0.435%
  DL and 0.0217% UL; resolved terminal failure rates were 0.0119% DL and
  0.0158% UL. These are resolved-event ratios, not same-cohort estimates of
  transmissions made in the reporting interval.
- The manifest recorded 2 Mbps offered DL and UL per UE and the PF scheduler
  policy. Per-UE weights were not configured or applied by this profile. UL
  arrival bytes remain unavailable. Opportunity counts are scheduler
  candidate-collection visits, not every physical slot. Delay bins have no
  independent timing reference, and this run did not trigger an RLC bearer
  reestablishment; synthetic interval tests cover generation-change
  invalidation. These are stated measurement limits, not unmet M1 criteria.

## M1 milestone result

**M1 is validated** against the original milestone criteria: scheduler,
buffer, HARQ, and resource telemetry were observed under controlled six-UE
traffic, values changed across measurement intervals, and all six UE contexts
remained separated through traffic and E2 identity checks. The
requirement-level audit is repeatable with `scripts/audit_m1_telemetry.py`.
The documented availability and timing limits remain part of the measurement
contract. The M2 scheduled E2 control milestone is now validated in
`m2-validation.md`; the live Python bridge remains a separate next milestone.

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

Earlier trials validate complementary nominal and impaired-link paths. The
latest requirement-level audit supersedes the prior statement that M1 was
unvalidated. Independent delay ground truth, live unreliable-feedback
classification, and an observed RLC bearer reestablishment remain useful
follow-up checks, but are not required to claim the bounded M1 telemetry
milestone. Keep unobservable UL arrivals unavailable.
