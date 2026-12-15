"""Unit tests for EdconAxis construction and identity.

Coverage areas
--------------
* ``EdconAxis.__init__`` — attribute storage, ComModbus instantiation,
  SW-limit PNU reads, max_speed calculation, and the MotionHandler method
  calls that occur during initialisation.
* ``EdconAxis.__eq__`` — equality semantics and the NotImplementedError
  guard against cross-type comparisons.

No hardware or network connection required.  All tests either use the
``axis_mock`` fixture (which patches ``ComModbus`` and ``MotionHandler``)
or construct bare instances via ``object.__new__`` for equality tests.
"""

from unittest.mock import call, patch, MagicMock

import pytest

from applied_motion.backends.edcon_axis import EdconAxis
from applied_motion.backends.linear_axis import LinearAxis
from applied_motion.backends.rotary_axis import RotaryAxis


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _bare_axis(name: str = "TEST", ip: str = "192.168.0.1") -> EdconAxis:
    """Return a EdconAxis whose __init__ has been bypassed entirely.

    Only ``name`` and ``ip`` are set; suitable for equality tests that
    do not exercise any MotionHandler behaviour.
    """
    axis = object.__new__(EdconAxis)
    axis.name = name
    axis.ip = ip
    return axis


# ---------------------------------------------------------------------------
# EdconAxis.__init__
# ---------------------------------------------------------------------------


class TestEdconAxisInitialization:
    """Verify that EdconAxis.__init__ stores the right state and delegates
    correctly to its hardware dependencies."""

    def test_name_attribute_stored(self, axis_mock):
        assert axis_mock.name == "X"

    def test_ip_attribute_stored(self, axis_mock):
        assert axis_mock.ip == "192.168.0.100"

    def test_commodbus_instantiated_with_ip(self, axis_mock, mocker):
        """ComModbus must be called exactly once with the axis IP so the
        constructor connects to the correct drive on the network."""
        # axis_mock was built with the default IP; inspect the patch call
        # by constructing a second axis with a known IP via the same patch.
        mock_com = MagicMock()
        mock_com.read_pnu.return_value = 0

        from edcon.edrive.motion_handler import MotionHandler

        with patch("applied_motion.backends.edcon_axis.ComModbus", return_value=mock_com) as mock_cls:
            with patch.object(
                MotionHandler,
                "__init__",
                lambda self, com: setattr(self, "min_velocity", 0.0) or setattr(self, "max_velocity", 0.0),
            ):
                with patch.object(MotionHandler, "acknowledge_faults"):
                    with patch.object(MotionHandler, "enable_powerstage", return_value=True):
                        with patch.object(MotionHandler, "configure_software_limit_switch"):
                            with patch.object(MotionHandler, "fault_present", return_value=False):
                                with patch.object(MotionHandler, "fault_string", return_value=""):
                                    with patch.object(MotionHandler, "current_fault_code", return_value=0):
                                        axis = EdconAxis(name="Y", ip="10.0.0.99")
            mock_cls.assert_called_once_with("10.0.0.99")

    def test_neg_sw_limit_read_from_pnu_11584(self, axis_mock):
        """Negative SW limit must be loaded from PNU 11584 so the axis
        correctly bounds all subsequent relative and absolute moves."""
        assert axis_mock._neg_sw_limit == -300_000

    def test_pos_sw_limit_read_from_pnu_11585(self, axis_mock):
        """Positive SW limit must be loaded from PNU 11585."""
        assert axis_mock._pos_sw_limit == 300_000

    def test_max_speed_equals_max_of_absolute_velocity_bounds(self, axis_mock):
        """max_speed must be the larger of |min_velocity| and |max_velocity|
        so callers can always clamp to the physically achievable top speed."""
        expected = max(abs(-50.0), abs(50.0))
        assert axis_mock.max_speed == expected

    def test_acknowledge_faults_called_during_init(self, axis_mock):
        """acknowledge_faults must be called during __init__ to clear any
        latched errors before the axis is used; skipping it risks leaving
        the drive in a locked state."""
        from edcon.edrive.motion_handler import MotionHandler

        # The mock was set up on MotionHandler; access it via the class to
        # check it was called on the instance.
        MotionHandler.acknowledge_faults.assert_called()

    def test_configure_software_limit_switch_enabled_during_init(self, axis_mock):
        """Software limit switch must be activated during __init__ so that
        moves are bounded by the loaded SW limits from the first command."""
        from edcon.edrive.motion_handler import MotionHandler

        MotionHandler.configure_software_limit_switch.assert_called_with(True)

    def test_com_attribute_is_the_mocked_com_object(self, axis_mock):
        """axis.com must be the exact object returned by ComModbus() so
        that downstream methods share the same mock and call records."""
        assert axis_mock.com is axis_mock._mock_com


