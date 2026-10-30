# Ranlab schema-v2 field dictionary

## Online API envelope (version 1)

The online bridge wraps schema-v2-compatible `cell` and `ues` records in an
episode envelope. This envelope is distinct from persisted KPI schema v2:

| Field | Semantics |
|---|---|
| `schema_version` | Online envelope version, currently `1`. |
| `episode_id`, `trial_id` | Bridge-assigned episode and experiment identifiers. |
| `sequence_id` | Strictly increasing report sequence within an episode. |
| `timestamp_ns` | Monotonic timestamp associated with this report. |
| `interval_start_ns`, `interval_end_ns` | Monotonic measurement-window boundaries. Must be non-overlapping for `step()` output. |
| `cell`, `ues` | Cell and per-UE records; existing schema-v2 KPI field names are reused when semantically compatible. |
| `ue_events` | Episode-local `joined`, `departed`, or `reattached` events; absence is debounced across two reports. |
| `channel_state`, `traffic_state` | Configured/effective channel and traffic context, identified as configuration rather than measured PHY state where appropriate. |
| `validity` | Per-field/group presence and quality; null values are not filled with zero. |

The client rejects missing required envelope fields and UE records without a
logical ID. The broker maps E2 UE IDs to episode-local logical IDs and emits
join/departure/reattachment events. Departure requires two consecutive missing
reports; return of the same E2 UE ID preserves the logical ID and increments
`attachment_generation`. A different E2 UE ID is not sufficient evidence of a
same-subscriber reattachment. Live six-UE attach validated initial `joined`
event forwarding; departure and reattachment transitions are unit-tested but
not yet demonstrated in RFsim.
The wire format and lifecycle fields are in
[`bridge-protocol.md`](bridge-protocol.md). The bridge assigns monotonic
nanosecond timestamps at the xApp KPM callback and preserves them through the
bounded worker queue; these are indication callback/window boundaries, not
OAI scheduler slot timestamps.

Schema-v2 records are JSON objects written as newline-delimited JSON. Each line is either a `ue` or `cell` record. A missing or unmeasured value is JSON `null`; it is not zero. Timestamps in current captures come from wall-clock log/indication timestamps, not monotonic scheduler clocks. Trial IDs scope records to a restarted Compose trial.

## Common fields

| Field | Meaning |
|---|---|
| `schema_version` | Integer schema version, currently `2`. |
| `record_type` | `ue` or `cell`. |
| `trial_id` | Ranlab trial identifier. Online envelope records also carry a bridge-assigned `episode_id`; persisted offline schema-v2 exports remain trial-scoped. |
| `timestamp` | Source log or E2 indication timestamp, ISO-8601. Wall-clock time. |
| `trial_time_s` | Seconds from the first timestamped record in the parsed capture. |
| `phase`, `phase_time_s` | Experiment phase and seconds into the phase when an acknowledged control window is available. |
| `cell_id` | Current single-cell label `gnb0-cell0`. |

## UE record fields

