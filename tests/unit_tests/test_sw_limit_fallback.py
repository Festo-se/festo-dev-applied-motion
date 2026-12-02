"""EdconAxis._read_sw_limit: PROFIdrive PNU first, Festo LINT PNU (1e-10 m) when the drive rejects it."""

from unittest.mock import MagicMock

import pytest

from applied_motion.backends.edcon_axis import SW_LIMIT_PNUS, EdconAxis


def _axis(values: dict[int, int | None], pos_scale_exp: int | None = -6) -> EdconAxis:
    axis = object.__new__(EdconAxis)
    axis.name = "X"
    axis.com = MagicMock()
    axis.com.read_pnu.side_effect = lambda pnu: values.get(pnu)
    axis._pos_scale_exp = pos_scale_exp
    return axis


def test_profidrive_pnu_used_when_answered() -> None:
    """A drive that answers PNU 835 is read there only."""
    axis = _axis({835: 300_000, 11585: 5_000_000_000})
    assert axis._read_sw_limit(SW_LIMIT_PNUS["pos"]) == 300_000
    axis.com.read_pnu.assert_called_once_with(835)


@pytest.mark.parametrize(
    ("raw", "exp", "expected"),
    [
        (5_000_000_000, -6, 500_000),  # X on a CMMT-ST 36.11.0: 500 mm in micrometres
        (-77_000_000, -6, -7_700),  # ZG negative limit: -7.7 mm
        (1_000_000_000, -3, 100),  # 100 mm at millimetre resolution
    ],
)
def test_festo_pnu_converted_with_position_resolution(raw: int, exp: int, expected: int) -> None:
    """A rejected PNU 835 falls back to 11585, scaled from 1e-10 m to drive units."""
    axis = _axis({835: None, 11585: raw}, pos_scale_exp=exp)
    assert axis._read_sw_limit(SW_LIMIT_PNUS["pos"]) == expected


def test_neither_readable_raises() -> None:
    """No readable limit is an error, not a silent None."""
    with pytest.raises(RuntimeError, match="834 / 11584"):
        _axis({})._read_sw_limit(SW_LIMIT_PNUS["neg"])
