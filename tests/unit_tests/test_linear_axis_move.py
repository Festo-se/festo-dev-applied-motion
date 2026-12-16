"""Unit tests for LinearAxis.move(), LinearAxis.home(), and internal
unit-conversion helpers.

These tests are for linear axes: positions in mm, velocities in mm/s, and a
drive working in 1 um position and 1 mm/s velocity units. Rotary unit handling
(degrees, revolutions, modulo) is tested in ``test_rotary_axis.py``.

``move()`` and ``home()`` are defined on ``EdconAxis`` and RotaryAxis currently
inherits them unchanged, so the tests here that don't depend on units (timeout
path, power stage, fault lookup, profile, homing) also cover the code
RotaryAxis runs.

No hardware or network connection required.  ``LinearAxis`` instances are
constructed via ``object.__new__`` to bypass the hardware-dependent
``__init__``, and only the attributes actually read by each method under
test are populated.

Coverage areas
--------------
* ``LinearAxis.move()``

  - Normal path: position and velocity are validated, overshoot is
    clamped, and the result of ``position_task`` is returned.
  - ``ValueError`` (no motion) when ``_valid_position`` or ``_valid_velocity`` raise.
  - Absolute vs relative positioning controlled by the
    ``position_type`` kwarg.
  - Timeout path: a worker thread is launched, joined with the supplied
    timeout, and ``stop_motion_task`` is called only if the thread is still
    alive after the join.  The thread's return value is captured via a
    result box and returned correctly.

* ``LinearAxis.home()``

  - ``acknowledge_faults``, ``enable_powerstage``, and
    ``referencing_task`` are all called in the correct order.
"""

from threading import Event, current_thread
from time import monotonic
from unittest.mock import MagicMock, call, patch

import pytest
from edcon.profidrive.telegram111 import Telegram111

from applied_motion.applied_motion import MovementError
from applied_motion.backends.linear_axis import LinearAxis


# ---------------------------------------------------------------------------
# Helper — bare LinearAxis configured for move() tests
# ---------------------------------------------------------------------------


def _make_move_axis(
    neg_limit: int = -300_000,
    pos_limit: int = 300_000,
    current_pos: int = 0,
    system_pos_power: int = -6,
    system_vel_power: int = -3,
) -> LinearAxis:
    """Return a bare LinearAxis pre-loaded with only the state that
    ``move()`` and ``home()`` need.

    Defaults mirror the conftest fixture:
    - position scale -6 (1 µm/unit): ±300 mm stroke = ±300,000 drive units
    - velocity scale -3 (1 mm/s per drive unit): the drive moves in mm/s

    ``position_task``, ``stop_motion_task``, ``fault_string``, and
    ``current_fault_code`` are all ``MagicMock`` objects.
    ``current_position`` is a ``MagicMock`` that returns ``current_pos``.
    ``com.read_pnu`` returns the scale exponents used by the unit
    converters.
    """
    axis = object.__new__(LinearAxis)
    axis.name = "TEST"
    axis._neg_sw_limit = neg_limit
    axis._pos_sw_limit = pos_limit
    axis._pos_scale_exp = -6
    axis._vel_scale_exp = -3
    axis.input_pos_unit = {"distance": {"unit": "m", "power": 1, "power_of_ten": -3}}
    axis.input_vel_unit = {
        "distance": {"unit": "m", "power": 1, "power_of_ten": -3},
        "time": {"unit": "s", "power": -1, "power_of_ten": 1},
    }
    # Convert raw drive limits to mm using the same scale relation as _valid_position(..., invert=True).
    _scale = 10 ** (axis.input_pos_unit["distance"]["power_of_ten"] - system_pos_power)
    axis.min_position = neg_limit / _scale
    axis.max_position = pos_limit / _scale
    axis.current_position = MagicMock(return_value=current_pos)
    axis.update_inputs = MagicMock()
    axis.telegram = MagicMock()
    axis.telegram.xist_a.value = current_pos
    axis.com = MagicMock()
    axis.com.read_pnu.side_effect = lambda pnu: {
        11724: system_pos_power,
        11725: system_vel_power,
    }.get(pnu, 0)
    axis.position_task = MagicMock(return_value=True)
    axis.stop_motion_task = MagicMock()
    axis.fault_string = MagicMock(return_value="OK")
    axis.current_fault_code = MagicMock(return_value=0)
    axis.acknowledge_faults = MagicMock(return_value=True)
    axis.enable_powerstage = MagicMock(return_value=True)
    axis.fault_present = MagicMock(return_value=False)
    axis.ready_for_motion = MagicMock(return_value=True)
    return axis


