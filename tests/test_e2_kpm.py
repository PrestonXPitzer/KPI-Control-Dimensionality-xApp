import unittest
from datetime import datetime

from ranlab.e2_kpm import (latest_completed_action_chunk, latest_indication_ue_count, parse_flexric_log,
                           parse_neural_control_log, parse_rc_control_log)


class E2KpmTests(unittest.TestCase):
    def test_research_snapshots_preserve_ue_scope_and_missing_values(self):
        log = ("2026-10-18T15:00:00Z 1 KPM ind_msg latency = 1 [μs]\n"
               "2026-10-18T15:00:00Z UE ID type = gNB, amf_ue_ngap_id = 1\n"
               "2026-10-18T15:00:00Z ran_ue_id = 1\n"
               "2026-10-18T15:00:00Z RANLAB.DlQueueBytes = 50 bytes\n"
               "2026-10-18T15:00:00Z RANLAB.UlBsrEstimateBytes = NO_VALUE\n"
               "2026-10-18T15:00:00Z RANLAB.DlNewPrbs = 4294967295 count\n"
               "2026-10-18T15:00:00Z RANLAB.DlLastMcs = 14 count\n"
               "2026-10-18T15:00:00Z RANLAB.DlNewPrbSymbols = 300 prb_symbols\n"
               "2026-10-18T15:00:00Z RANLAB.DlInitialFailure = 1 count\n"
               "2026-10-18T15:00:00Z RANLAB.DlFinalFailure = 2 count\n"
               "2026-10-18T15:00:00Z RANLAB.UlFinalFailure = 3 count\n"
               "2026-10-18T15:00:00Z RANLAB.DlNack = 1 count\n"
               "2026-10-18T15:00:00Z RANLAB.DlMcs14 = 17 count\n"
               "2026-10-18T15:00:00Z RANLAB.DlMcs15 = 0 count\n"
               "2026-10-18T15:00:00Z RANLAB.DlRlcDelayBin03 = 2 count\n"
               "2026-10-18T15:00:00Z RANLAB.Rnti = 4660 count\n"
               "2026-10-18T15:00:00Z RANLAB.UeGeneration = 9 count\n"
               "2026-10-18T15:00:00Z RANLAB.RlcBearerGeneration = 42 count\n"
               "2026-10-18T15:00:00Z RANLAB.DlRlcHolUs = 2400 us\n"
               "2026-10-18T15:00:00Z RANLAB.UlBsrAgeMs = 125 ms\n"
               "2026-10-18T15:00:00Z RANLAB.DlOutstandingTbBytes = 300 bytes\n"
               "2026-10-18T15:00:00Z UE ID type = gNB, amf_ue_ngap_id = 2\n"
               "2026-10-18T15:00:00Z ran_ue_id = 2\n"
               "2026-10-18T15:00:00Z RANLAB.DlQueueBytes = 0 bytes\n"
               "2026-10-18T15:00:00Z RANLAB.DlNewPrbs = 3 count\n")
        _, records, _ = parse_flexric_log(log, "trial")
        first, second = [record["e2"]["research"] for record in records]
        self.assertEqual(first["dl_queue_bytes"], 50)
        self.assertIsNone(first["ul_bsr_estimate_bytes"])
        self.assertEqual(first["dl_new_prbs_total"], 4294967295)
        self.assertEqual(first["dl_last_mcs"], 14)
        self.assertEqual(first["dl_new_prb_symbols_total"], 300)
        self.assertEqual(first["dl_initial_failure_total"], 1)
        self.assertEqual(first["dl_final_failure_total"], 2)
        self.assertEqual(first["ul_final_failure_total"], 3)
        self.assertEqual(first["dl_nack_total"], 1)
        self.assertEqual(first["dl_mcs_14_total"], 17)
        self.assertEqual(first["dl_mcs_15_total"], 0)
        self.assertEqual(first["dl_rlc_delay_bin_03_total"], 2)
        self.assertEqual(first["rnti"], 4660)
        self.assertEqual(first["ue_generation"], 9)
        self.assertEqual(first["rlc_bearer_generation"], 42)
        self.assertEqual(first["dl_rlc_hol_us"], 2400)
        self.assertEqual(first["ul_bsr_age_ms"], 125)
        self.assertEqual(first["dl_outstanding_tb_bytes"], 300)
        self.assertEqual(second["dl_queue_bytes"], 0)
        self.assertEqual(second["dl_new_prbs_total"], 3)

    def test_neural_consumed_action_is_parsed_for_rc_correlation(self):
        log = ('RANLAB_NEURAL_CONSUMED request_id=neural-1 '
               'model_version=ranlab-kpi-control-mlp-v1 '
               'input_timestamp=2026-10-19T03:49:59.844744Z '
               'action={"dl_max_mcs":16,"ul_max_mcs":24,"dl_harq_round_max":2,'
               '"ul_harq_round_max":4,"min_grant_prb":10}\n')
        events = parse_neural_control_log(log)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["request_id"], "neural-1")
        self.assertEqual(events[0]["action"]["min_grant_prb"], 10)

    def test_rc_action_ack_and_windows_join_by_epoch(self):
        log = ("RANLAB_RC_ACTION epoch=base requested_at=2026-10-18T15:00:00Z "
               "dl_max_mcs=20 ul_max_mcs=18 dl_harq_round_max=3 "
               "ul_harq_round_max=2 min_grant_prb=5\n"
               "RANLAB_RC_ACK epoch=base acknowledged_at=2026-10-18T15:00:02Z "
               "applied_at=2026-10-18T15:00:00.500000Z status=0 "
               "effective_dl_mcs=20 effective_ul_mcs=18 effective_dl_harq=3 "
               "effective_ul_harq=2 effective_min_grant_prb=5\n"
               "RANLAB_RC_WINDOW epoch=base settle_start=2026-10-18T15:00:00.500000Z "
               "settle_end=2026-10-18T15:00:02.500000Z "
               "measurement_start=2026-10-18T15:00:02.500000Z "
               "end=2026-10-18T15:00:12.500000Z\n")
        events, windows = parse_rc_control_log(log, "trial")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["epoch_id"], "base")
        self.assertEqual(events[0]["effective"]["ul_max_mcs"], 18)
        self.assertEqual(events[0]["requested_at"], "2026-10-18T15:00:00Z")
        self.assertEqual(events[0]["status"], 0)
        self.assertEqual(windows[0]["phase"], "dl_measurement")
        self.assertGreater(events[0]["settle_end"], events[0]["settle_start"])

    def test_flexric_indications_become_schema_v2_and_keep_raw_evidence(self):
        log = ("2026-10-18T15:00:00.000000Z       1 KPM ind_msg latency = 200 [μs]\n"
               "2026-10-18T15:00:00.000001Z UE ID type = gNB, amf_ue_ngap_id = 10\n"
               "2026-10-18T15:00:00.000002Z ran_ue_id = a\n"
               "2026-10-18T15:00:00.000003Z DRB.UEThpDl = 1250 kbps\n"
               "2026-10-18T15:00:00.000004Z DRB.UEThpUl = 250 kbps\n"
               "2026-10-18T15:00:00.000005Z L1M.SS-RSRP = -85 dBm\n"
               "2026-10-18T15:00:01.000000Z       2 KPM ind_msg latency = 180 [μs]\n"
               "2026-10-18T15:00:01.000001Z UE ID type = gNB, amf_ue_ngap_id = 10\n"
               "2026-10-18T15:00:01.000002Z ran_ue_id = a\n"
               "2026-10-18T15:00:01.000003Z DRB.UEThpDl = 1500 kbps\n")
        versions = {"e2ap_version": "E2AP_V3", "kpm_version": "KPM_V3_00"}
        start = datetime.fromisoformat("2026-10-18T15:00:00+00:00").timestamp()
        windows = [{"phase": "dl_measurement", "start": start - 1, "end": start + 10}]
        indications, ue, cell = parse_flexric_log(log, "trial", 106, versions, windows)
        self.assertEqual(len(indications), 2)
        self.assertTrue(any("DRB.UEThpDl = 1250 kbps" in line for line in indications[0]["raw_lines"]))
        self.assertEqual(len(ue), 2)
        self.assertEqual(ue[0]["schema_version"], 2)
        self.assertEqual(ue[0]["phase"], "dl_measurement")
        self.assertEqual(ue[0]["phase_time_s"], 1.0)
        self.assertEqual(ue[0]["ue"]["logical_id"], "ue1")
        self.assertIsNone(ue[0]["ue"]["rnti"])
        self.assertEqual(ue[0]["mac_goodput_mbps"]["dl"], 1.25)
        self.assertEqual(ue[0]["radio_measurements"]["ssb_rsrp_dbm"], -85)
        self.assertEqual(ue[0]["e2"]["ran_ue_id"], 10)
        self.assertEqual(cell[0]["aggregate_goodput_mbps"]["dl"], 1.25)
        self.assertEqual(cell[0]["scheduler"]["dl_total_prbs"], 106)
        self.assertEqual(cell[0]["phase"], "dl_measurement")

    def test_missing_kpm_fields_remain_null(self):
        log = ("2026-10-18T15:00:00Z 1 KPM ind_msg latency = 1 [μs]\n"
               "2026-10-18T15:00:00Z UE ID type = gNB, amf_ue_ngap_id = 1\n"
               "2026-10-18T15:00:00Z ran_ue_id = 1\n")
        _, ue, _ = parse_flexric_log(log, "trial")
        self.assertIsNone(ue[0]["dl"])
        self.assertIsNone(ue[0]["mac_goodput_mbps"]["dl"])
        self.assertIsNone(ue[0]["radio_measurements"]["ssb_sinr_db"])

    def test_latest_indication_count_detects_missing_ues(self):
        log = ("2026-10-18T15:00:00Z 1 KPM ind_msg latency = 1 [μs]\n"
               "2026-10-18T15:00:00Z UE ID type = gNB, amf_ue_ngap_id = 1\n"
               "2026-10-18T15:00:00Z ran_ue_id = 1\n"
               "2026-10-18T15:00:00Z UE ID type = gNB, amf_ue_ngap_id = 2\n"
               "2026-10-18T15:00:00Z ran_ue_id = 2\n"
               "2026-10-18T15:00:01Z 2 KPM ind_msg latency = 1 [μs]\n"
               "2026-10-18T15:00:01Z UE ID type = gNB, amf_ue_ngap_id = 1\n"
               "2026-10-18T15:00:01Z ran_ue_id = 1\n")
        self.assertEqual(latest_indication_ue_count(log), 1)

    def test_latest_indication_skips_cell_only_report(self):
        log = ("2026-10-18T15:00:00Z 1 KPM ind_msg latency = 1 [μs]\n"
               "2026-10-18T15:00:00Z UE ID type = gNB, amf_ue_ngap_id = 1\n"
               "2026-10-18T15:00:00Z ran_ue_id = 1\n"
               "2026-10-18T15:00:01Z 2 KPM ind_msg latency = 1 [μs]\n"
               "2026-10-18T15:00:01Z CARR.PDSCHMCSDist[BinX=1] = 12 [PRBs]\n")
        self.assertEqual(latest_indication_ue_count(log), 1)

    def test_latest_completed_action_chunk(self):
        log = ("RANLAB_XAPP_CHUNK_COMPLETE chunk=1 rows=44\n"
               "RANLAB_XAPP_CHUNK_START chunk=2 rows=44\n"
               "RANLAB_XAPP_CHUNK_COMPLETE chunk=2 rows=44\n")
        self.assertEqual(latest_completed_action_chunk(log), 2)
        self.assertIsNone(latest_completed_action_chunk("no chunk evidence\n"))


if __name__ == "__main__":
    unittest.main()