| Canonical path | Source / scope | Unit and semantics | Validity and limitations |
|---|---|---|---|
| `ue.logical_id` | Derived by Ranlab | Stable string within the parsed capture | gNB log capture maps RNTI to configured UE service order; E2 capture maps sorted RAN UE IDs seen in that trial. Neither is a persistent subscriber identity across reattach. |
| `ue.rnti` | gNB log | Hex string, instantaneous identity at sampled block | `null` in the legacy E2 KPM field; private research snapshots expose the numeric RNTI separately under `e2.research.rnti`. |
| `ue.cu_ue_id`, `ue.in_sync` | gNB log | Integer / boolean sampled from log | `null` when absent. |
| `radio_measurements.ssb_rsrp_dbm` | gNB MAC statistics or `L1M.SS-RSRP` KPM mapping | dBm average/report | Delayed/averaged report; report age is unavailable. |
| `radio_measurements.ssb_sinr_db` | gNB `average SINR` or `MR.NRScSSSINR` KPM mapping | dB average/report | May be unavailable; not reconstructed from RFsim configuration. |
| `radio_measurements.power_headroom_db` | gNB log PH field | dB sampled value | No report age. Null if log field is absent. |
| `radio_measurements.pcmax_dbm` | gNB log PCMAX field | dBm configured/reported power | Not an instantaneous received-power measurement. |
| `radio_measurements.pusch_snr_db` | gNB MAC stats | dB OAI estimate in UL stats block | Sampled estimate; not a synchronized PHY trace. |
| `csi.cqi`, `ri`, `pmi`, `ul_ri`, `tpmi` | Not currently parsed | Unavailable | Always null in current schema writer. |
| `dl.mcs`, `ul.mcs` | OAI gNB periodic MAC stats | MCS index observed in stats block | Sampled actual scheduler/link-adaptation value; distinct from configured cap. Table index is not emitted by this schema. Null for E2 KPM records. |
| `dl.bler`, `ul.bler` | OAI gNB periodic MAC stats | Unitless moving estimator | Not an interval initial-transmission BLER; no numerator/denominator in current record. Null for E2 KPM records. |
| `dl.allocated_prbs`, `ul.allocated_prbs` | OAI stats parser | PRBs in sampled log field, where emitted | Not PRB-symbol interval totals; often unavailable, particularly DL. |
| `dl.harq_rounds_total`, `ul.harq_rounds_total` | OAI stats counters | Counts by HARQ round, cumulative at sample | Raw vector as printed by OAI; not a completed-TB success denominator. Null for E2. |
| `dl.harq_rounds_delta`, `ul.harq_rounds_delta` | Derived from consecutive gNB stats records for same RNTI | Per-sample counter delta vector | Null on first sample, counter reset, vector mismatch, or counter decrease. Does not claim that pending HARQ processes succeeded. |
| `dl.errors_total`, `ul.errors_total` | OAI stats counters | Cumulative count | Raw OAI error counter. Null for E2. |
| `dl.errors_delta`, `ul.errors_delta` | Derived from consecutive gNB stats records | Per-sample counter delta | Null on first sample or detected reset. |
| `buffer.total_bytes`, `lcid_bytes`, `tx_bytes`, `rx_bytes` | OAI LCID TX/RX log counters | Bytes in parsed stats block | These are printed byte counters, not RLC queue occupancy, BSR, or interval arrivals. `buffer` availability is false if no LCID byte line is parsed. |
| `mac_goodput_mbps.dl`, `.ul` | OAI periodic log or E2 `DRB.UEThpDl`/`DRB.UEThpUl` | Mbps | OAI source is an EWMA; E2 source uses KPM's received unit converted from kbps. `kind` identifies source semantics. The pending patch keys E2 counter baselines by RNTI and MAC generation and marks the first sample or a decrease unavailable. Baselines remain shared across KPM subscriptions; concurrent subscriptions can interfere. |
| `availability` | Derived by parser | Boolean per broad group | Indicates fields were present; it does not imply all nested values are populated. Inspect individual nulls. |
| `counter_epoch`, `counter_reset` | Derived by gNB parser | Counter generation and reset flag | A detected reset increments the epoch; E2 records use epoch 0 because those counters are not present. |
| `e2.ran_ue_id` | E2 KPM indication | Integer identity from E2 report | E2 identity in this schema; does not include RNTI. |
| `e2.measurements` | FlexRIC monitor indication parser | Raw numeric value plus received unit, keyed by measurement name | Only reported values are present. This retains the monitor output and does not assert support for every KPM metric in the standard. |
| `e2.research.dl_queue_bytes` | Private Ranlab KPM; MAC scheduler's latest aggregate RLC status | Bytes, sampled gauge | Includes scheduler-visible logical-channel data and RLC status/retransmission bytes; sampled at the latest DL buffer update, not necessarily at indication time. Null until a status update. |
| `e2.research.ul_bsr_estimate_bytes` | Private Ranlab KPM; MAC `estimated_ul_buffer` | Bytes, sampled gauge | Quantized BSR-derived estimate, subsequently reduced as MAC data arrives; null until a BSR has been received. It is not the UE's actual queue. Six-UE simultaneous UL traffic produced valid values for every UE across 31 intervals. |
| `e2.research.ul_bsr_age_ms` | Private Ranlab KPM; MAC BSR receive path | Milliseconds, sampled gauge | Monotonic elapsed time since the latest short or long BSR; null before the first timestamped BSR or if the timestamp is unavailable. Capped at 2^32-1 ms. Six-UE simultaneous UL traffic produced valid ages for every UE across 31 intervals. |
| `e2.research.dl_outstanding_tb_bytes` | Private Ranlab KPM; MAC DL HARQ lists | Bytes, sampled gauge | Sum of TB sizes in feedback-waiting and retransmission lists. Includes padding and overhead, and does not imply delivery or failure; excludes data that has not been placed in a HARQ TB. |
| `e2.research.ul_scheduled_bytes` | Private Ranlab KPM; MAC `sched_ul_bytes` | Bytes, sampled gauge | Scheduler bookkeeping for UL bytes scheduled against the estimate; reset on BSR and adjusted on HARQ completion. Not a count of all undelivered bytes. Null until a BSR. |
| `e2.research.{dl,ul}_{new,retx}_prbs_total` | Private Ranlab KPM; MAC `total_rbs` / `total_rbs_retx` | Cumulative PRB allocations, modulo 2^32 | Counted separately for new transmissions and retransmissions; PRB counts, not PRB-symbols. Reset on UE context replacement; no interval delta or reset detection is inferred here. |
| `e2.research.{dl,ul}_round_0_total` through `_round_3_total` | Private Ranlab KPM; MAC grant round counters | Cumulative grants, modulo 2^32 | Counts scheduling attempts by round, not feedback outcomes or completed transport blocks. Reset on UE context replacement; in-flight processes remain unresolved. |
| `e2.research.{dl,ul}_errors_total` | Private Ranlab KPM; MAC error counters | Cumulative counts, modulo 2^32 | OAI scheduler error counters; do not treat as a complete initial-BLER denominator. Reset on UE context replacement. |
| `e2.research.{dl,ul}_last_mcs`, `_last_mcs_table` | Private Ranlab KPM; MAC grant dispatch | Latest dispatched MCS index and OAI table index | Null before the first grant in that direction. A sampled last grant, not an interval distribution or a configured cap. |
| `e2.research.{dl,ul}_mcs_00_total` through `_mcs_31_total` | Private Ranlab KPM; MAC grant dispatch | Cumulative grants per selected MCS index, modulo 2^32 | Each grant, including retransmissions, increments one bin. Bins combine MCS tables; table changes are not separated. Interval bin deltas are available under `e2.research_interval.counter_deltas` when both samples are valid. Live six-UE validation found each interval's bin sum matched all four grant-round deltas in both directions. |
| `e2.research.{dl,ul}_opportunities_total`, `_eligible_total` | Private Ranlab KPM; candidate collection | Cumulative per-UE scheduler pipeline visits and candidates, modulo 2^32 | Opportunities count active UEs visited by the direction's candidate collector, not every physical slot. Eligible counts UEs admitted as candidates, including retransmissions and UL default grants; the scheduler may return before collection. |
| `e2.research.{dl,ul}_{new,retx}_prb_symbols_total` | Private Ranlab KPM; MAC grant dispatch | Cumulative PRB-symbols modulo 2^32 | Allocated RB count times scheduled data symbols, separated by HARQ round zero versus later rounds; includes symbols used for DMRS. |
| `e2.research.{dl,ul}_{new,retx}_tb_bytes_total` | Private Ranlab KPM; MAC grant dispatch | Cumulative transport-block bytes modulo 2^32 | Scheduled TB size, including padding and MAC overhead; retransmissions are counted again. Not delivered payload. |
| `e2.research.dl_feedback_success_total`, `dl_feedback_failure_total`, `dl_feedback_timeout_total` | Private Ranlab KPM; DL HARQ handler | Cumulative resolved feedback events modulo 2^32 | Failure includes NACK, unreliable feedback and missing feedback; timeout is the subset advanced by the missing-feedback path. Pending processes are not counted as successes. |
| `e2.research.{dl,ul}_final_failure_total` | Private Ranlab KPM; HARQ terminal abort path | Cumulative transport blocks discarded at the configured final round, modulo 2^32 | Counts only a transport block actually aborted after exhausting its rounds, including terminal missing UL feedback. Does not count intermediate NACK/CRC failures or pending processes. `resolved_final_failure_ratio` divides final failures by completed successes plus final failures, excluding in-flight processes. A six-UE impaired-link live run observed one terminal DL discard and a completion-only ratio of 0.00658 for its interval; UL terminal failure remains unobserved. See `m1-validation.md`. |
| `e2.research.dl_ack_total`, `dl_nack_total`, `dl_dtx_total`, `dl_feedback_unreliable_total` | Private Ranlab KPM; matched DL PUCCH feedback | Cumulative counts modulo 2^32 | For PUCCH 0/1, OAI `harq_confidence == 1` counts as DTX; other nonzero confidence or invalid values count as unreliable. PUCCH 2/3/4 CRC failures are unreliable; valid bits are ACK/NACK. Missed feedback handled by the timeout path is counted separately. A corrected six-UE live run observed ACK, NACK, and two DTX events; unreliable feedback remains unobserved in the corrected run. |
| `e2.research.dl_initial_success_total`, `dl_initial_failure_total` | Private Ranlab KPM; DL HARQ handler | Cumulative resolved round-zero feedback events modulo 2^32 | Failure includes missing or unreliable feedback. Delta ratios describe feedback resolved in the interval, not a cohort of grants made in that interval. |
| `e2.research.ul_crc_pass_total`, `ul_crc_fail_total`, `ul_initial_pass_total`, `ul_initial_fail_total`, `ul_feedback_missing_total` | Private Ranlab KPM; UL HARQ handler | Cumulative feedback events modulo 2^32 | Pass/fail follow the matched MAC receive result; fail includes no received SDU. Missing tracks skipped unmatched pending processes separately and is excluded from pass/fail. Initial counters are for round zero only. Six-UE bidirectional runs reported CRC outcomes for all UEs; an UL-only -44 dB run observed 24 CRC failures while all six receiver flows completed. |
| `e2.research.rnti`, `ue_generation` | Private Ranlab KPM; MAC UE context | Numeric RNTI and process-local generation | A new MAC context receives a new generation. This distinguishes RNTI reuse within a process; it is not a subscriber identity and resets when the gNB restarts. |
| `e2.research.rlc_bearer_generation` | Private Ranlab KPM; DRB 1 RLC entity | Process-local integer generation | Increments when an RLC entity is created or reestablished. It distinguishes bearer lifecycle changes within one MAC UE context, not subscriber identity; it resets on gNB restart. The latest six-UE capture received a stable value for every UE across 31 DL intervals, but did not include a reestablishment event. |
| `e2.research.dl_rlc_buffer_bytes` | Private Ranlab KPM; DRB 1 RLC status | Bytes, sampled gauge | RLC transmit and retransmit buffer size, excluding status PDUs. Collected outside the scheduler lock and discarded if the MAC UE context changed. |
| `e2.research.dl_rlc_hol_us` | Private Ranlab KPM; DRB 1 RLC | Microseconds, sampled head-SDU age | Null if no head SDU, the SDU predates timing activation, or the realtime clock moved backwards. In AM mode a retransmission is preferred over the new-transmission queue; age is capped at 2^32-1 microseconds. |
| `e2.research.dl_rlc_delay_bin_00_total` through `_bin_11_total` | Private Ranlab KPM; DRB 1 RLC new-transmission path | Cumulative SDUs modulo 2^32 | Twelve bounded bins with upper limits 1, 2, 5, 10, 20, 50, 100, 200, 500, 1,000, and 5,000 ms, then over 5,000 ms. Counts once when the last segment of a timestamped SDU is first passed to MAC; not over-the-air or delivery delay. Timing begins when the KPM collector enables it; clock jumps and pre-activation SDUs are excluded. Interval bin deltas can be merged offline. A live six-UE DL run observed nonzero counts for every UE; independent delay ground truth remains outstanding. |
| `e2.research.dl_rlc_arrival_bytes_total`, `dl_rlc_delivered_bytes_total` | Private Ranlab KPM; DRB 1 AM RLC | Bytes, cumulative modulo 2^32 | Accepted incoming SDU bytes and OAI's successfully transmitted SDU byte counter. Null for non-AM bearers. Neither is an interval delta; delivery is RLC semantics, not application goodput. |

