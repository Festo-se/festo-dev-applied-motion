"""Gantry.__hash__ must not change when concurrent_axes changes (gateway SPEC T25).

concurrent_axes is a run-time setting (SetConcurrent); a gantry used as a dict key or set member must still be found
after it changes. __eq__ keeps comparing concurrent_axes. No hardware required: stub axes.
"""

from unittest.mock import MagicMock

from applied_motion.applied_motion import Gantry
from applied_motion.backends.edcon_axis import EdconAxis


def _stub_axis(name: str) -> EdconAxis:
    axis = object.__new__(EdconAxis)
    axis.name = name
    axis.move = MagicMock(return_value=True)
    return axis


def _axes() -> dict[str, EdconAxis]:
    return {n: _stub_axis(n) for n in ("X", "Y")}


def test_hash_unchanged_when_concurrent_axes_change():
    g = Gantry(axes=_axes())
    before = hash(g)
    g.concurrent_axes = {"X": g.axes["X"], "Y": g.axes["Y"]}
    assert hash(g) == before


def test_gantry_still_found_in_set_after_concurrent_axes_change():
    g = Gantry(axes=_axes())
    registry = {g}
    g.concurrent_axes = {"X": g.axes["X"]}
    assert g in registry


def test_eq_still_compares_concurrent_axes():
    axes = _axes()
    a = Gantry(axes=axes)
    b = Gantry(axes=axes, concurrent_axes={"X": axes["X"]})
    assert a != b
    assert hash(a) == hash(b)
