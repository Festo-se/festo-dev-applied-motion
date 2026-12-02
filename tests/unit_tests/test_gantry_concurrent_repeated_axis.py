"""Gantry.move_to(concurrent=True) with a repeated axis (gateway SPEC T25).

A concurrent request runs consecutive moves with distinct axes together. A repeated axis ends the batch with a
warning and starts the next one, so one axis never gets two simultaneous moves (two position tasks racing on one
drive). No hardware required: stub axes, and ``_move_dispatch`` is wrapped to record each dispatched batch.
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


def _gantry() -> tuple[Gantry, list[list[str]]]:
    axes = {n: _stub_axis(n) for n in ("X", "Y", "ZP")}
    g = Gantry(axes=axes)
    batches: list[list[str]] = []
    dispatch = g._move_dispatch

    def recording(moves, *args, **kwargs):
        batches.append([next(iter(m)) for m in moves])
        return dispatch(moves, *args, **kwargs)

    g._move_dispatch = recording
    return g, batches


def _moves(*names: str) -> deque:
    return deque({n: {"position": 10.0 * i, "velocity": 20.0}} for i, n in enumerate(names, start=1))


def test_repeated_axis_starts_a_new_concurrent_batch(caplog):
    g, batches = _gantry()
    with caplog.at_level(logging.WARNING, logger="applied_motion"):
        g.move_to(_moves("X", "Y", "X"), concurrent=True)
    assert batches == [["X", "Y"], ["X"]]
    assert "repeated" in caplog.text


def test_every_move_runs_once_in_request_order():
    g, batches = _gantry()
    g.move_to(_moves("X", "X", "Y", "ZP", "Y"), concurrent=True)
    assert batches == [["X"], ["X", "Y", "ZP"], ["Y"]]
    x_targets = [c.kwargs["position"] for c in g.axes["X"].move.call_args_list]
    assert x_targets == [10.0, 20.0]


def test_distinct_axes_stay_one_batch_without_warning(caplog):
    g, batches = _gantry()
    with caplog.at_level(logging.WARNING, logger="applied_motion"):
        g.move_to(_moves("X", "Y", "ZP"), concurrent=True)
    assert batches == [["X", "Y", "ZP"]]
    assert "repeated" not in caplog.text
