# SPDX-FileCopyrightText: 2026 Festo SE & Co. KG
# SPDX-License-Identifier: MIT

"""Direct, configuration-driven demo for the Modbus/festo-edcon backend.

COMMISSIONING AND TESTING ONLY: construction opens Modbus connections,
configures drives, and enables the power stage, even when the action constants
are left at their defaults. Edit the constants only for a commissioned bench.
The Configurator-owned consolidated configuration for the selected logical
system contains the Modbus component ``gantry_2``; its addresses are
illustrative, not universal defaults.
The config's ``axes`` mapping defines every axis. ``MOVEMENTS`` defines order.

Run only after commissioning and safety checks::

    python examples/edcon_demo.py
"""

import json
import logging
from collections import deque

from applied_motion import Gantry
from configurator import load_consolidated_config


GANTRY_NAME = "gantry_2"
RUN_REFERENCING = False
HOME_GANTRY = False
MOVEMENTS = []  # Add one-axis movement dicts in desired execution order.

logger = logging.getLogger(__name__)


def main() -> None:
    """Connect to the configured gantry and run the selected demo actions."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    with Gantry(
        config=load_consolidated_config(),
        name=GANTRY_NAME,
        run_referencing=RUN_REFERENCING,
    ) as gantry:
        logger.info("Connected to gantry: %s", gantry)

        if HOME_GANTRY:
            gantry.home()

        if MOVEMENTS:
            gantry.move_to(deque(MOVEMENTS))

        print("Location:", json.dumps(gantry.get_location(), indent=2))
        print("Status:", json.dumps(gantry.get_status(), indent=2))


if __name__ == "__main__":
    main()
