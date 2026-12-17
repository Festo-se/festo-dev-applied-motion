# SPDX-FileCopyrightText: 2026 Festo SE & Co. KG
# SPDX-License-Identifier: MIT

"""Explicit linear EDCON axis implementation."""

import logging
from math import inf

from .edcon_axis import EdconAxis

logger = logging.getLogger(__name__)

# trxWindow, target position window (P1.469.0.0, REAL, metres on a linear drive). The drive reports "target position
# reached" (ZSW1 bit 10), which ends a blocking position_task, once the axis is within this distance of the target.
# Used by: LinearAxis._configure_target_window (writes it, then reads it back to check)
_PNU_TARGET_WINDOW = 11153


class LinearAxis(EdconAxis):
    """Recommended explicit EDCON axis for linear motion in mm and mm/s.

    Use this class for new linear Modbus axes. It preserves the behavior of
    direct ``EdconAxis`` construction while making the coordinate type explicit;
    ``EdconAxis`` remains available for existing code.
    """

    _coordinate_kind = "linear"

    def __init__(
        self,
        name: str,
        ip: str,
        run_referencing: bool = False,
        max_position: float = inf,
        min_position: float = -inf,
        target_window_m: float | None = None,
    ) -> None:
        """Initialise the axis and establish a Modbus connection.

        Takes the same arguments as [`EdconAxis`][applied_motion.backends.edcon_axis.EdconAxis], plus
        ``target_window_m``.

        Args:
            name: Human-readable axis label used in log messages and equality
                checks.  Axis labels are unique within a gantry.
            ip: IPv4 address of the Festo drive's Modbus TCP interface.
            run_referencing: When ``True``, perform a homing (referencing)
                sequence during construction.  Defaults to ``False``.
            max_position: Optional max position limitation, if the drive is restricted
                more than the internal SW limit position check.
            min_position: Optional min position limitation, if the drive is restricted
                more than the internal SW limit position check.
            target_window_m: Optional target position window in metres, written to the
                drive (PNU 11153) during construction, before the power stage is enabled.
                A move ends when the axis is within this distance of its target, so the
                window bounds the final position error. The drive does not store the value
                across a power cycle, so it is written on every construction. ``None``
                (default) leaves the drive's value unchanged.

        Raises:
            ValueError: If ``target_window_m`` is given and is not a positive number.
        """
        if target_window_m is not None and (
            isinstance(target_window_m, bool) or not isinstance(target_window_m, (int, float)) or target_window_m <= 0
        ):
            raise ValueError(f"target_window_m must be a positive number of metres, got {target_window_m!r}")
        self._target_window_m = None if target_window_m is None else float(target_window_m)
        super().__init__(
            name=name,
            ip=ip,
            run_referencing=run_referencing,
            max_position=max_position,
            min_position=min_position,
        )

    def _configure_axis_specific_parameters(self) -> None:
        """Write the target position window if one was requested."""
        if self._target_window_m is not None:
            self._configure_target_window(self._target_window_m)

    def _configure_target_window(self, target_window_m: float) -> None:
        """Write the target position window (PNU 11153), read it back and log both values.

        Args:
            target_window_m: Target position window in metres.
        """
        written = self.com.write_pnu(_PNU_TARGET_WINDOW, value=target_window_m)
        read_back = self.com.read_pnu(_PNU_TARGET_WINDOW)
        logger.info(
            "Axis '%s': target window (PNU %s) set to %s m, read back %s m",
            self.name,
            _PNU_TARGET_WINDOW,
            target_window_m,
            read_back,
        )
        if not written or read_back is None or abs(read_back - target_window_m) > 1e-9:
            logger.warning(
                "Axis '%s': target window not applied (write ok=%s, requested %s m, read back %s m)",
                self.name,
                written,
                target_window_m,
                read_back,
            )