# ---------------------------------------------------------------------------
# LinearAxis.move() — normal (no-timeout) path
# ---------------------------------------------------------------------------


class TestLinearAxisMoveNoTimeout:
    """Tests for the non-timeout code path in ``LinearAxis.move()``."""

    def test_returns_position_task_result(self):
        axis = _make_move_axis()
        axis.position_task.return_value = True
        result = axis.move(position=50, velocity=100)
        assert result is True

    def test_delegates_to_position_task(self):
        """position_task must be called exactly once per move() call on the
        no-timeout path so the drive actually executes the motion."""
        axis = _make_move_axis()
        axis.move(position=50, velocity=100)
        axis.position_task.assert_called_once()

    def test_relative_position_is_default_when_position_type_omitted(self):
        """When position_type is not supplied the expression
        ``kwargs.get('position_type', 'absolute') == 'absolute'`` evaluates to
        ``True``, so the default positioning mode is **absolute** (absolute=True)."""
        axis = _make_move_axis()
        axis.move(position=50, velocity=100)  # 50 mm → 50,000 µm, within ±300,000
        _, kwargs = axis.position_task.call_args
        assert kwargs.get("absolute") is True

    def test_relative_positioning_set_by_kwarg(self):
        """Passing ``position_type='relative'`` must result in
        ``position_task`` being called with ``absolute=False``."""
        axis = _make_move_axis()
        axis.move(position=50, velocity=100, position_type="relative")  # 50 mm within stroke
        _, kwargs = axis.position_task.call_args
        assert kwargs.get("absolute") is False

    def test_non_blocking_always_false_on_no_timeout_path(self):
        """``nonblocking`` must be ``False`` on the no-timeout path so the
        caller blocks until the motion command completes before returning."""
        axis = _make_move_axis()
        axis.move(position=50, velocity=100)  # 50 mm within stroke
        _, kwargs = axis.position_task.call_args
        assert kwargs.get("nonblocking") is False

    def test_position_is_passed_through_unit_converter(self):
        """Input position (mm, power_of_ten=-3) must be scaled to the drive's
        internal unit (µm, power_of_ten=-6) before reaching position_task.

        scale = 10 ** (input_power - system_power)
              = 10 ** (-3 - -6) = 10 ** 3 = 1000

        So 50 mm × 1000 = 50,000 drive units (µm).
        """
        axis = _make_move_axis()  # default system_pos_power=-6
        axis.move(position=50, velocity=100)
        pos_arg = axis.position_task.call_args[0][0]
        assert pos_arg == 50_000

    def test_overshoot_is_clamped_before_position_task(self):
        """A position beyond the positive SW limit must be clamped by
        ``_check_overshoot`` before reaching ``position_task`` so the
        drive never receives an out-of-range target.

        Axis stroke: 0 to 10,000 µm (0 to 10 mm).  Target: 20 mm
        → 20,000 µm drive units > 10,000 µm limit → clamped to 10,000.
        """
        axis = _make_move_axis(neg_limit=0, pos_limit=10_000)  # 10 mm stroke in µm
        axis.move(position=20, velocity=100)  # 20 mm → 20,000 µm > 10,000 µm limit
        pos_arg = axis.position_task.call_args[0][0]
        assert pos_arg == 10_000

    def test_overshoot_below_neg_limit_clamped(self):
        """A position below the negative SW limit must be clamped to that limit.

        Axis stroke: 0 to 10,000 µm.  Target: -5 mm → -5,000 µm < 0 → clamped to 0.
        Axis starts at 5,000 µm (5 mm) so the clamped target != current position.
        """
        axis = _make_move_axis(neg_limit=0, pos_limit=10_000, current_pos=5_000)
        axis.move(position=-5, velocity=100)  # -5 mm → -5,000 µm < 0
        pos_arg = axis.position_task.call_args[0][0]
        assert pos_arg == 0


    def test_stop_motion_task_not_called_on_no_timeout_path(self):
        """stop_motion_task must NOT be called when no timeout is specified
        so the drive is not halted prematurely."""
        axis = _make_move_axis()
        axis.move(position=5_000, velocity=100)
        axis.stop_motion_task.assert_not_called()


