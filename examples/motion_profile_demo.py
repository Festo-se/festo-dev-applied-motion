# SPDX-FileCopyrightText: 2026 Festo SE & Co. KG
# SPDX-License-Identifier: MIT

"""Per-move acceleration / deceleration (motion profile) demo for Modbus axes.

COMMISSIONING AND TESTING ONLY: construction opens Modbus connections,
configures drives, and enables the power stage, even when ``RUN_MOVES`` is
left at ``False``. Replace the addresses, positions, and velocities with
commissioned values and verify the machine is clear before running::

    python examples/motion_profile_demo.py

A motion profile is an optional ``profile`` entry in a move's kinematic
parameters::

    {"X": {"position": 200.0, "velocity": 150.0, "profile": {"acc_pct": 50, "dec_pct": 25}}}

``acc_pct`` / ``dec_pct`` are percentages in (0, 100] of the drive's
configured maximum acceleration / deceleration. They apply to that one move
only; the axis restores its previous values afterwards, also when the move
fails. Only Modbus axes (``LinearAxis``, ``RotaryAxis``, ``EdconAxis``) apply
profiles; see ``docs/examples/motion-profile.md``.

With ``RUN_MOVES = True`` the script makes the same out-and-back X/Y move
once per entry in ``POLICIES`` and prints how long each took, so the effect of
each profile can be compared on the machine.
"""

import logging
import time
from collections import deque

from applied_motion import Gantry, LinearAxis

RUN_MOVES = False  # Set True only on a commissioned, clear machine.

# Two positions the X/Y move travels between (mm). Illustrative values.
START = {"X": 100.0, "Y": 100.0}
TARGET = {"X": 250.0, "Y": 180.0}
VELOCITY_MM_S = 150.0

# Named profiles chosen by the caller. The library has no policy concept of its
# own: a "policy" is simply which profile your code attaches to which moves.
POLICIES = {
    "drive default": None,  # no profile: the drive's configured acc / dec
    "fast": {"acc_pct": 100, "dec_pct": 100},
    "gentle landing": {"acc_pct": 70, "dec_pct": 25},  # brakes softly at the target
    "gentle": {"acc_pct": 25, "dec_pct": 25},  # e.g. carrying liquid or an unsecured part
}

logger = logging.getLogger(__name__)


def xy_moves(target: dict[str, float], profile: dict[str, float] | None) -> deque:
    """One X move and one Y move to *target*, both with *profile* (if any)."""
    moves = deque()
    for axis_name in ("X", "Y"):
        params = {"position": target[axis_name], "velocity": VELOCITY_MM_S, "position_type": "absolute"}
        if profile is not None:
            params["profile"] = profile
        moves.append({axis_name: params})
    return moves


def main() -> None:
    """Connect, then (optionally) time the same X/Y move under each profile."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    axes = {
        "X": LinearAxis(name="X", ip="192.168.0.100"),
        "Y": LinearAxis(name="Y", ip="192.168.0.101"),
    }

    try:
        with Gantry(axes=axes, concurrent_axes={"X": axes["X"], "Y": axes["Y"]}) as gantry:
            logger.info("Connected to gantry: %s", gantry)
            if not RUN_MOVES:
                logger.info("RUN_MOVES is False: no motion. Location: %s", gantry.get_location())
                return

            gantry.move_to(xy_moves(START, None), concurrent=True)
            for name, profile in POLICIES.items():
                t0 = time.monotonic()
                gantry.move_to(xy_moves(TARGET, profile), concurrent=True)
                out_s = time.monotonic() - t0
                t0 = time.monotonic()
                gantry.move_to(xy_moves(START, profile), concurrent=True)
                back_s = time.monotonic() - t0
                print(f"{name:15s} profile={profile}: out {out_s:.2f} s, back {back_s:.2f} s")

    except KeyboardInterrupt:
        logger.info("Stopping axis motion after interruption")
        for axis_name, axis in axes.items():
            try:
                axis.stop_motion_task()
            except Exception as exc:
                logger.error("Error stopping motion task for %s: %s", axis_name, exc)
    finally:
        for axis in axes.values():
            axis.close()


if __name__ == "__main__":
    main()
