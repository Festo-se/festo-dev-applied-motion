"""Gantry.move_to batching: a move that does not fit the current batch starts the next one (gateway SPEC T25).

No hardware required: stub axes, and ``_move_dispatch`` is wrapped to record each dispatched batch.
"""

from collections import deque
from unittest.mock import MagicMock

from applied_motion.applied_motion import Gantry
from applied_motion.backends.edcon_axis import EdconAxis


def _stub_axis(name: str) -> EdconAxis:
    axis = object.__new__(EdconAxis)
    axis.name = name
    axis.move = MagicMock(return_value=True)
    return axis


def _gantry(concurrent: tuple[str, ...]) -> tuple[Gantry, list[list[str]]]:
    axes = {n: _stub_axis(n) for n in ("X", "Y", "ZP")}
    g = Gantry(axes=axes, concurrent_axes={n: axes[n] for n in concurrent})
    batches: list[list[str]] = []
    dispatch = g._move_dispatch

    def recording(moves, *args, **kwargs):
        batches.append([next(iter(m)) for m in moves])
        return dispatch(moves, *args, **kwargs)

    g._move_dispatch = recording
    return g, batches


def _moves(*names: str) -> deque:
    return deque({n: {"position": 10.0 + i, "velocity": 50.0}} for i, n in enumerate(names))


class TestNoMoveDropped:
    def test_non_concurrent_axis_after_a_concurrent_one_is_dispatched(self):
        g, batches = _gantry(("X", "Y"))
        g.move_to(_moves("X", "ZP", "Y"))
        assert batches == [["X"], ["ZP"], ["Y"]]
        for name in ("X", "Y", "ZP"):
            g.axes[name].move.assert_called_once()

    def test_repeated_concurrent_axis_starts_the_next_batch(self):
        g, batches = _gantry(("X", "Y"))
        g.move_to(_moves("X", "Y", "ZP", "X", "X"))
        assert batches == [["X", "Y"], ["ZP"], ["X"], ["X"]]
        assert g.axes["X"].move.call_count == 3

    def test_each_move_keeps_its_own_target(self):
        g, _ = _gantry(("X", "Y"))
        g.move_to(_moves("X", "ZP", "Y"))
        assert g.axes["ZP"].move.call_args.kwargs["position"] == 11.0
        assert g.axes["Y"].move.call_args.kwargs["position"] == 12.0
