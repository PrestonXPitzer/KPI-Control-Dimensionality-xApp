import unittest

from ranlab.identity import IdentityConflict, UEIdentityTracker


class IdentityTests(unittest.TestCase):
    def test_ten_ues_reattachment_and_stale_departure(self):
        tracker = UEIdentityTracker()
        identities = [tracker.attach(f"subscriber-{i}", rnti=f"{i:04x}", e2_ue_id=str(i))
                      for i in range(10)]
        self.assertEqual(len({ue.logical_id for ue in identities}), 10)
        old = identities[4]
        tracker.depart(old.source_key, generation=old.generation)
        self.assertIsNone(tracker.resolve(rnti=old.rnti))
        new = tracker.attach(old.source_key, rnti="new", e2_ue_id="new-e2")
        self.assertEqual(new.logical_id, old.logical_id)
        self.assertEqual(new.generation, 2)
        with self.assertRaises(IdentityConflict):
            tracker.depart(old.source_key, generation=old.generation)
        self.assertEqual(tracker.resolve(e2_ue_id="new-e2"), new)

    def test_collision_and_reuse_do_not_reassign_live_ue(self):
        tracker = UEIdentityTracker()
        first = tracker.attach("a", rnti="1234")
        with self.assertRaises(IdentityConflict):
            tracker.attach("b", rnti="1234")
        with self.assertRaises(IdentityConflict):
            tracker.attach("a", rnti="5678")
        tracker.depart("a", generation=first.generation)
        second = tracker.attach("b", rnti="1234")
        self.assertNotEqual(first.logical_id, second.logical_id)
        self.assertFalse(tracker.get("a").connected)

    def test_idempotent_attach_and_missing_identifiers(self):
        tracker = UEIdentityTracker()
        first = tracker.attach("a", e2_ue_id="e2-a")
        self.assertEqual(first, tracker.attach("a", e2_ue_id="e2-a"))
        with self.assertRaises(ValueError):
            tracker.attach("b")
        with self.assertRaises(ValueError):
            tracker.resolve(rnti="1234", e2_ue_id="e2-a")


if __name__ == "__main__":
    unittest.main()