The private `RANLAB.*` names are research extensions carried in E2SM-KPM,
not standardized measurement names. Each UE's scheduler values are copied
under the MAC scheduler lock and encoded afterward; they are sampled at the
configured KPM reporting period (currently one second). The M1 fields and
decoder paths are built and passed the requirement-level live audit described
in `m1-validation.md`; accuracy and lifecycle limits remain as stated below.
`NO_VALUE` is omitted from the numeric measurements and represented as null in
`e2.research`. Counter decreases are treated as reset or wrap and do not yield
a delta. MAC generation detects UE-context replacement; RLC bearer generation
detects bearer replacement or reestablishment within a MAC context. Both
generation sources are process-local and reset when the gNB restarts.

`e2.research_interval` contains conservative deltas between consecutive
observations of the same E2 UE ID, RNTI, and MAC generation. First samples,
missing values, decreases (whether reset or wrap), duplicate timestamps, and
out-of-order indications do not produce a delta. `resolved_initial_failure_ratio`
uses only resolved round-zero feedback deltas; pending TBs are excluded and DL
failures include missing/unreliable feedback. `resolved_final_failure_ratio`
uses successful completed TBs and terminally aborted TBs; unfinished HARQ
processes do not enter its denominator. The timestamps are Docker capture
wall-clock timestamps, not scheduler boundaries. RLC deltas are suppressed
when the RLC bearer generation is missing or changes. Untimestamped log lines
cannot establish an interval.
`eligible_not_scheduled` subtracts all four grant-round deltas from candidate
count when all inputs are present and consistent; it is a pipeline-candidate
measure, not a count of every physically possible scheduling slot.

