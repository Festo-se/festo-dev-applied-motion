"""Gantry.set_concurrent(names) (gateway SPEC T25, SetConcurrent RPC).

Sets which axes may move together in later non-concurrent ``move_to`` calls. ``concurrent_axes`` stays an AxisMap
(name -> axis). Unknown and duplicate names are warned and skipped; an empty list clears the grouping.
No hardware required: stub axes.
"""

import logging
from collections import deque
from unittest.mock import MagicMock

from applied_motion.applied_motion import Gantry
from applied_motion.backends.edcon_axis import EdconAxis


def _stub_axis(name: str) -> EdconAxis:
    axis = object.__new__(EdconAxis)
    axis.name = name
    axis.move = MagicMock(return_value=True)
    return axis


def _gantry() -> Gantry:
    return Gantry(axes={n: _stub_axis(n) for n in ("X", "Y", "ZP")})


def test_set_concurrent_builds_axis_map():
    g = _gantry()
    g.set_concurrent(["X", "Y"])
    assert g.concurrent_axes == {"X": g.axes["X"], "Y": g.axes["Y"]}


def test_unknown_and_duplicate_names_are_warned_and_skipped(caplog):
    g = _gantry()
    with caplog.at_level(logging.WARNING, logger="applied_motion"):
        g.set_concurrent(["X", "Q", "X", "Y"])
    assert g.concurrent_axes == {"X": g.axes["X"], "Y": g.axes["Y"]}
    assert "unknown axis 'Q'" in caplog.text
    assert "duplicate axis 'X'" in caplog.text


def test_empty_clears_grouping():
    g = _gantry()
    g.set_concurrent(["X", "Y"])
    g.set_concurrent([])
    assert g.concurrent_axes is None


def test_later_moves_use_the_new_grouping():
    g = _gantry()
    batches: list[list[str]] = []
    dispatch = g._move_dispatch

    def recording(moves, *args, **kwargs):
        batches.append([next(iter(m)) for m in moves])
        return dispatch(moves, *args, **kwargs)

    g._move_dispatch = recording
    g.set_concurrent(["X", "Y"])
    g.move_to(deque([{"X": {"position": 1.0, "velocity": 5.0}}, {"Y": {"position": 2.0, "velocity": 5.0}}]))
    assert batches == [["X", "Y"]]
