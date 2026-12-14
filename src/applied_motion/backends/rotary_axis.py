# SPDX-FileCopyrightText: 2026 Festo SE & Co. KG
# SPDX-License-Identifier: MIT

"""Degree-based rotary EDCON axis implementation."""

from applied_motion.backends.edcon_axis import EdconAxis

_POSITION_READBACK_EXTRA_DECIMAL_PLACES = 3


class RotaryAxis(EdconAxis):
    """EDCON axis whose public position and velocity units are degrees.

    Rotary coordinates convert through revolutions and the commissioned EDCON
    position/velocity scales. The commissioned modulo mode and clipping bounds
    are read from the drive before the power stage is enabled.
    """

    position_unit = "degrees"
    velocity_unit = "degrees/s"
    _coordinate_kind = "rotary"
    _position_unit_label = "degrees"
    _position_limit_inset = 0.0
    _default_input_pos_unit = {"angle": {"unit": "degree", "power": 1}}
    _default_input_vel_unit = {
        "angle": {"unit": "degree", "power": 1},
        "time": {"unit": "s", "power": -1},
    }

    def _read_axis_specific_configuration(self) -> None:
        """Read and validate the commissioned modulo mode and period."""
        requested_mode = self._read_integer_pnu(12113)
        active_mode = self._read_integer_pnu(12118)
        modulo_low = self._read_integer_pnu(832)
        modulo_high = self._read_integer_pnu(833)

        if requested_mode not in (0, 1) or active_mode not in (0, 1):
            raise ValueError("Unsupported EDCON modulo mode value")
        if requested_mode != active_mode:
            raise ValueError("EDCON requested and active modulo modes do not match")
        if active_mode == 1 and modulo_high <= modulo_low:
            raise ValueError("EDCON modulo clipping period must be positive")

        self._modulo_enabled = active_mode == 1
        self._modulo_low_drive_units = modulo_low
        self._modulo_high_drive_units = modulo_high
        self._modulo_period_drive_units = modulo_high - modulo_low
        # The PNUs are decimal exponents for drive units per revolution and
        # revolution/minute, respectively.
        self._position_drive_units_per_revolution = 10 ** (-self._pos_scale_exp)
        self._position_limit_units_per_revolution = self._position_drive_units_per_revolution
        self._position_readback_units_per_revolution = 10 ** (
            _POSITION_READBACK_EXTRA_DECIMAL_PLACES - self._pos_scale_exp
        )
        self._velocity_drive_units_per_revolution_per_minute = 10 ** (-self._vel_scale_exp)

    def _get_drive_position_bounds(self) -> tuple[int, int]:
        """Return the active software and modulo position-bound intersection."""
        software_low, software_high = super()._get_drive_position_bounds()
        if not self._modulo_enabled:
            return software_low, software_high
        return (
            max(software_low, self._modulo_low_drive_units),
            min(software_high, self._modulo_high_drive_units),
        )

    def _read_current_position_drive_units(self) -> int:
        """Convert PNU 2939 readback to the position-task drive units."""
        readback_position = self._read_integer_pnu(2939)
        return int(
            round(
                readback_position
                * self._position_drive_units_per_revolution
                / self._position_readback_units_per_revolution
            )
        )

    def get_current_axis_position(self) -> float:
        """Return the high-resolution PNU 2939 position in degrees.

        Returns:
            Current rotary position in degrees.
        """
        readback_position = self._read_integer_pnu(2939)
        return readback_position * 360.0 / self._position_readback_units_per_revolution

    def _drive_position_bound_to_axis_unit(self, position: int | float) -> float:
        """Convert a position-limit PNU value to degrees using its PNU scale."""
        return position * 360.0 / self._position_limit_units_per_revolution

    def _valid_position(self, position: int | float, input_unit: dict, invert: bool = False) -> float:
        """Convert between degrees and EDCON rotary position units."""
        if input_unit != getattr(self, "input_pos_unit", self._default_input_pos_unit):
            raise ValueError("Rotary position conversion requires degree units")
        scale = self._position_drive_units_per_revolution
        if invert:
            return position * 360.0 / scale
        return position / 360.0 * scale

    def _valid_velocity(self, velocity: int | float, input_unit: dict, invert: bool = False) -> float:
        """Convert between degrees/second and drive units per revolution/minute."""
        if input_unit != self.input_vel_unit:
            raise ValueError("Rotary velocity conversion requires degrees/second units")
        scale = self._velocity_drive_units_per_revolution_per_minute
        if invert:
            return velocity * 360.0 / (60.0 * scale)
        return velocity * 60.0 / 360.0 * scale
