# SPDX-FileCopyrightText: 2026 Festo SE & Co. KG
# SPDX-License-Identifier: MIT

"""Manual direct-drive motion demo for a rotary EDCON axis.

Set the drive IP and motion values for the commissioned hardware before use.
Referencing and motion can move the mechanism; verify the travel is clear.
"""

import logging

from applied_motion.backends.rotary_axis import RotaryAxis


DRIVE_IP = "192.168.0.110"
RUN_REFERENCING = False
MOVE_DEGREES = 10.0
VELOCITY_DEGREES_PER_SECOND = 5.0

logger = logging.getLogger(__name__)


def main() -> None:
    """Optionally reference a rotary axis, move it, and release its connection."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    axis = RotaryAxis(name="R", ip=DRIVE_IP, run_referencing=RUN_REFERENCING)
    try:
        if not axis.is_homed():
            raise RuntimeError("Axis is not referenced; set RUN_REFERENCING=True only if homing is safe")

        logger.info("Starting a relative move of %s degrees", MOVE_DEGREES)
        if not axis.move(
            position=MOVE_DEGREES,
            velocity=VELOCITY_DEGREES_PER_SECOND,
            position_type="relative",
        ):
            raise RuntimeError("Rotary move did not complete successfully")
        logger.info("Current position: %s degrees", axis.get_current_axis_position())
    finally:
        axis.close()


if __name__ == "__main__":
    main()