# ---------------------------------------------------------------------------
# EdconAxis.__eq__
# ---------------------------------------------------------------------------


class TestEdconAxisEquality:
    """Verify the equality contract for EdconAxis instances."""

    def test_identical_name_and_ip_are_equal(self):
        a = _bare_axis("X", "192.168.0.193")
        b = _bare_axis("X", "192.168.0.193")
        assert a == b

    def test_different_names_are_not_equal(self):
        a = _bare_axis("X", "192.168.0.193")
        b = _bare_axis("Y", "192.168.0.193")
        assert a != b

    def test_different_ips_are_not_equal(self):
        a = _bare_axis("X", "192.168.0.193")
        b = _bare_axis("X", "192.168.0.32")
        assert a != b

    def test_different_name_and_ip_are_not_equal(self):
        a = _bare_axis("X", "192.168.0.193")
        b = _bare_axis("Y", "192.168.0.32")
        assert a != b

    def test_comparison_with_non_axis_returns_false(self):
        """Comparing EdconAxis with non-EdconAxis object returns False."""
        axis = _bare_axis()
        assert (axis == "not-an-axis") is False

    def test_comparison_with_none_returns_false(self):
        axis = _bare_axis()
        assert (axis == None) is False  # noqa: E711 — intentional direct comparison

    def test_comparison_with_dict_returns_false(self):
        axis = _bare_axis()
        assert (axis == {"name": "X", "ip": "192.168.0.193"}) is False


# ---------------------------------------------------------------------------
# EdconAxis.__repr__
# ---------------------------------------------------------------------------


class TestEdconAxisRepr:
    """Verify the __repr__ contract for EdconAxis instances."""

    def test_repr_contains_class_name(self):
        axis = _bare_axis("X", "192.168.0.1")
        assert "EdconAxis" in repr(axis)

    def test_repr_contains_name(self):
        axis = _bare_axis("X", "192.168.0.1")
        assert "X" in repr(axis)

    def test_repr_contains_ip(self):
        axis = _bare_axis("X", "192.168.0.193")
        assert "192.168.0.193" in repr(axis)

    def test_repr_format(self):
        axis = _bare_axis("Y", "10.0.0.5")
        assert repr(axis) == "EdconAxis(name='Y', ip='10.0.0.5')"


# ---------------------------------------------------------------------------
# EdconAxis.__hash__
# ---------------------------------------------------------------------------


class TestEdconAxisHash:
    """Verify the __hash__ contract for EdconAxis instances."""

    def test_equal_axes_have_equal_hashes(self):
        """Axes with the same name and ip must produce the same hash so they
        can be used interchangeably in sets and dicts."""
        a = _bare_axis("X", "192.168.0.193")
        b = _bare_axis("X", "192.168.0.193")
        assert hash(a) == hash(b)

    def test_axis_usable_as_dict_key(self):
        axis = _bare_axis("X", "192.168.0.193")
        d = {axis: "value"}
        assert d[axis] == "value"

    def test_axis_usable_in_set(self):
        a = _bare_axis("X", "192.168.0.193")
        b = _bare_axis("X", "192.168.0.193")
        s = {a, b}
        assert len(s) == 1

    def test_different_axes_likely_different_hashes(self):
        """Different name/ip combinations should produce different hashes.
        Hash collisions are theoretically possible but extremely unlikely
        for typical axis configurations."""
        a = _bare_axis("X", "192.168.0.193")
        b = _bare_axis("Y", "192.168.0.32")
        assert hash(a) != hash(b)


