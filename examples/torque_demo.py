# SPDX-FileCopyrightText: 2026 Festo SE & Co. KG
# SPDX-License-Identifier: MIT

"""Torque read demo for a Modbus axis.

COMMISSIONING AND TESTING ONLY: construction opens a Modbus connection,
configures the drive, and enables the power stage, even when ``RUN_MOVES`` is
left at ``False``. Replace the address, positions, and velocity with
commissioned values and verify the machine is clear before running::

    python examples/torque_demo.py

``read_torque()`` reads the motor's actual torque (``torqueActDrive``, PNU 11070)
in N m through the drive's parameter mailbox, one transaction per call, and
returns ``None`` when a read fails. It is safe to call from a second thread
while the axis moves. Only Modbus axes (``LinearAxis``, ``RotaryAxis``,
``EdconAxis``) have it; see ``docs/examples/torque.md``.

With ``RUN_MOVES = True`` the script moves the axis out and back while a
background thread samples its torque at ``SAMPLE_HZ``, then prints the sample
count, failed reads, and minimum / mean / maximum torque for each leg.
"""

import logging
import threading
import time

from applied_motion import LinearAxis

RUN_MOVES = False  # Set True only on a commissioned, clear machine.

AXIS_NAME = "ZP"
AXIS_IP = "192.168.0.103"

# The two positions the move travels between (mm) and its velocity. Illustrative values.
START_MM = 20.0
TARGET_MM = 60.0
VELOCITY_MM_S = 10.0

SAMPLE_HZ = 40.0  # Each sample is one mailbox transaction; the achieved rate depends on the network.
STANDSTILL_READS = 5

logger = logging.getLogger(__name__)


class TorqueSampler:
    """Read an axis's torque at a fixed rate on a background thread."""

    def __init__(self, axis: LinearAxis, hz: float) -> None:
        """Sample *axis* at *hz* readings per second once started."""
        self.axis = axis
        self.period_s = 1.0 / hz
        self.samples: list[float | None] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.is_set():
            tick = time.monotonic()
            self.samples.append(self.axis.read_torque())
            self._stop.wait(max(0.0, self.period_s - (time.monotonic() - tick)))

    def __enter__(self) -> "TorqueSampler":
        """Start sampling."""
        self._thread.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        """Stop sampling and wait for the thread."""
        self._stop.set()
        self._thread.join(timeout=2.0)


def summarise(label: str, samples: list[float | None], duration_s: float = 0.0) -> None:
    """Print the sample count, failed reads, and min / mean / max torque."""
    readings = [value for value in samples if value is not None]
    failed = len(samples) - len(readings)
    count = f"{len(samples)} samples" + (f" ({len(samples) / duration_s:.0f} /s)" if duration_s > 0 else "")
    if not readings:
        print(f"{label}: {count}, {failed} failed, no readings")
        return
    mean = sum(readings) / len(readings)
    print(
        f"{label}: {count}, {failed} failed, "
        f"torque min {min(readings):.4f} / mean {mean:.4f} / max {max(readings):.4f} N m"
    )


def main() -> None:
    """Connect, read torque at standstill, then (optionally) sample it during a move."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    axis = LinearAxis(name=AXIS_NAME, ip=AXIS_IP)

    try:
        standstill = [axis.read_torque() for _ in range(STANDSTILL_READS)]
        summarise("standstill", standstill)
        if not RUN_MOVES:
            logger.info("RUN_MOVES is False: no motion.")
            return

        axis.move(position=START_MM, velocity=VELOCITY_MM_S)
        for label, target in (("out", TARGET_MM), ("back", START_MM)):
            with TorqueSampler(axis, SAMPLE_HZ) as sampler:
                t0 = time.monotonic()
                axis.move(position=target, velocity=VELOCITY_MM_S)
                duration_s = time.monotonic() - t0
            summarise(f"{label} ({duration_s:.2f} s)", sampler.samples, duration_s)

    except KeyboardInterrupt:
        logger.info("Stopping axis motion after interruption")
        try:
            axis.stop_motion_task()
        except Exception as exc:
            logger.error("Error stopping motion task for %s: %s", AXIS_NAME, exc)
    finally:
        axis.close()


if __name__ == "__main__":
    main()
