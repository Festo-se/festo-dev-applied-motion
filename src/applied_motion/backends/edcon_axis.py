# SPDX-FileCopyrightText: 2026 Festo SE & Co. KG
# SPDX-License-Identifier: MIT

"""Modbus TCP axis backend — direct per-drive edcon/CMMT connection.

[`EdconAxis`][applied_motion.backends.edcon_axis.EdconAxis] is the original Festo gantry axis implementation. It
connects directly to an individual CMMT servo/stepper drive via Modbus TCP
using the ``festo-edcon`` library. For new applications, use the explicit
[`LinearAxis`][applied_motion.backends.linear_axis.LinearAxis] class for linear
axes or [`RotaryAxis`][applied_motion.backends.rotary_axis.RotaryAxis] for
rotary axes. `EdconAxis` remains available for existing code and exposes the
linear millimetre-based API that satisfies
[`Axis`][applied_motion.backends.axis_protocol.Axis].

This backend is appropriate when each drive is individually addressable on the
network and [`Gantry`][applied_motion.applied_motion.Gantry] manages concurrency in
Python.

For coordinated multi-axis motion managed by a CECC-X PLC using the Festo Easy
Positioning API, use [`FPosBAxis`][applied_motion.backends.fposbapi_axis.FPosBAxis]
with the FPosBAPI backend instead.

"""

import logging
from collections.abc import Callable, Mapping
from math import inf, isnan
from typing import cast

from threading import Thread

from edcon.edrive.com_modbus import ComModbus
from edcon.edrive.motion_handler import MotionHandler

from applied_motion.backends import edcon_mailbox

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------------------------------------------------
# Module constants
# ---------------------------------------------------------------------------------------------------------------------

# Seconds to wait for the move thread to exit after a timed-out move is stopped. stop_motion_task() has already
# waited for standstill, so the thread only has to notice; the wait must not scale with the move timeout.
# Used by: EdconAxis.move
_STOP_JOIN_TIMEOUT_S = 1.0

# Keys allowed in a per-move ``profile`` mapping: acceleration / deceleration overrides, each a percentage in
# (0, 100] of the drive's configured maximum.
# Used by: _validated_profile (called from EdconAxis.move)
_PROFILE_KEYS = ("acc_pct", "dec_pct")

# Drive parameter numbers (PNUs): the CMMT drive's numeric IDs for its parameters, read/written through the
# parameter mailbox. Each comment gives the parameter's name, its P1.x.y.z ID, data type and unit.

# torqueActDrive (P1.151.0, REAL, N m): actual torque of the motor.
# Used by: EdconAxis.read_torque
TORQUE_ACT_PNU = 11070

# trxWindow, target position window (P1.469.0.0, REAL, metres). The drive reports "target position reached"
# (ZSW1 bit 10), which ends a blocking position_task, once the axis is within this distance of the target.
# Used by: EdconAxis._configure_target_window (writes it, then reads it back to check)
_PNU_TARGET_WINDOW = 11153

# Drive parameter (PNU) reference — useful when extending move()/limit handling:
#   working stroke: P1.1196.0.0, PNU 11298.0
#   negative limit position: P1.4629.0.0, PNU 11584.0
#   positive limit position: P1.4630.0.0, PNU 11585.0
#   Parameters with units m or mm in FAS Config sets
#   Max Search Stroke in positive direction: P1.8412.0.0, PNU 11730.0
#   Max Search Stroke in negative direction: P1.8413.0.0, PNU 11731.0
#   Axis zero point offset: P1.8416.0.0, PNU 11734.0
#   Offset position relative: P1.102222.0.0, PNU 13072.0
#   Limit value remaining distance: P1.4685.0.0, PNU 11627.0
# TODO: INDICATE WHICH FIRMWARE VERSION THIS IS SUPPORTEDBY (DEPENDENT ON EDCON)