## Cell record fields

| Canonical path | Source / scope | Unit and semantics | Validity and limitations |
|---|---|---|---|
| `scheduler.active_ues` | Number of UE records in a grouped gNB stats cycle or KPM indication | UE count | Observed reporters, not scheduler-eligible UE count. |
| `scheduler.dl_total_prbs`, `ul_total_prbs` | Configured bandwidth passed to parser | PRBs | Static BWP/bandwidth context; not available slot opportunities. |
| `scheduler.dl_used_prbs`, `ul_used_prbs` | Sum of per-UE sampled allocation fields in a gNB stats cycle | PRBs | Null if no per-UE allocation was parsed. Not PRB-symbol usage. |
| `scheduler.dl_prb_utilization`, `ul_prb_utilization` | gNB derived sum/total or KPM `RRU.PrbTotDl`/`RRU.PrbTotUl` | Ratio in [0,1] | gNB parser's ratio is based on sampled PRB values; E2 mapping converts reported percent to ratio. It is not normalized by observed TDD scheduling opportunities. |
| `aggregate_goodput_mbps.dl`, `.ul` | Sum of UE goodput values in the same group | Mbps | Null when no usable UE rates are available; current gNB parser may aggregate only reporters. |
| `availability` | Parser-derived flags/counts | Boolean or count | Field presence only; inspect the values and source record. |
| `e2.measurements` | Cell-level FlexRIC KPM indication | Raw value plus reported unit | Retains only metrics actually received by the xApp. |

