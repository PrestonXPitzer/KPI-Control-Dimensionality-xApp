"""Deterministic feature views over Ranlab observations and KPI records."""
from __future__ import annotations

import math

from .e2_kpm import RESEARCH_MEASUREMENTS


CELL_FEATURES = (
    ("scheduler.active_ues", ("scheduler", "active_ues")),
    ("scheduler.dl_prb_utilization", ("scheduler", "dl_prb_utilization")),
    ("scheduler.ul_prb_utilization", ("scheduler", "ul_prb_utilization")),
    ("aggregate_goodput_mbps.dl", ("aggregate_goodput_mbps", "dl")),
    ("aggregate_goodput_mbps.ul", ("aggregate_goodput_mbps", "ul")),
)
UE_FEATURES = (
    ("radio.ssb_rsrp_dbm", ("radio_measurements", "ssb_rsrp_dbm")),
    ("radio.ssb_sinr_db", ("radio_measurements", "ssb_sinr_db")),
    ("dl.mcs", ("dl", "mcs")),
    ("dl.bler", ("dl", "bler")),
    ("dl.allocated_prbs", ("dl", "allocated_prbs")),
    ("ul.mcs", ("ul", "mcs")),
    ("ul.bler", ("ul", "bler")),
    ("ul.allocated_prbs", ("ul", "allocated_prbs")),
    ("goodput_mbps.dl", ("mac_goodput_mbps", "dl")),
    ("goodput_mbps.ul", ("mac_goodput_mbps", "ul")),
) + tuple(
    (f"e2.research.{name}", ("e2", "research", name))
    for name in dict.fromkeys(RESEARCH_MEASUREMENTS.values())
)


def _read_path(record, path):
    if path and isinstance(path[0], tuple):
        for candidate in path:
            value = _read_path(record, candidate)
            if value is not None:
                return value
        return None
    value = record
    for key in path:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


class ObservationFlattener:
    """Maintain stable episode-local UE slots and explicit feature masks."""

    def __init__(self, ue_slots=10, feature_set="full"):
        if type(ue_slots) is not int or ue_slots < 0:
            raise ValueError("ue_slots must be a non-negative integer")
        if feature_set not in ("full", "cell", "ue"):
            raise ValueError("feature_set must be full, cell, or ue")
        self.ue_slots = ue_slots
        self.feature_set = feature_set
        self._slot_by_id = {}

    def reset(self):
        """Start a new episode and release all previous UE slot assignments."""
        self._slot_by_id.clear()

    @property
    def ue_slot_map(self):
        return dict(self._slot_by_id)

    def flatten(self, observation):
        """Return ``(values, valid_mask, feature_names)`` for a schema-v2 sample.

        Missing, non-finite, and padded features get a numeric placeholder of
        0.0 paired with a false mask. Consumers must use the mask.
        """
        cells = observation.get("cell", [])
        if isinstance(cells, dict):
            cells = [cells]
        ues = observation.get("ues", [])
        if not isinstance(ues, list):
            raise ValueError("observation.ues must be a list")

        by_id = {}
        for ue in ues:
            logical_id = (ue.get("ue") or {}).get("logical_id")
            if not isinstance(logical_id, str) or not logical_id:
                continue
            by_id[logical_id] = ue
        # Assign never-seen identities in sorted order, independent of KPM row
        # ordering. Existing identities keep their slot after joins/leaves.
        for logical_id in sorted(by_id):
            if logical_id not in self._slot_by_id and len(self._slot_by_id) < self.ue_slots:
                self._slot_by_id[logical_id] = len(self._slot_by_id)

        values, mask, names = [], [], []

        def append(record, feature, path, prefix):
            if feature == "aggregate_goodput_mbps.dl":
                path = (("aggregate_goodput_mbps", "dl"), ("goodput_mbps", "dl"))
            elif feature == "aggregate_goodput_mbps.ul":
                path = (("aggregate_goodput_mbps", "ul"), ("goodput_mbps", "ul"))
            elif feature == "goodput_mbps.dl":
                path = (("mac_goodput_mbps", "dl"), ("dl", "goodput_mbps"))
            elif feature == "goodput_mbps.ul":
                path = (("mac_goodput_mbps", "ul"), ("ul", "goodput_mbps"))
            value = _read_path(record, path) if isinstance(record, dict) else None
            if feature.startswith("e2.research.") and isinstance(record, dict):
                field = feature.removeprefix("e2.research.")
                e2 = record.get("e2")
                validity = e2.get("validity") if isinstance(e2, dict) else None
                if isinstance(validity, dict) and validity.get(field) is not True:
                    value = None
            names.append(prefix + feature)
            values.append(0.0 if value is None else value)
            mask.append(value is not None)

        if self.feature_set in ("full", "cell"):
            cell = cells[0] if cells else {}
            for feature, path in CELL_FEATURES:
                append(cell, feature, path, "cell.")
        if self.feature_set in ("full", "ue"):
            slot_to_ue = {slot: by_id.get(logical_id)
                          for logical_id, slot in self._slot_by_id.items()}
            for slot in range(self.ue_slots):
                ue = slot_to_ue.get(slot)
                for feature, path in UE_FEATURES:
                    append(ue, feature, path, f"ue_slot_{slot}.")
        return values, mask, names


def flatten_observation(observation, feature_set="full", ue_slots=10):
    """Stateless convenience helper for one snapshot.

    For streams, retain an :class:`ObservationFlattener` instance across
    samples so UE slots remain fixed when reports are shuffled or UE membership
    changes.
    """
    return ObservationFlattener(ue_slots=ue_slots, feature_set=feature_set).flatten(observation)
