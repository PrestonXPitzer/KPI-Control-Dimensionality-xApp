"""Episode-local UE identity bookkeeping for explicitly identified UEs.

This module does not infer subscriber identity from an RNTI or an E2 RAN UE
ID. An upstream component must provide a stable, episode-local source key.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class UEIdentity:
    logical_id: str
    source_key: str
    rnti: str | None
    e2_ue_id: str | None
    connected: bool
    generation: int


class IdentityConflict(ValueError):
    """An active radio identifier already belongs to another UE."""


class UEIdentityTracker:
    """Assign non-recycled logical IDs and enforce exclusive active bindings.

    Call ``depart`` before changing an active identity's radio bindings. A
    subsequent ``attach`` with the same source key is a reattachment and
    preserves the logical ID while incrementing its attachment generation.
    Identifiers absent from an event remain unavailable; they are never guessed.
    """

    def __init__(self):
        self._identities = {}
        self._active_rnti = {}
        self._active_e2 = {}

    @staticmethod
    def _check(value, name, *, optional=False):
        if value is None and optional:
            return
        if not isinstance(value, str) or not value:
            raise ValueError(f"{name} must be a nonempty string" + (" or None" if optional else ""))

    def attach(self, source_key, *, rnti=None, e2_ue_id=None):
        self._check(source_key, "source_key")
        self._check(rnti, "rnti", optional=True)
        self._check(e2_ue_id, "e2_ue_id", optional=True)
        if rnti is None and e2_ue_id is None:
            raise ValueError("attach requires an RNTI or E2 UE ID")
        previous = self._identities.get(source_key)
        if previous is not None and previous.connected:
            if (previous.rnti, previous.e2_ue_id) == (rnti, e2_ue_id):
                return previous
            raise IdentityConflict("depart before changing an active UE's identifiers")
        for value, index in ((rnti, self._active_rnti), (e2_ue_id, self._active_e2)):
            if value is not None and value in index:
                raise IdentityConflict("radio identifier already belongs to another active UE")
        identity = UEIdentity(previous.logical_id if previous else f"ue-{len(self._identities):04d}",
                              source_key, rnti, e2_ue_id, True,
                              previous.generation + 1 if previous else 1)
        self._identities[source_key] = identity
        if rnti is not None:
            self._active_rnti[rnti] = source_key
        if e2_ue_id is not None:
            self._active_e2[e2_ue_id] = source_key
        return identity

    def depart(self, source_key, *, generation):
        self._check(source_key, "source_key")
        identity = self._identities.get(source_key)
        if identity is None or not identity.connected or type(generation) is not int or generation != identity.generation:
            raise IdentityConflict("unknown, disconnected, or stale UE attachment")
        if identity.rnti is not None:
            del self._active_rnti[identity.rnti]
        if identity.e2_ue_id is not None:
            del self._active_e2[identity.e2_ue_id]
        departed = UEIdentity(identity.logical_id, source_key, None, None, False, identity.generation)
        self._identities[source_key] = departed
        return departed

    def get(self, source_key):
        return self._identities.get(source_key)

    def resolve(self, *, rnti=None, e2_ue_id=None):
        self._check(rnti, "rnti", optional=True)
        self._check(e2_ue_id, "e2_ue_id", optional=True)
        if (rnti is None) == (e2_ue_id is None):
            raise ValueError("resolve requires exactly one radio identifier")
        key = self._active_rnti.get(rnti) if rnti is not None else self._active_e2.get(e2_ue_id)
        return self._identities.get(key)