class TestLinearAxisMoveConversionError:
    """A position or velocity that cannot be converted to drive units must fail the move before any motion. The
    old fallback moved the axis to -5 drive units (-5 um, i.e. next to zero) at 5 drive units (5 mm/s) instead."""

    @pytest.mark.parametrize("velocity", ["abc", None, float("nan")])
    def test_bad_velocity_raises_without_motion(self, velocity):
        axis = _make_move_axis()
        with pytest.raises(ValueError, match="velocity"):
            axis.move(position=50, velocity=velocity)
        axis.position_task.assert_not_called()

    def test_position_conversion_error_raises_without_motion(self):
        axis = _make_move_axis()
        to_mm = axis._valid_position

        def _failing_to_drive_units(value, unit, invert=False):
            if not invert:
                raise OverflowError("cannot convert")
            return to_mm(value, unit, invert=invert)

        axis._valid_position = _failing_to_drive_units
        with pytest.raises(ValueError, match="position"):
            axis.move(position=50, velocity=100)
        axis.position_task.assert_not_called()


class TestLinearAxisMoveDriveUnits:
    """Positions are rounded to the nearest drive unit (1 um here) instead of truncated, and a velocity below one
    drive unit (1 mm/s here), which truncation turned into a setpoint of 0, is rejected before any motion."""

    def test_position_rounded_to_nearest_drive_unit(self):
        axis = _make_move_axis()
        axis.move(position=12.3459, velocity=5)  # 12345.9 um
        assert axis.position_task.call_args.args[0] == 12346

    def test_exact_position_not_lost_to_float_error(self):
        axis = _make_move_axis()
        axis.move(position=1.001, velocity=5)  # 1.001 * 1000 == 1000.9999999999999
        assert axis.position_task.call_args.args[0] == 1001

    def test_negative_position_rounded_to_nearest_drive_unit(self):
        axis = _make_move_axis()
        axis.move(position=-12.3459, velocity=5)
        assert axis.position_task.call_args.args[0] == -12346

    @pytest.mark.parametrize("velocity", [0.5, 0, -10])
    def test_velocity_below_one_drive_unit_rejected(self, velocity):
        axis = _make_move_axis()
        with pytest.raises(ValueError, match="velocity"):
            axis.move(position=10, velocity=velocity)
        axis.position_task.assert_not_called()

    def test_velocity_of_one_drive_unit_accepted(self):
        axis = _make_move_axis()
        axis.move(position=10, velocity=1)
        assert axis.position_task.call_args.args[1] == 1

    def test_position_conversion_failure_aborts_without_sentinel_command(self):
        axis = _make_move_axis()
        axis._valid_position = MagicMock(side_effect=ValueError("bad position scale"))

        with pytest.raises(ValueError, match="bad position scale"):
            axis.move(position=50, velocity=100)

        axis.position_task.assert_not_called()

    def test_velocity_conversion_failure_aborts_without_sentinel_command(self):
        axis = _make_move_axis()
        axis._valid_velocity = MagicMock(side_effect=ValueError("bad velocity scale"))

        with pytest.raises(ValueError, match="bad velocity scale"):
            axis.move(position=50, velocity=100)

        axis.position_task.assert_not_called()

# ---------------------------------------------------------------------------
# LinearAxis.move() — timeout path
# ---------------------------------------------------------------------------


