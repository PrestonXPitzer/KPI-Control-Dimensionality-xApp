"""Contracts for the experiment-only online gNB MAC controller.

The command is deliberately a complete snapshot: scheduler code must never
observe a mix of values from two campaign epochs.
"""
from __future__ import annotations

import re

from .runner import TrialError


def action_snapshot(config: dict) -> dict:
    return {
        "dl_max_mcs": config["mcs"]["dl_max"],
        "ul_max_mcs": config["mcs"]["ul_max"],
        "dl_harq_round_max": config["harq"]["dl_max_rounds"],
        "ul_harq_round_max": config["harq"]["ul_max_rounds"],
        "min_grant_prb": config["scheduler"]["min_grant_prb"],
    }


def command(epoch_id: str, action: dict) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9_.+-]+", epoch_id):
        raise ValueError("epoch_id contains unsupported characters")
    # Keep below OAI telnet's small history/parser buffers. The controller
    # command has a fixed positional wire format; artifact acknowledgements
    # remain self-describing.
    return "ranlab mac set " + epoch_id + " " + " ".join(
        str(int(action[key])) for key in ("dl_max_mcs", "ul_max_mcs",
        "dl_harq_round_max", "ul_harq_round_max", "min_grant_prb"))


def acknowledgement(epoch_id: str, action: dict) -> str:
    return "RANLAB_MAC_CONTROL_APPLIED epoch=" + epoch_id + " " + " ".join(
        f"{key}={int(action[key])}" for key in ("dl_max_mcs", "ul_max_mcs",
        "dl_harq_round_max", "ul_harq_round_max", "min_grant_prb"))


def readback(action: dict) -> str:
    return "RANLAB_MAC_CONTROL_READBACK " + " ".join(
        f"{key}={int(action[key])}" for key in ("dl_max_mcs", "ul_max_mcs",
        "dl_harq_round_max", "ul_harq_round_max", "min_grant_prb"))


def apply(rt, epoch_id: str, action: dict) -> str:
    """Set and verify one atomic action snapshot through the local gNB telnet port."""
    marker = acknowledgement(epoch_id, action)
    payload = command(epoch_id, action)
    # One command per connection: OAI's telnet reader treats multiple frames
    # on a connection as one buffer. The scheduler emits the readback marker
    # only after it owns and applies the queued snapshot.
    set_shell = ("exec 3<>/dev/tcp/127.0.0.1/9091; "
                 f"printf '{payload}\\n' >&3; sleep 1; "
                 "printf 'exit\\n' >&3; sleep 1; exec 3>&-")
    reply = rt.execute("oai-gnb", "bash", "-lc", set_shell, check=False)
    active = readback(action)
    logs = rt.logs("oai-gnb")
    if reply.returncode or marker not in logs or active not in logs:
        raise TrialError(f"gNB MAC controller did not acknowledge {epoch_id}: "
                         f"set_exit={reply.returncode}; marker={marker!r}; "
                         f"readback={active!r}")
    return marker