def _validated_profile(profile: object) -> dict[str, float]:
    """Return the acceleration / deceleration overrides of a move profile.

    Args:
        profile: Mapping with optional ``acc_pct`` and ``dec_pct`` keys, each a
            percentage of the drive's configured maximum, in (0, 100].

    Returns:
        The given overrides as floats.

    Raises:
        ValueError: If *profile* is not a mapping, has unknown keys, or a value
            is not a number in (0, 100].
    """
    if not isinstance(profile, Mapping):
        raise ValueError(f"profile must be a mapping with keys {_PROFILE_KEYS}, got {profile!r}")
    unknown = [key for key in profile if key not in _PROFILE_KEYS]
    if unknown:
        raise ValueError(f"profile has unknown keys {unknown}; expected {_PROFILE_KEYS}")
    overrides: dict[str, float] = {}
    for key, value in cast(Mapping[str, object], profile).items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value <= 100:
            raise ValueError(f"profile {key!r} must be a percentage in (0, 100], got {value!r}")
        overrides[key] = float(value)
    return overrides


# TODO: Process Data communnication failed error on exiting a running program where drive is connected
class EdconAxis(MotionHandler):
    """Legacy Modbus TCP axis: direct festo-edcon ``MotionHandler`` connection.

    This implementation wraps low-level Modbus communication and
    position/velocity conversion behind a linear millimetre-based API. Prefer
    [`LinearAxis`][applied_motion.backends.linear_axis.LinearAxis] for new
    linear-axis code, or [`RotaryAxis`][applied_motion.backends.rotary_axis.RotaryAxis]
    for rotary axes. Both reuse this class's connection and motion lifecycle.

    Attributes:
        name: Human-readable label for this axis (e.g. ``"X"``).
        ip: IPv4 address of the drive's Modbus TCP endpoint.
        com: Active `ComModbus` connection.
        max_speed: Maximum achievable speed in drive velocity units.
        max_position: Maximum achievable position in the axis's public unit.
        min_position: Minimum achievable position in the axis's public unit.
    """

    max_position: float
    min_position: float
    max_velocity: float
    min_velocity: float
    max_position_fas_units: int
    min_position_fas_units: int
    max_velocity_fas_units: int
    min_velocity_fas_units: int

    position_unit = "mm"
    velocity_unit = "mm/s"
    _coordinate_kind = "linear"
    _position_unit_label = "mm"
    _position_limit_inset = 1.0
    _default_input_pos_unit = {"distance": {"unit": "m", "power": 1, "power_of_ten": -3}}
    _default_input_vel_unit = {
        "distance": {"unit": "m", "power": 1, "power_of_ten": -3},
        "time": {"unit": "s", "power": -1, "power_of_ten": 1},
    }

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

        Creates the `ComModbus` connection,
        initialises the parent `MotionHandler`,
        reads the software-limit PNUs, and optionally triggers homing.

        Args:
            name: Human-readable axis label used in log messages and equality
                checks.  Axis labels are unique within a gantry.
            ip: IPv4 address of the Festo drive's Modbus TCP interface.
            run_referencing: When ``True``, perform a homing (referencing)
                sequence during construction.  Defaults to ``False``.
            max_position: Optional max position limitation, if the drive is restricted
                more than the internal SW limit position check. This avoids an issue where
                traversing toward the actual endstop is interrupted because the interia of
                the motion causes the drive to overshoot the limit position, throwing an error
                and interrupting the power stage on state.
            min_position: Optional min position limitation, if the drive is restricted
                more than the internal SW limit position check. This avoids an issue where
                traversing toward the actual endstop is interrupted because the interia of
                the motion causes the drive to overshoot the limit position, throwing an error
                and interrupting the power stage on state.
            target_window_m: Optional target position window in metres, written to the
                drive (PNU 11153) during construction. A move ends when the axis is within
                this distance of its target, so the window bounds the final position error.
                The drive does not store the value across a power cycle, so it is written on
                every construction. ``None`` (default) leaves the drive's value unchanged.

        Raises:
            ValueError: If ``target_window_m`` is given and is not a positive number.
        """
        if target_window_m is not None and (
            isinstance(target_window_m, bool) or not isinstance(target_window_m, (int, float)) or target_window_m <= 0
        ):
            raise ValueError(f"target_window_m must be a positive number of metres, got {target_window_m!r}")
        self.name = name
        self.ip = ip
        self._closed = False
        self._power_stage_enable_attempted = False

        try:
            self.com = ComModbus(self.ip)
            # Before any PNU access (the reads below): serialise mailbox transactions and poll for completion.
            edcon_mailbox.install(self.com)
            super().__init__(self.com)
            self.acknowledge_faults()
            # self.home()
            logger.info("Axis '%s': initialized", self.name)
            # TODO: Get Software limit switch config status from Drive
            self.configure_software_limit_switch(self.com.read_pnu(11583))
            logger.info("Axis '%s': software limit switch configured", self.name)

            self._neg_sw_limit = self.com.read_pnu(834)
            self._pos_sw_limit = self.com.read_pnu(835)
            self._min_vel = self.com.read_pnu(11212)
            self._max_vel = self.com.read_pnu(11213)
            self._pos_scale_exp = self.com.read_pnu(11724)
            self._vel_scale_exp = self.com.read_pnu(11725)

            self.input_pos_unit = self._default_input_pos_unit
            self.input_vel_unit = self._default_input_vel_unit
            self._read_axis_specific_configuration()

            if isnan(min_position) or isnan(max_position):
                raise ValueError("Configured position limits cannot be NaN")

            drive_min, drive_max = self._get_drive_position_bounds()
            effective_min = max(min_position, self._drive_position_bound_to_axis_unit(drive_min))
            effective_max = min(max_position, self._drive_position_bound_to_axis_unit(drive_max))
            if effective_min > effective_max:
                raise ValueError("Configured and EDCON drive position limits do not overlap")
            if effective_min != effective_max:
                effective_min += self._position_limit_inset
                effective_max -= self._position_limit_inset
            if effective_min > effective_max:
                raise ValueError("Effective position limits are empty after applying the axis inset")
            self.min_position = effective_min  # TODO: Fix overshooting following error in drive control
            self.max_position = effective_max

            self.max_velocity = self._valid_velocity(self._max_vel, self.input_vel_unit, invert=True)
            self.min_velocity = self._valid_velocity(self._min_vel, self.input_vel_unit, invert=True)

            logger.info(
                "Axis '%s': SW limits loaded — neg=%s, pos=%s (drive units)",
                self.name,
                self._neg_sw_limit,
                self._pos_sw_limit,
            )
            logger.info(
                "Axis '%s': SW limits loaded — neg=%s, pos=%s (standard units)",
                self.name,
                self.min_position,
                self.max_position,
            )

            if target_window_m is not None:
                self._configure_target_window(float(target_window_m))

            if self.fault_present():
                logger.warning("Axis '%s': fault present on init", self.name)
            logger.debug("Axis '%s' fault string: %s", self.name, self.fault_string())
            logger.debug("Axis '%s' current fault code: %s", self.name, self.current_fault_code())
            self.acknowledge_faults()
            self._power_stage_enable_attempted = True
            self.enable_powerstage()

            if run_referencing:
                logger.info("Axis '%s': referencing requested during initialization", self.name)
                self.home()
        except Exception:
            try:
                self.close()
            except Exception:
                logger.exception("Axis '%s': cleanup after initialization failure failed", self.name)
            raise

    def _read_axis_specific_configuration(self) -> None:
        """Load coordinate-specific drive state before enabling the power stage."""

    def _get_drive_position_bounds(self) -> tuple[int, int]:
        """Return the drive position bounds in raw EDCON units."""
        return self._neg_sw_limit, self._pos_sw_limit

    def _read_integer_pnu(self, pnu: int) -> int:
        """Read an integer PNU value."""
        return int(self.com.read_pnu(pnu))

    def _read_current_position_drive_units(self) -> int:
        """Read the current position in the units expected by position tasks."""
        return int(super().current_position())

    def _drive_position_bound_to_axis_unit(self, position: int | float) -> float:
        """Convert a PNU position bound from drive units to the public axis unit."""
        return self._valid_position(position, self.input_pos_unit, invert=True)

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

    def close(self) -> None:
        """Disable the power stage and release this axis's Modbus I/O.

        Cleanup is attempted once, even if one of the operations fails. The
        first failure is re-raised after both cleanup operations are attempted.

        Raises:
            Exception: The first error raised while disabling the power stage
                or stopping Modbus I/O.
        """
        if getattr(self, "_closed", False):
            return
        self._closed = True

        first_error: Exception | None = None
        if getattr(self, "_power_stage_enable_attempted", False):
            try:
                self.disable_powerstage()
            except Exception as exc:
                logger.exception("Axis '%s': failed to disable power stage during close", self.name)
                first_error = exc

        com = getattr(self, "com", None)
        if com is not None and getattr(com, "io_thread", None) is not None:
            try:
                com.stop_io()
            except Exception as exc:
                logger.exception("Axis '%s': failed to stop Modbus I/O during close", self.name)
                if first_error is None:
                    first_error = exc

        if first_error is not None:
            raise first_error

    def __del__(self) -> None:
        """Best-effort fallback for axes that were not explicitly closed."""
        try:
            self.close()
        except Exception:
            logger.exception("Axis '%s': best-effort cleanup failed", getattr(self, "name", "unknown"))
        try:
            super().__del__()
        except Exception:
            logger.debug("Axis '%s': parent destructor cleanup failed", getattr(self, "name", "unknown"), exc_info=True)

    def __repr__(self) -> str:
        """Return an unambiguous string representation of the axis."""
        return f"EdconAxis(name={self.name!r}, ip={self.ip!r})"

    def __eq__(self, other: object) -> bool:
        """Return True when *other* represents the same physical axis.

        Args:
            other: Object to compare against.

        Returns:
            ``True`` if *other* is a [`EdconAxis`][applied_motion.backends.edcon_axis.EdconAxis] with the same
            ``name`` and ``ip``; ``False`` otherwise.

        Raises:
            NotImplementedError: If *other* is not a [`EdconAxis`][applied_motion.backends.edcon_axis.EdconAxis].
        """
        if not isinstance(other, EdconAxis):
            return False
        return self._coordinate_kind == other._coordinate_kind and self.name == other.name and self.ip == other.ip

    def __hash__(self) -> int:
        """Return a hash derived from the axis identity fields.

        Uses the same fields as [`__eq__`][applied_motion.backends.edcon_axis.EdconAxis.__eq__] so that equal axes have
        equal hashes, making [`EdconAxis`][applied_motion.backends.edcon_axis.EdconAxis] safe to use in sets and
        as dict keys.
        """
        return hash((self._coordinate_kind, self.name, self.ip))

    # TODO: Use attrs?
    def home(self, rehome_if_referenced: bool = True) -> bool:
        """Home the axis by running a referencing task.

        Acknowledges any faults, enables the power stage, and then
        executes a blocking referencing task to establish the axis zero
        point.

        Args:
            rehome_if_referenced: When ``True`` (default), always run the referencing task.
                When ``False``, skip it if the drive already reports a valid
                reference, so the call only acknowledges faults and enables
                the power stage (e.g. recovery after an emergency stop)
                without moving the axis to its reference switch.

        Raises:
            MovementError: If the referencing task reports failure (fault
                during the run, or the drive not ready for motion).
        """
        logger.info("Axis '%s': starting homing sequence (rehome_if_referenced=%s)", self.name, rehome_if_referenced)
        self.acknowledge_faults()
        self._power_stage_enable_attempted = True
        self.enable_powerstage()
        if not rehome_if_referenced and self.referenced():
            logger.info("Axis '%s': already referenced, referencing run skipped", self.name)
            return True
        res = self.referencing_task(nonblocking=False)

        logger.info("Axis '%s': homing result=%s", self.name, res)
        if not res:
            # Local import: applied_motion.applied_motion imports this module.
            from applied_motion.applied_motion import MovementError

            logger.error("Axis '%s': referencing run failed, axis has no valid reference", self.name)
            raise MovementError(f"Axis '{self.name}': referencing run failed")
        logger.info("Axis '%s': homing complete", self.name)
        return res

    def is_homed(self) -> bool:
        """Checks whether drive has been homed and has a valid frame of reference.

        Thin wrapper for interface consistency around `MotionHandler.referenced()`.

        """
        return self.referenced()

    def current_position(self):
        """Return raw position using this axis backend's position source.

        # TODO: is this necessary?

        Returns the raw position value in the drive's **internal unit system**
        (drive units, whose scale depends on the axis coordinate type and drive
        configuration). Use
        [`get_current_axis_position`][applied_motion.backends.edcon_axis.EdconAxis.get_current_axis_position] when you need the position in a
        consistent, human-readable axis unit.
        """
        logger.warning(
            "Axis '%s': current_position() returns a raw drive-unit value — "
            "unit depends on drive configuration (PNU 11724). "
            "Call get_current_axis_position() for a consistent %s value.",
            self.name,
            self._position_unit_label,
        )
        return self._read_current_position_drive_units()

    @property
    def max_speed(self) -> float:
        """Return largest allowed speed magnitude for this axis in native units/s.

        This derives from configured signed velocity bounds and returns
        absolute maximum magnitude, independent of direction.

        Returns:
            Maximum absolute velocity limit in the axis's native velocity unit.
        """
        return max(abs(self.min_velocity), abs(self.max_velocity))

    def get_current_axis_position(self) -> float:
        """Return the current axis position in the axis's native output unit.

        Reads the raw position using the backend-specific position source, then
        converts it to the axis's public unit via
        ``_valid_position(..., invert=True)``.
        The axis-specific drive-position scale is used for the conversion, so
        the result is consistent with the public unit regardless of drive
        configuration.

        Movement and clamping paths use the same backend-specific raw-position
        accessor so current and target values remain in one coordinate frame.
        """
        input_unit = getattr(self, "input_pos_unit", self._default_input_pos_unit)
        return self._valid_position(self._read_current_position_drive_units(), input_unit, invert=True)

    def read_torque(self) -> float | None:
        """Read the drive's actual torque through the parameter mailbox.

        One mailbox transaction (a few Modbus round trips). Safe to call from a monitoring thread while the axis
        moves: mailbox transactions on this connection are serialised.

        Returns:
            Actual torque in N m, or ``None`` when the read failed.
        """
        value = self.com.read_pnu(TORQUE_ACT_PNU)
        return None if value is None else float(value)

    def add_io_listener(self, listener: Callable[[bytes, bytes], None]) -> None:
        """Call ``listener(in_data, out_data)`` after every cyclic I/O exchange with the drive (about every 10 ms).

        ``in_data`` / ``out_data`` are the raw 56-byte process data blocks of that cycle (telegram 111 in bytes
        0-23, extended process data after). Listeners run on the I/O thread, so they must return quickly. An
        exception in a listener is logged and the listener is removed: edcon stops the I/O thread on any exception
        from a cycle, which would leave the axis without process data.

        Args:
            listener: Callable taking the cycle's input and output bytes.
        """
        listeners: list[Callable[[bytes, bytes], None]] | None = getattr(self, "_io_listeners", None)
        if listeners is None:
            listeners = self._io_listeners = []
            com = self.com
            perform_io = com.perform_io

            def perform_io_with_listeners() -> None:
                perform_io()
                for fn in tuple(listeners):
                    try:
                        fn(com.in_data, com.out_data)
                    except Exception:
                        logger.exception("Axis '%s': I/O listener %r failed and was removed", self.name, fn)
                        listeners.remove(fn)

            # The running IOThread holds the bound method it was started with; future start_io() calls use the
            # instance attribute.
            setattr(com, "perform_io", perform_io_with_listeners)  # noqa: B010
            io_thread = getattr(com, "io_thread", None)
            if io_thread is not None:
                io_thread.perform_io = perform_io_with_listeners
        listeners.append(listener)

    def remove_io_listener(self, listener: Callable[[bytes, bytes], None]) -> None:
        """Stop calling an I/O listener (no-op if it is not registered).

        Counterpart of [`add_io_listener`][applied_motion.backends.edcon_axis.EdconAxis.add_io_listener].

        Args:
            listener: The callable that was passed to `add_io_listener`.
        """
        listeners = getattr(self, "_io_listeners", None)
        if listeners is not None and listener in listeners:
            listeners.remove(listener)

    def _clamped_target(self, position, positioning_type):
        current = self.get_current_axis_position()

        if positioning_type:
            target = position
        else:
            target = current + position

        # Target and configured limits are in this axis's public unit.
        # if self.min_position <= target <= self.max_position:
        #     return target  # already in range, no change needed
        clamped_target = max(self.min_position, min(self.max_position, target))

        if positioning_type:
            return clamped_target
        else:
            # Convert clamped absolute target back to a relative delta
            return clamped_target - current

    def move(self, position: int | float, velocity: int | float, timeout: int | None = None, **kwargs) -> bool:
        """Move the axis to a specified position with a given velocity.

        Args:
            position: Target position in the axis's native unit. Converted
                internally to drive units before the motion command is issued.
            velocity: Move velocity in the axis's native unit per second.
                Converted internally to drive units.
            timeout: Optional time limit in seconds for the move.  When provided,
                the motion is launched in a background thread and a stop command
                is issued if the thread has not finished by the deadline.  When
                ``None`` (default), the call blocks until motion completes.
            **kwargs: Optional keyword overrides.  Recognised keys:

                - ``position_type`` (``str``): ``"absolute"`` for an absolute
                  target position or ``"relative"`` for a relative displacement.
                  When omitted the move is treated as **absolute**.
                - ``profile`` (``Mapping``): optional ``acc_pct`` / ``dec_pct``
                  acceleration and deceleration overrides in percent of the
                  drive's configured maximum, applied for this move only.

        Returns:
            ``True`` if the motion task succeeded, ``False`` otherwise.

        Raises:
            ValueError: If ``profile`` is malformed (checked before any motion).
        """
        profile = kwargs.pop("profile", None)
        if profile is not None:
            return self._move_with_profile(_validated_profile(profile), position, velocity, timeout, **kwargs)
        # TODO: check valid move parameters against internal set values
        # e.g. Position limit, velocity limit, acceleration limit, etc.
        # if not valid, raise exception
        pos_type = kwargs.get("position_type", "absolute")
        logger.debug(
            "Axis '%s': entering move — raw position=%s  raw velocity=%s raw timeout=%s raw position_type=%s",
            self.name,
            position,
            velocity,
            timeout,
            pos_type,
        )
        positioning_type = pos_type == "absolute"

        if self.min_position == self.max_position:
            current_position = self.get_current_axis_position()
            target_position = position if positioning_type else current_position + position
            # TODO: WARN, THIS IS A WEIRD STATE
            return target_position == current_position == self.min_position

        clamped_position = self._clamped_target(position, positioning_type)
        logger.debug("Axis '%s': processing move — clamped_position=%s", self.name, clamped_position)
        validated_position, validated_velocity = self._to_drive_units(clamped_position, position, velocity)
        logger.debug(
            "Axis '%s': processing move — validated_position=%s  validated_velocity=%s",
            self.name,
            validated_position,
            validated_velocity,
        )
        # self.configure_continuous_update(True) # continous update so that new position tasks can be started while still in motion
        #
        # TODO: Check faults and abort if critical fault encountered

        # self.acknowledge_faults()

        # fault_string() waits for a non-zero fault code (edcon await_fault_code, 0.5 s timeout), so calling it here
        # added 0.5 s to every move when no fault was present. Look up the reason only when there is a fault.
        fault_code = self.current_fault_code()
        if fault_code:
            logger.debug("Axis '%s': fault_string=%s  fault_code=%s", self.name, self.fault_string(), fault_code)
        else:
            logger.debug("Axis '%s': fault_code=%s", self.name, fault_code)
        validated_position = self._check_overshoot(validated_position, absolute=positioning_type)
        logger.debug(
            "Axis '%s': clamped_position=%s  validated_velocity=%s", self.name, validated_position, validated_velocity
        )
        # Skip if already at target (absolute) or zero delta (relative).
        at_target = (
            abs(validated_position - self._read_current_position_drive_units()) == 0
            if positioning_type
            else abs(validated_position) == 0
        )
        if at_target:
            logger.info("Axis '%s': already at target drive position %s, skipping move", self.name, validated_position)
            return True
        result: bool = False
        # TODO: Check for CRITICAL error stages,
        # TODO: Incorporate jog mode into this function?
        # Acknowledge and enable only when needed: both edcon calls pulse a control bit with 0.1 s pauses, and
        # enable_powerstage() drops ON (power stage off) for 0.1 s even when the axis is already enabled.
        if self.fault_present():
            self.acknowledge_faults()
        self._power_stage_enable_attempted = True
        if not self.ready_for_motion() and not self.enable_powerstage():
            # e.g. STO active or the drive refuses to switch on: do not start a task that cannot run
            logger.error("Axis '%s': power stage could not be enabled, move not started", self.name)
            return False
        if timeout is None:
            result = self.position_task(
                validated_position,
                validated_velocity,
                absolute=positioning_type,
                nonblocking=False,
            )
        else:
            _result_box: list[bool] = []
            move_thread = Thread(
                target=lambda: _result_box.append(
                    self.position_task(
                        validated_position,
                        validated_velocity,
                        absolute=positioning_type,
                        nonblocking=False,
                    )
                ),
                # A thread that never returns (e.g. an unresponsive drive) must not keep the process alive.
                daemon=True,
            )
            move_thread.start()
            move_thread.join(timeout=timeout)
            if move_thread.is_alive():
                logger.warning("Axis '%s': move timed out after %ss — sending stop motion task", self.name, timeout)
                self.stop_motion_task()
                # Wait for the thread to actually exit before returning; 50 ms is not enough.
                move_thread.join(timeout=_STOP_JOIN_TIMEOUT_S)
                if move_thread.is_alive():
                    logger.error(
                        "Axis '%s': position_task thread still alive %ss after stop command",
                        self.name,
                        _STOP_JOIN_TIMEOUT_S,
                    )
            else:
                result = _result_box[0] if _result_box else False  # TODO: AllTrue?

        logger.info("Axis '%s': motion task complete, result=%s", self.name, result)
        return result

    def _move_with_profile(
        self,
        overrides: Mapping[str, float],
        position: int | float,
        velocity: int | float,
        timeout: int | None,
        **kwargs,
    ) -> bool:
        """Run [`move`][applied_motion.backends.edcon_axis.EdconAxis.move] with acceleration / deceleration overrides.

        The overrides are written into the telegram before the move and go to
        the drive with the position task; the previous values are restored
        afterwards, also when the move fails or raises.

        Args:
            overrides: Validated ``acc_pct`` / ``dec_pct`` percentages.
            position: Target position in mm.
            velocity: Move velocity in mm/s.
            timeout: Optional move time limit in seconds.
            **kwargs: Remaining ``move`` keyword arguments.

        Returns:
            The result of the move.
        """
        saved_acc, saved_dec = self.over_acc, self.over_dec
        try:
            if "acc_pct" in overrides:
                self.over_acc = overrides["acc_pct"]
            if "dec_pct" in overrides:
                self.over_dec = overrides["dec_pct"]
            logger.debug("Axis '%s': move profile acc=%s%% dec=%s%%", self.name, self.over_acc, self.over_dec)
            return self.move(position, velocity, timeout, **kwargs)
        finally:
            self.over_acc, self.over_dec = saved_acc, saved_dec

    def _to_drive_units(
        self, clamped_position: int | float, position: int | float, velocity: int | float
    ) -> tuple[int, int]:
        """Convert a clamped target (mm) and a velocity (mm/s) to drive units.

        Args:
            clamped_position: Target in mm after clamping to the axis limits.
            position: The caller's position, for error messages.
            velocity: The caller's velocity in mm/s.

        Returns:
            ``(position, velocity)`` in drive units.

        Raises:
            ValueError: If a value cannot be converted, or the velocity is below
                one drive velocity unit.
        """
        # A value that cannot be converted to drive units fails the move; there is no safe substitute target.
        try:
            # Round to the nearest drive unit: int() truncation sent e.g. 12.3459 mm as 12345 um instead of 12346.
            validated_position = round(self._valid_position(clamped_position, self.input_pos_unit))
        except Exception as exc:
            logger.exception("Axis '%s': failed to validate position", self.name)
            raise ValueError(f"Axis '{self.name}': invalid position {position!r}: {exc}") from exc

        try:
            validated_velocity = int(self._valid_velocity(velocity, self.input_vel_unit))
        except Exception as exc:
            logger.exception("Axis '%s': failed to validate velocity", self.name)
            raise ValueError(f"Axis '{self.name}': invalid velocity {velocity!r}: {exc}") from exc
        if validated_velocity < 1:
            # e.g. 0.5 mm/s at 1 mm/s per drive unit was truncated to a velocity setpoint of 0
            raise ValueError(f"Axis '{self.name}': velocity {velocity!r} is below 1 drive velocity unit")
        return validated_position, validated_velocity

    def _check_overshoot(self, validated_position: int, absolute: bool) -> int:
        """Clamp *validated_position* to the axis's effective drive limits.

        The public effective limits already combine configured, software, and
        (for modulo-enabled rotary axes) modulo clipping bounds. For relative
        moves, resolve the target against the current position first, then
        clamp the *delta* so the resulting absolute target stays in range.

        Args:
            validated_position: Drive-unit position that has already passed
                through `_valid_position`.  May be absolute or relative
                depending on *absolute*.
            absolute: ``True`` if *validated_position* is an absolute target;
                ``False`` if it is a relative displacement from the current
                position.

        Returns:
            Clamped drive-unit position (absolute) or clamped displacement
            (relative) that is guaranteed to keep the axis within the stored
            software limits.
        """
        configured_neg_limit = int(self._valid_position(self.min_position, self.input_pos_unit))
        configured_pos_limit = int(self._valid_position(self.max_position, self.input_pos_unit))

        current_pos = 0
        if absolute:
            target = validated_position
        else:
            current_pos = self._read_current_position_drive_units()  # Snapshot once during motion.
            target = current_pos + validated_position

        if configured_neg_limit <= target <= configured_pos_limit:
            logger.debug(
                "Axis '%s': clamp diagnostics — configured(%s)=[%s, %s], drive_raw=[%s, %s], target_raw=%s, no clamp applied",
                self.name,
                self._position_unit_label,
                self.min_position,
                self.max_position,
                self._neg_sw_limit,
                self._pos_sw_limit,
                target,
            )
            return validated_position  # return original delta (relative) or target (absolute — same value)

        clamped_target = int(max(configured_neg_limit, min(configured_pos_limit, target)))
        scaled_target = self._valid_position(target, self.input_pos_unit, invert=True)
        scaled_clamped_target = self._valid_position(clamped_target, self.input_pos_unit, invert=True)
        logger.warning(
            "Axis '%s': requested target %s %s is outside configured limits [%s %s, %s %s] — clamping to %s %s",
            self.name,
            scaled_target,
            self._position_unit_label,
            self.min_position,
            self._position_unit_label,
            self.max_position,
            self._position_unit_label,
            scaled_clamped_target,
            self._position_unit_label,
        )
        logger.debug(
            "Axis '%s': clamp diagnostics — configured(%s)=[%s, %s], drive_raw=[%s, %s], target_raw=%s, clamped_raw=%s",
            self.name,
            self._position_unit_label,
            self.min_position,
            self.max_position,
            self._neg_sw_limit,
            self._pos_sw_limit,
            target,
            clamped_target,
        )

        if absolute:
            return clamped_target
        else:
            return clamped_target - current_pos

    def _valid_position(self, position: int | float, input_unit: dict, invert: bool = False) -> float:
        """Convert *position* between the caller's unit system and the drive's unit system.

        Reads PNU 11724 to determine the drive's current position scale factor
        (power-of-ten exponent for metres) and applies the resulting scaling
        factor to *position*.

        Args:
            position: Numeric position value expressed in *input_unit*.
            input_unit: Unit descriptor dict with a ``"distance"`` key whose
                value contains ``"unit"``, ``"power"``, and ``"power_of_ten"``
                entries (e.g. ``{"distance": {"unit": "m", "power": 1,
                "power_of_ten": -3}}`` for millimetres).
            invert: When ``False`` (default), convert from *input_unit* to drive
                units.  When ``True``, convert from drive units to *input_unit*.

        Returns:
            Converted numeric value in the target unit system.
        """
        # TODO: Investigate misura, QuantiPhy, pint packages for units? Need **lightweight** package option

        system_unit = {
            "distance": {
                "unit": "m",
                "power": 1,
                "power_of_ten": self._pos_scale_exp,
            }
        }

        if system_unit == input_unit:
            return position

        scale = 10 ** (input_unit["distance"]["power_of_ten"] - system_unit["distance"]["power_of_ten"])
        return position * (scale ** (2 * int((not (invert))) - 1))

    def _valid_velocity(self, velocity: int | float, input_unit: dict, invert: bool = False) -> float:
        """Convert *velocity* between the caller's unit system and the drive's unit system.

        Reads PNU 11725 to determine the drive's current velocity scale factor
        and applies the resulting scaling factor to *velocity*.

        Args:
            velocity: Numeric velocity value expressed in *input_unit*.
            input_unit: Unit descriptor dict with ``"distance"`` and ``"time"``
                keys, each containing ``"unit"``, ``"power"``, and
                ``"power_of_ten"`` entries.
            invert: When ``False`` (default), convert from *input_unit* to drive
                units.  When ``True``, convert from drive units to *input_unit*.

        Returns:
            Converted numeric value in the target unit system.
        """
        system_unit = {
            "distance": {
                "unit": "m",
                "power": 1,
                "power_of_ten": self._vel_scale_exp,
            }
        }

        if system_unit == input_unit:
            return velocity

        scale = 10 ** (input_unit["distance"]["power_of_ten"] - system_unit["distance"]["power_of_ten"])
        return velocity * (scale ** (2 * int((not (invert))) - 1))