class TestLinearAxisMoveWithTimeout:
    """Tests for the timeout code path in ``LinearAxis.move()``."""

    def test_stop_motion_task_called_after_timeout(self):
        """When a timeout is provided and the move thread does not finish
        in time, ``stop_motion_task`` must be called to halt the drive and
        prevent an axis runaway.
        """
        axis = _make_move_axis()

        # Make position_task block long enough for the join timeout to expire
        started = Event()
        blocked = Event()

        def _blocking_position_task(*args, **kwargs):
            started.set()
            blocked.wait(timeout=5)

        axis.position_task.side_effect = _blocking_position_task

        axis.move(position=5_000, velocity=100, timeout=0.01)

        blocked.set()  # unblock the background thread
        axis.stop_motion_task.assert_called_once()

    def test_stop_motion_task_not_called_when_move_completes_in_time(self):
        """When the move finishes before the timeout, ``stop_motion_task``
        must NOT be called — the axis completed normally.
        """
        axis = _make_move_axis()
        axis.position_task.return_value = True
        axis.move(position=5_000, velocity=100, timeout=5)
        axis.stop_motion_task.assert_not_called()

    def test_timeout_path_returns_result_from_thread(self):
        """When the thread finishes before the timeout, ``move()`` must
        return the boolean result from ``position_task``.
        """
        axis = _make_move_axis()
        axis.position_task.return_value = True
        result = axis.move(position=5_000, velocity=100, timeout=5)
        assert result is True

    def test_timeout_path_returns_false_when_timed_out(self):
        """When the move thread is still alive after the timeout, ``move()``
        stops the axis and returns ``False``.
        """
        axis = _make_move_axis()
        started = Event()
        blocked = Event()

        def _blocking_position_task(*args, **kwargs):
            started.set()
            blocked.wait(timeout=5)

        axis.position_task.side_effect = _blocking_position_task

        result = axis.move(position=5_000, velocity=100, timeout=0.01)
        blocked.set()
        assert result is False


class TestLinearAxisMoveTimeoutThread:
    """After a timed-out move is stopped, ``move()`` waits a bounded time (1 s) for the ``position_task`` thread,
    not a second full ``timeout``: a stuck drive otherwise makes every timed move take twice its timeout. The thread
    is a daemon so a ``position_task`` that never returns cannot keep the process from exiting."""

    def test_move_thread_is_daemon(self):
        axis = _make_move_axis()
        daemon_flags = []
        axis.position_task.side_effect = lambda *a, **kw: daemon_flags.append(current_thread().daemon) or True
        axis.move(position=5_000, velocity=100, timeout=5)
        assert daemon_flags == [True]

    def test_join_after_stop_is_bounded(self):
        axis = _make_move_axis()
        released = Event()
        axis.position_task.side_effect = lambda *a, **kw: released.wait(timeout=10)  # never ends on its own
        timeout = 2.0

        start = monotonic()
        result = axis.move(position=5_000, velocity=100, timeout=timeout)
        elapsed = monotonic() - start
        released.set()

        assert result is False
        axis.stop_motion_task.assert_called_once()
        # timeout + 1 s bounded join; the unbounded version waits timeout + timeout = 4 s
        assert elapsed < timeout + 1.5


# ---------------------------------------------------------------------------
# LinearAxis.home()
# ---------------------------------------------------------------------------


