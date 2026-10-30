import unittest

from ranlab.e2_kpm import RESEARCH_MEASUREMENTS
from ranlab.observation import ObservationFlattener, flatten_observation


def ue(logical_id, *, mcs=None, goodput=None):
    return {
        "ue": {"logical_id": logical_id},
        "dl": None if mcs is None else {"mcs": mcs},
        "mac_goodput_mbps": {"dl": goodput},
    }


class ObservationFlattenerTests(unittest.TestCase):
    def test_feature_order_is_fixed_when_ue_rows_are_shuffled(self):
        flattener = ObservationFlattener(ue_slots=2)
        first = {"cell": [], "ues": [ue("ue2", mcs=12), ue("ue1", mcs=8)]}
        values, mask, names = flattener.flatten(first)
        self.assertEqual(flattener.ue_slot_map, {"ue1": 0, "ue2": 1})
        self.assertEqual(names[5], "ue_slot_0.radio.ssb_rsrp_dbm")
        self.assertEqual(names[7], "ue_slot_0.dl.mcs")
        mcs_ue0 = names.index("ue_slot_0.dl.mcs")
        mcs_ue1 = names.index("ue_slot_1.dl.mcs")
        self.assertEqual(values[mcs_ue0], 8)
        self.assertTrue(mask[mcs_ue0])

        second = {"cell": [], "ues": [ue("ue1", mcs=9), ue("ue2", mcs=13)]}
        values2, _, names2 = flattener.flatten(second)
        self.assertEqual(names, names2)
        self.assertEqual(values2[mcs_ue0], 9)
        self.assertEqual(values2[mcs_ue1], 13)

    def test_departed_and_missing_metrics_are_masked_not_valid_zeros(self):
        flattener = ObservationFlattener(ue_slots=2, feature_set="ue")
        flattener.flatten({"ues": [ue("ue1", mcs=10, goodput=2.0)]})
        values, mask, names = flattener.flatten({"ues": [ue("ue2", goodput=float("nan"))]})
        mcs_index = names.index("ue_slot_0.dl.mcs")
        self.assertEqual(values[mcs_index], 0.0)
        self.assertFalse(mask[mcs_index])
        # ue1 keeps slot zero while absent, and ue2 is assigned the next slot.
        self.assertEqual(flattener.ue_slot_map, {"ue1": 0, "ue2": 1})
        self.assertFalse(mask[names.index("ue_slot_1.goodput_mbps.dl")])

    def test_stateless_helper_has_padded_masks_and_cell_features(self):
        values, mask, names = flatten_observation(
            {"cell": {"scheduler": {"active_ues": 1}}, "ues": []}, ue_slots=1)
        self.assertEqual(names[0], "cell.scheduler.active_ues")
        self.assertEqual(values[0], 1)
        self.assertTrue(mask[0])
        self.assertFalse(mask[5])

    def test_reset_starts_a_fresh_episode_slot_map(self):
        flattener = ObservationFlattener(ue_slots=1, feature_set="ue")
        flattener.flatten({"ues": [ue("old") ]})
        flattener.reset()
        flattener.flatten({"ues": [ue("new") ]})
        self.assertEqual(flattener.ue_slot_map, {"new": 0})

    def test_full_features_include_private_e2_fields_with_masks(self):
        flattener = ObservationFlattener(ue_slots=1)
        observation = {"cell": {"goodput_mbps": {"dl": 2.5, "ul": 1.5}},
                       "ues": [{"ue": {"logical_id": "ran:1"},
                                "dl": {"goodput_mbps": 2.0},
                                "e2": {"research": {"dl_last_mcs": 4,
                                                     "dl_rlc_buffer_bytes": 712}}}]}
        values, mask, names = flattener.flatten(observation)
        dl_mcs = names.index("ue_slot_0.e2.research.dl_last_mcs")
        queue = names.index("ue_slot_0.e2.research.dl_rlc_buffer_bytes")
        missing_bsr = names.index("ue_slot_0.e2.research.ul_bsr_estimate_bytes")
        aggregate = names.index("cell.aggregate_goodput_mbps.dl")
        self.assertEqual(len([name for name in names if ".e2.research." in name]),
                         len(RESEARCH_MEASUREMENTS))
        self.assertEqual(values[dl_mcs], 4)
        self.assertEqual(values[queue], 712)
        self.assertTrue(mask[dl_mcs])
        self.assertTrue(mask[queue])
        self.assertFalse(mask[missing_bsr])
        self.assertEqual(values[aggregate], 2.5)

    def test_private_measurement_validity_masks_present_but_invalid_values(self):
        observation = {"cell": {}, "ues": [{"ue": {"logical_id": "ue-a"},
            "e2": {"research": {"dl_last_mcs": 12},
                   "validity": {"dl_last_mcs": False}}}]}
        values, mask, names = ObservationFlattener(ue_slots=1, feature_set="ue").flatten(observation)
        index = names.index("ue_slot_0.e2.research.dl_last_mcs")
        self.assertEqual(values[index], 0.0)
        self.assertFalse(mask[index])


if __name__ == "__main__":
    unittest.main()
