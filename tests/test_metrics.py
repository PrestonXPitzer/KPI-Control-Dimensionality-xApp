import unittest
from ranlab.metrics import build_v2_records, parse_metrics, ue_rnti_mapping

# Statistics from the pinned OAI MAC guide example. Docker timestamp prefixes
# are added test data, not records of a locally executed trial.
SAMPLE = """2026-09-21T12:00:00.000000000Z UE RNTI 2460 CU-UE-ID 2 in-sync PH 28 dB PCMAX 24 dBm, average RSRP -74 (8 meas), average SINR 40.0 (32 meas)
2026-09-21T12:00:00.001000000Z UE 2460: dlsch_rounds 32917/5113/1504/560, dlsch_errors 211, pucch0_DTX 1385 (SNR 19.8+0.2) RSSI -44.2, BLER 0.19557 MCS (1) 23 (Qm 8) CCE fail 3
2026-09-21T12:00:00.002000000Z UE 2460: ulsch_rounds 3756/353/182/179, ulsch_errors 170, ulsch_DTX 285, BLER 0.33021 MCS (1) 27 (Qm 8 deltaMCS 0) NPRB 5 SNR 31.0 (-1.0) RSSI -39.8 CCE fail 0
2026-09-21T12:00:00.003000000Z UE 2460: LCID 1,2,4, goodput DL  120.50 UL   12.30 Mbps
"""


class MetricsTests(unittest.TestCase):
    def test_real_format(self):
        records = parse_metrics(SAMPLE, "test")
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertTrue(record["complete"])
        self.assertEqual(record["dl"]["mcs"], 23)
        self.assertEqual(record["ul"]["harq_rounds"], [3756, 353, 182, 179])
        self.assertEqual(record["mac_goodput_mbps"]["dl"], 120.5)
        self.assertEqual(record["rsrp_dbm"], -74)

    def test_partial_does_not_inherit_old_fields(self):
        partial = SAMPLE.splitlines()[1].replace("32917/5113/1504/560", "32918/5113/1504/560")
        records = parse_metrics(SAMPLE + partial, "test")
        self.assertEqual(len(records), 2)
        self.assertIsNone(records[1]["ul"])
        self.assertIsNone(records[1]["mac_goodput_mbps"])
        self.assertFalse(records[1]["complete"])

    def test_counter_reset_and_rnti_isolation(self):
        reset = SAMPLE.replace("32917/5113/1504/560", "1/0/0/0").replace("3756/353/182/179", "2/0/0/0")
        records = parse_metrics(SAMPLE + reset + SAMPLE.replace("2460", "abcd"), "test")
        self.assertEqual([r["counter_epoch"] for r in records], [0, 1, 0])
        self.assertTrue(records[1]["counter_reset"])
        self.assertFalse(records[2]["counter_reset"])

    def test_phase_boundary_does_not_mix_fields(self):
        from ranlab.metrics import timestamp
        start = timestamp(SAMPLE.splitlines()[0])
        windows = [{"phase": "dl_warmup", "start": start, "end": start + 0.0015},
                   {"phase": "dl_measurement", "start": start + 0.0015, "end": start + 10}]
        records = parse_metrics(SAMPLE, "test", windows)
        self.assertEqual(len(records), 2)
        self.assertIsNone(records[0]["ul"])
        self.assertIsNone(records[1]["dl"])

    def test_variable_harq_rounds_and_noise(self):
        text = "random non-MAC output\n" + SAMPLE.replace("32917/5113/1504/560", "32/1")
        self.assertEqual(parse_metrics(text, "test")[0]["dl"]["harq_rounds"], [32, 1])

    def test_v2_record_maps_radio_fields_and_cell_aggregate(self):
        windows = [{"phase": "dl_measurement", "start": 1789992000.0, "end": 1789992010.0}]
        ue, cell = build_v2_records(parse_metrics(SAMPLE, "test", windows), "test", windows,
                                    {"2460": "ue3"}, 106)
        record = ue[0]
        self.assertEqual(record["record_type"], "ue")
        self.assertEqual(record["ue"]["logical_id"], "ue3")
        self.assertEqual(record["ue"]["cu_ue_id"], 2)
        self.assertEqual(record["radio_measurements"]["power_headroom_db"], 28.0)
        self.assertEqual(record["radio_measurements"]["pcmax_dbm"], 24.0)
        self.assertEqual(record["radio_measurements"]["pusch_snr_db"], 31.0)
        self.assertIsNone(record["dl"]["allocated_prbs"])
        self.assertEqual(cell[0]["scheduler"]["active_ues"], 1)
        self.assertEqual(cell[0]["scheduler"]["ul_used_prbs"], 5)
        self.assertAlmostEqual(cell[0]["scheduler"]["ul_prb_utilization"], 5 / 106)
        self.assertIsNone(cell[0]["scheduler"]["dl_used_prbs"])

    def test_v2_cell_cycle_groups_submillisecond_ue_blocks(self):
        second = SAMPLE.replace("2460", "abcd").replace("12:00:00.000000000Z", "12:00:00.004000000Z")
        records = parse_metrics(SAMPLE + second, "test")
        ue, cell = build_v2_records(records, "test")
        self.assertEqual(len(ue), 2)
        self.assertEqual(len(cell), 1)
        self.assertEqual(cell[0]["scheduler"]["active_ues"], 2)

    def test_v2_counter_deltas_are_null_on_first_and_reset(self):
        second = SAMPLE.replace("12:00:00.000000000Z", "12:00:01.000000000Z")
        reset = second.replace("32917/5113/1504/560", "1/0/0/0").replace("3756/353/182/179", "2/0/0/0")
        records = parse_metrics(SAMPLE + second + reset, "test")
        ue, _ = build_v2_records(records, "test")
        self.assertIsNone(ue[0]["dl"]["harq_rounds_delta"])
        self.assertEqual(ue[1]["dl"]["harq_rounds_delta"], [0, 0, 0, 0])
        self.assertTrue(ue[2]["counter_reset"])
        self.assertIsNone(ue[2]["dl"]["harq_rounds_delta"])

    def test_ue_rnti_mapping_ignores_ra_rnti(self):
        logs = {"oai-nr-ue": "RA-RNTI 010f\nRNTI 0x0000\nRNTI 0x2460"}
        self.assertEqual(ue_rnti_mapping(logs, ("oai-nr-ue",)), {"2460": "ue1"})


if __name__ == "__main__":
    unittest.main()