class TestLinearAxisHome:
    """Verify the homing sequence calls the correct MotionHandler methods
    in the required order."""

    def _make_home_axis(self) -> LinearAxis:
        axis = object.__new__(LinearAxis)
        axis.name = "TEST"
        axis.acknowledge_faults = MagicMock()
        axis.enable_powerstage = MagicMock()
        axis.referencing_task = MagicMock()
        return axis

    def test_acknowledge_faults_called(self):
        axis = self._make_home_axis()
        axis.home()
        axis.acknowledge_faults.assert_called_once()

    def test_enable_powerstage_called(self):
        axis = self._make_home_axis()
        axis.home()
        axis.enable_powerstage.assert_called_once()

    def test_referencing_task_called_blocking(self):
        """referencing_task must be called with ``nonblocking=False`` so
        the homing sequence completes before the caller continues."""
        axis = self._make_home_axis()
        axis.home()
        axis.referencing_task.assert_called_once_with(nonblocking=False)

    def test_home_call_order_is_faults_then_power_then_reference(self):
        """The homing sequence must follow the order:
        1. acknowledge_faults — clear any latched errors
        2. enable_powerstage — energise the motor
        3. referencing_task — execute the reference run

        Deviating from this order risks energising a drive that still has
        active faults, or starting a reference run on a de-energised motor.
        """
        axis = self._make_home_axis()
        call_log: list[str] = []
        axis.acknowledge_faults.side_effect = lambda: call_log.append("acknowledge_faults")
        axis.enable_powerstage.side_effect = lambda: call_log.append("enable_powerstage")
        axis.referencing_task.side_effect = lambda **kw: call_log.append("referencing_task") or True
        axis.home()
        assert call_log == ["acknowledge_faults", "enable_powerstage", "referencing_task"]

    def test_failed_referencing_raises(self):
        """``referencing_task`` returns False when the drive faults during the reference run or is not ready for
        motion. The axis then has no valid zero point, so ``home()`` must raise instead of returning normally."""
        axis = self._make_home_axis()
        axis.referencing_task.return_value = False
        with pytest.raises(MovementError, match="TEST"):
            axis.home()

    def test_successful_referencing_returns_true(self):
        axis = self._make_home_axis()
        axis.referencing_task.return_value = True
        assert axis.home() is True


# ---------------------------------------------------------------------------
# LinearAxis.move() — fault reason lookup
# ---------------------------------------------------------------------------


class TestLinearAxisMoveFaultLookup:
    """``fault_string()`` is edcon's ``await_fault_code()``, which polls until a non-zero fault code appears and
    gives up after 0.5 s. ``move()`` must only call it when a fault code is present, or every fault-free move
    waits the full 0.5 s before the drive is commanded."""

    def test_fault_string_not_called_without_fault(self):
        axis = _make_move_axis()
        axis.current_fault_code.return_value = 0
        axis.move(position=50, velocity=100)
        axis.fault_string.assert_not_called()
        axis.position_task.assert_called_once()

    def test_fault_string_called_when_fault_present(self):
        axis = _make_move_axis()
        axis.current_fault_code.return_value = 126
        axis.move(position=50, velocity=100)
        axis.fault_string.assert_called_once()


# ---------------------------------------------------------------------------
# LinearAxis.move() — fault acknowledge and power-stage enable
# ---------------------------------------------------------------------------


class TestLinearAxisMovePowerStage:
    """``acknowledge_faults()`` and ``enable_powerstage()`` each pulse a control bit with 0.1 s pauses, and
    ``enable_powerstage()`` switches the power stage off for 0.1 s even when it is already on. ``move()`` must
    call them only when the drive needs it: a fault is present, or the drive is not ready for motion."""

    def test_enabled_axis_without_fault_is_not_toggled(self):
        axis = _make_move_axis()
        axis.move(position=50, velocity=100)
        axis.acknowledge_faults.assert_not_called()
        axis.enable_powerstage.assert_not_called()
        axis.position_task.assert_called_once()

    def test_fault_is_acknowledged_before_the_move(self):
        axis = _make_move_axis()
        call_log = []
        axis.fault_present.return_value = True
        axis.acknowledge_faults.side_effect = lambda: call_log.append("acknowledge_faults")
        axis.position_task.side_effect = lambda *a, **kw: call_log.append("position_task") or True
        axis.move(position=50, velocity=100)
        assert call_log == ["acknowledge_faults", "position_task"]

    def test_disabled_axis_is_enabled_before_the_move(self):
        axis = _make_move_axis()
        call_log = []
        axis.ready_for_motion.return_value = False
        axis.enable_powerstage.side_effect = lambda: call_log.append("enable_powerstage") or True
        axis.position_task.side_effect = lambda *a, **kw: call_log.append("position_task") or True
        axis.move(position=50, velocity=100)
        assert call_log == ["enable_powerstage", "position_task"]

    def test_move_fails_without_task_when_power_stage_cannot_be_enabled(self):
        axis = _make_move_axis()
        axis.ready_for_motion.return_value = False
        axis.enable_powerstage.return_value = False
        assert axis.move(position=50, velocity=100) is False
        axis.position_task.assert_not_called()