## Control event record

For online envelope version 1, `ranlab.OnlineLog` can write separate
`cell.jsonl`, `ue.jsonl`, and `action.jsonl` files. Cell and UE lines retain
episode, trial, sequence, and monotonic interval identifiers; each UE line
contains the original `ue_record`. Action lines retain the caller-supplied
lifecycle `info`, including its request ID and any unknown values. This
standalone writer does not generate or validate an application receipt.
Its bounded queue drops entire submitted observations on overflow and reports
the drop to the caller; check `dropped` and the return value. Disk errors are
reported on subsequent submission, flush, or close. Flush does not call fsync.
These files are distinct from the existing offline schema-v2 exports.

`e2-control-events.jsonl` contains `e2_rc_control_epoch` records. Requested and effective values are the complete cell-wide snapshot: `dl_max_mcs` and `ul_max_mcs` (MCS index), `dl_harq_round_max` and `ul_harq_round_max` (round limit), and `min_grant_prb` (PRBs). `requested_at`, `acknowledged_at`, and `applied_at` are wall-clock values. `applied_at` is returned by the patched gNB scheduler-side outcome; it does not provide a frame/slot number. The associated settle and measurement windows are wall-clock boundaries. A future live API must add monotonic timestamps and action request IDs; those are not present in the current schema-v2 KPI records.

## Configured context (not a measurement)

Trial manifests record configured UE count, offered traffic rates, packet sizes, RFsim model/parameters and seed, BWP bandwidth, numerology, TDD pattern, antenna profile, baseline MCS/HARQ/scheduler settings, image references, source revisions, and experiment windows. Offered load is orchestrator input. Configured RFsim AWGN SNR/noise and path loss are channel inputs, not measured per-UE SINR. A requested action is not an applied action until the action outcome/readback record confirms it.