class TestEdconAxisClose:
    """Verify explicit axis cleanup without touching hardware."""

    def test_close_disables_power_and_stops_io_once(self, axis_mock, mocker):
        disable_powerstage = mocker.patch.object(axis_mock, "disable_powerstage")

        axis_mock.close()
        axis_mock.close()

        disable_powerstage.assert_called_once_with()
        axis_mock._mock_com.stop_io.assert_called_once_with()

    def test_close_stops_io_even_when_disabling_power_fails(self, axis_mock, mocker):
        disable_powerstage = mocker.patch.object(
            axis_mock,
            "disable_powerstage",
            side_effect=RuntimeError("power-stage shutdown failed"),
        )

        with pytest.raises(RuntimeError, match="power-stage shutdown failed"):
            axis_mock.close()

        disable_powerstage.assert_called_once_with()
        axis_mock._mock_com.stop_io.assert_called_once_with()


class TestLinearAxisTargetWindow:
    """The drive ends a move once the axis is inside its target window (PNU 11153, metres). Its default is wide
    (about +-0.6 mm on our drives), so a move can stop that far from the target and a smaller correction move does
    nothing. ``target_window_m`` writes a tighter window at construction; the drive loses it on a power cycle."""

    @pytest.fixture()
    def make_axis(self, axis_mock):
        """Build further axes under the ``axis_mock`` patches (ComModbus and MotionHandler stay mocked)."""
        mock_com = axis_mock._mock_com
        pnu_values = {11153: 0.0}
        base_read = mock_com.read_pnu.side_effect

        def _write_pnu(pnu, subindex=0, value=0, forced_format=None):
            pnu_values[pnu] = value
            return True

        mock_com.write_pnu.side_effect = _write_pnu
        mock_com.read_pnu.side_effect = lambda pnu, *a, **kw: pnu_values.get(pnu, base_read(pnu))

        def _make(**kwargs):
            mock_com.reset_mock()
            return LinearAxis(name="X", ip="127.0.0.9", **kwargs)

        return _make

    def test_target_window_written_and_read_back(self, make_axis, caplog):
        with caplog.at_level("INFO", logger="applied_motion"):
            axis = make_axis(target_window_m=5e-5)
        axis.com.write_pnu.assert_called_once_with(11153, value=5e-5)
        assert call(11153) in axis.com.read_pnu.call_args_list
        assert "target window" in caplog.text

    def test_no_write_without_target_window(self, make_axis):
        axis = make_axis()
        axis.com.write_pnu.assert_not_called()

    def test_read_back_mismatch_is_warned(self, make_axis, caplog):
        axis_com = make_axis().com
        axis_com.write_pnu.side_effect = lambda *a, **kw: False  # drive rejects the write; value stays 0.0
        with caplog.at_level("WARNING", logger="applied_motion"):
            make_axis(target_window_m=5e-5)
        assert "target window not applied" in caplog.text

    @pytest.mark.parametrize("bad", [0, -1e-5, "5e-5", True])
    def test_invalid_target_window_rejected_before_connecting(self, make_axis, bad):
        with patch("applied_motion.backends.edcon_axis.ComModbus") as mock_cls:
            with pytest.raises(ValueError, match="target_window_m"):
                LinearAxis(name="X", ip="127.0.0.9", target_window_m=bad)
        mock_cls.assert_not_called()

    @pytest.mark.parametrize("axis_class", [EdconAxis, RotaryAxis])
    def test_only_linear_axis_takes_target_window(self, axis_class):
        """The window is in the drive's position unit: metres on a linear drive, revolutions on a rotary one."""
        with patch("applied_motion.backends.edcon_axis.ComModbus") as mock_cls:
            with pytest.raises(TypeError, match="target_window_m"):
                axis_class(name="X", ip="127.0.0.9", target_window_m=5e-5)
        mock_cls.assert_not_called()
