"""Unit tests for EdconAxis telemetry: read_torque() and I/O-cycle listeners.

No hardware required: uses the conftest ``axis_mock`` (ComModbus and MotionHandler mocked).
"""

from unittest.mock import MagicMock

from applied_motion.backends.edcon_axis import TORQUE_ACT_PNU


class TestReadTorque:
    def test_reads_actual_torque_pnu(self, axis_mock):
        axis_mock._mock_com.read_pnu.side_effect = lambda pnu: 0.42 if pnu == TORQUE_ACT_PNU else 0
        assert axis_mock.read_torque() == 0.42

    def test_failed_read_returns_none(self, axis_mock):
        axis_mock._mock_com.read_pnu.side_effect = lambda pnu: None
        assert axis_mock.read_torque() is None


def _cycle(axis):
    """Run one I/O cycle the way edcon's IOThread does."""
    axis.com.io_thread.perform_io()


class TestIoListeners:
    def test_listener_gets_each_cycles_process_data_after_the_exchange(self, axis_mock):
        com = axis_mock._mock_com
        order = []
        com.perform_io = MagicMock(side_effect=lambda: order.append("io"))
        com.in_data, com.out_data = b"\x01" * 56, b"\x02" * 56
        axis_mock._add_io_listener(lambda i, o: order.append(("listener", i[0], o[0])))
        _cycle(axis_mock)
        _cycle(axis_mock)
        assert order == ["io", ("listener", 1, 2), "io", ("listener", 1, 2)]

    def test_failing_listener_is_removed_and_does_not_reach_the_io_thread(self, axis_mock):
        com = axis_mock._mock_com
        com.perform_io = MagicMock()
        good = MagicMock()
        axis_mock._add_io_listener(MagicMock(side_effect=RuntimeError("boom")))
        axis_mock._add_io_listener(good)
        _cycle(axis_mock)  # must not raise: edcon would stop the I/O thread
        _cycle(axis_mock)
        assert good.call_count == 2
        assert len(axis_mock._io_listeners) == 1

    def test_remove_listener(self, axis_mock):
        axis_mock._mock_com.perform_io = MagicMock()
        listener = MagicMock()
        axis_mock._add_io_listener(listener)
        axis_mock._remove_io_listener(listener)
        _cycle(axis_mock)
        listener.assert_not_called()

    def test_restarted_io_uses_the_wrapped_cycle(self, axis_mock):
        com = axis_mock._mock_com
        com.perform_io = MagicMock()
        listener = MagicMock()
        axis_mock._add_io_listener(listener)
        com.perform_io()  # what a new IOThread from start_io() would call
        listener.assert_called_once()