# ---------------------------------------------------------------------------
# LinearAxis.move(profile=...) — per-move acceleration / deceleration overrides
# ---------------------------------------------------------------------------


class TestLinearAxisMoveProfile:
    """``profile={"acc_pct": ..., "dec_pct": ...}`` lowers the drive's acceleration / deceleration for one move
    (gentler start and landing, less overshoot and ringing). The overrides go to the drive with the position task
    and are restored afterwards, so the next move without a profile runs at the previous values."""

    def _make_profile_axis(self) -> LinearAxis:
        axis = _make_move_axis()
        axis.telegram = Telegram111()
        axis.over_acc = 100.0
        axis.over_dec = 100.0
        return axis

    def test_overrides_active_during_task_and_restored_after(self):
        axis = self._make_profile_axis()
        seen = []
        axis.position_task.side_effect = lambda *a, **kw: seen.append((axis.over_acc, axis.over_dec)) or True

        assert axis.move(position=50, velocity=100, profile={"acc_pct": 25, "dec_pct": 50}) is True

        assert seen == [(25.0, 50.0)]
        assert (axis.over_acc, axis.over_dec) == (100.0, 100.0)

    def test_overrides_restored_when_task_raises(self):
        axis = self._make_profile_axis()
        axis.position_task.side_effect = RuntimeError("drive fault")

        with pytest.raises(RuntimeError):
            axis.move(position=50, velocity=100, profile={"acc_pct": 25})

        assert (axis.over_acc, axis.over_dec) == (100.0, 100.0)

    def test_overrides_apply_on_timeout_path(self):
        axis = self._make_profile_axis()
        seen = []
        axis.position_task.side_effect = lambda *a, **kw: seen.append(axis.over_dec) or True

        axis.move(position=50, velocity=100, timeout=5, profile={"dec_pct": 25})

        assert seen == [25.0]
        assert axis.over_dec == 100.0

    @pytest.mark.parametrize(
        "profile", [{"acc_pct": 0}, {"dec_pct": 150}, {"acc_pct": "25"}, {"jerk_pct": 10}, [25, 25]]
    )
    def test_invalid_profile_rejected_before_motion(self, profile):
        axis = self._make_profile_axis()
        with pytest.raises(ValueError, match="profile"):
            axis.move(position=50, velocity=100, profile=profile)
        axis.position_task.assert_not_called()
        assert (axis.over_acc, axis.over_dec) == (100.0, 100.0)


# ---------------------------------------------------------------------------
# LinearAxis.home(rehome_if_referenced=...) — skip the referencing run when already referenced
# ---------------------------------------------------------------------------


class TestLinearAxisHomeForce:
    """``home(rehome_if_referenced=False)`` is the recovery call after an emergency stop: acknowledge faults and re-enable the
    power stage, but do not drive an axis that still has a valid reference back to its reference switch.
    ``home()`` / ``home(rehome_if_referenced=True)`` keep re-referencing every time."""

    def _make_home_axis(self, referenced: bool) -> LinearAxis:
        axis = object.__new__(LinearAxis)
        axis.name = "TEST"
        axis.acknowledge_faults = MagicMock()
        axis.enable_powerstage = MagicMock(return_value=True)
        axis.referencing_task = MagicMock(return_value=True)
        axis.referenced = MagicMock(return_value=referenced)
        return axis

    def test_force_false_skips_referencing_when_referenced(self):
        axis = self._make_home_axis(referenced=True)
        assert axis.home(rehome_if_referenced=False) is True
        axis.acknowledge_faults.assert_called_once()
        axis.enable_powerstage.assert_called_once()
        axis.referencing_task.assert_not_called()

    def test_force_false_references_unreferenced_axis(self):
        axis = self._make_home_axis(referenced=False)
        axis.home(rehome_if_referenced=False)
        axis.referencing_task.assert_called_once_with(nonblocking=False)

    @pytest.mark.parametrize("kwargs", [{}, {"rehome_if_referenced": True}])
    def test_default_and_force_true_rereference_referenced_axis(self, kwargs):
        axis = self._make_home_axis(referenced=True)
        axis.home(**kwargs)
        axis.referencing_task.assert_called_once_with(nonblocking=False)
