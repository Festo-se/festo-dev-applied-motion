# SPDX-FileCopyrightText: 2026 Festo SE & Co. KG
# SPDX-License-Identifier: MIT

"""Bounded hardware demo for the Modbus gantry backend.

This standalone script is not part of the importable library. It connects to
real Festo CMMT drives at the illustrative IP addresses below. Construction
opens Modbus connections, configures drives, and enables the power stage.
Replace the addresses and positions with commissioned values and verify the
machine is clear before running::

    python examples/gantry_demo.py

The script issues one finite four-axis move batch and then reads status; it
does not loop continuously.

The ``axes`` mapping defines the gantry inventory. The ``moves`` deque below
sets the requested move order; construction order is not motion order.
"""

import logging

from collections import deque

from applied_motion import LinearAxis, Gantry

logger = logging.getLogger(__name__)


def main() -> None:
    """Run one bounded festo-edcon demo batch on configured hardware."""
    logging.basicConfig(
        level=logging.DEBUG,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    axes = {
        "X": LinearAxis(name="X", ip="192.168.0.100"),
        "Y": LinearAxis(name="Y", ip="192.168.0.101"),
        "ZG": LinearAxis(name="ZG", ip="192.168.0.102", run_referencing=True),
        "ZP": LinearAxis(name="ZP", ip="192.168.0.103", run_referencing=True),
    }

    try:
        with Gantry(axes=axes) as gantry:
            moves = deque(
                [
                    {
                        "X": {
                            "position": 192.23012889999998,
                            "velocity": 100.0,
                            "position_type": "absolute",
                        }
                    },
                    {
                        "Y": {
                            "position": 147.08970470000003,
                            "velocity": 100.0,
                            "position_type": "absolute",
                        }
                    },
                    {
                        "ZP": {
                            "position": 0.0,
                            "velocity": 100.0,
                            "position_type": "absolute",
                        }
                    },
                    {
                        "ZG": {
                            "position": 64.84794609999999,
                            "velocity": 100.0,
                            "position_type": "absolute",
                        }
                    },
                ]
            )

            gantry.move_to(moves)

            for axis_name, axis in axes.items():
                if axis.fault_present():
                    logger.warning("Fault present on %s", axis_name)
                logger.info("%s: %s", axis_name, axis.fault_string())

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
