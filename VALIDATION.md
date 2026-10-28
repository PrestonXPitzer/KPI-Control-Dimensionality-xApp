# Live validation results

Five end-to-end trials passed on the recorded WSL2 host. Each UE registered, established a PDU session, passed bidirectional connectivity checks, and delivered UDP payloads through the RAN/core. All trial containers were removed after completion.

| Trial | Saved KPI records | DL receiver Mbit/s | UL receiver Mbit/s | Observed DL MCS | Evidence |
|---|---:|---:|---:|---|---|
| baseline-initial | 147 | 5.000 | 4.991 | 25–28 | [result](artifacts/ranlab-20260921-232619-d357c1a2/result.json), [KPIs](artifacts/ranlab-20260921-232619-d357c1a2/kpis.jsonl) |
| mcs-cap | 148 | 5.000 | 4.992 | 6–9 | [result](artifacts/ranlab-20260921-232922-85d63724/result.json), [KPIs](artifacts/ranlab-20260921-232922-85d63724/kpis.jsonl) |
| scheduler | 145 | 5.000 | 4.988 | 25–28 | [result](artifacts/ranlab-20260921-233209-b5da481d/result.json), [KPIs](artifacts/ranlab-20260921-233209-b5da481d/kpis.jsonl) |
| harq | 144 | 5.000 | 4.992 | 25–28 | [result](artifacts/ranlab-20260921-233456-d7645daf/result.json), [KPIs](artifacts/ranlab-20260921-233456-d7645daf/kpis.jsonl) |
| baseline | 135 | 5.000 | 4.992 | 25–28 | [result](artifacts/ranlab-20260921-233744-35d0725c/result.json), [KPIs](artifacts/ranlab-20260921-233744-35d0725c/kpis.jsonl) |

All measurement phases reported zero UDP packet loss. Scheduler tuning used minimum UL grant 10 PRBs and inactivity interval 5 frames. The HARQ trial used two total attempts in each direction and 8 DL / 16 UL processes; startup logs and MAC counter-vector lengths confirmed those settings.

Runtime logs confirmed the pinned modem revision, TDD allocation, 30-kHz spacing, and HARQ process counts. Mounted configurations matched the rendered files. All 19 unit tests passed. Machine-readable results and artifact hashes are in [validation.json](validation.json).

## Resolved failures

1. **gNB thread allocation:** OAI locks current and future memory. Docker’s default 64-MiB locked-memory allowance let initialization begin but prevented allocation of the MAC statistics thread stack (`pthread_create`, EAGAIN). An isolated probe and the subsequent live trials confirmed that unlimited container `memlock` resolves the failure. Both software modems use this setting and normal-priority threads.
2. **Misleading attachment timeout:** readiness checks now report an exited service and its recent logs immediately.
3. **iperf3 3.9 receiver JSON:** uplink receiver data requires embedded server JSON; this image can emit zero final receiver bytes despite valid per-interval byte counts. The harness aggregates explicit receiver intervals and labels that method. It never substitutes sender bytes.
4. **Final record count:** the final diagnostic log capture includes extra idle samples. Historical result files retain the earlier capture count; this table counts the actual saved JSONL. Future results report both `validated_kpi_records` and final `kpi_records`.

## Boundaries

This validates the experiment plumbing and one radio profile, not general radio-channel realism or compressibility. TDD/numerology alternatives remain explicitly experimental. Traffic is fixed at 5 Mbit/s; these trials do not measure peak capacity. RFsim runs without enabled channel impairments, and wall-clock throughput differs from OAI’s radio-time MAC goodput estimates.

## AWGN stress boundary

The `examples/awgn-hard.yaml` profile exercises the multi-UE path with ten UEs, concurrent 5 Mbps DL/UL application flows, and a UE-side AWGN channel. Low-SNR boundary trials may override traffic to handshake-only when isolating attachment behavior; the current hard profile is a concurrent traffic stress profile.

| Condition | Lowest passing trial observed | Failure / qualification | Evidence |
|---|---:|---|---|
| 1 UE, stable run | −46.5 dB nominal SNR | −47.5 dB stopped after 45 s with no registration/PDU/tunnel progress | [pass](artifacts/ranlab-20260923-175925-6c85dffd/result.json), [failure](artifacts/ranlab-20260923-174506-57a9c74b/result.json) |
| 10 UEs, all handshakes | −46 dB nominal SNR | All ten attached, but one UE later exited 139; this is not a stable run | [diagnostic result](artifacts/ranlab-20260923-175422-0b495419/result.json) |
| 10 UEs, stable run | −45.5 dB nominal SNR | −47.5 dB stopped before completing handshakes | [pass](artifacts/ranlab-20260923-180033-2caea147/result.json), [failure](artifacts/ranlab-20260923-175039-2d473907/result.json) |

The ten-UE stable boundary is therefore bracketed between −45.5 and −47.5 dB; the −46 dB run demonstrates that handshake completion can precede later low-SNR instability. The fast progress watchdog converts the previous five-minute attachment timeout into a 45-second diagnostic failure.
