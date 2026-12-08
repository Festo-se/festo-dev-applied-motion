# SPDX-FileCopyrightText: 2026 Festo SE & Co. KG
# SPDX-License-Identifier: MIT

"""Explicit linear EDCON axis implementation."""

from .edcon_axis import EdconAxis


class LinearAxis(EdconAxis):
    """Recommended explicit EDCON axis for linear motion in mm and mm/s.

    Use this class for new linear Modbus axes. It preserves the behavior of
    direct ``EdconAxis`` construction while making the coordinate type explicit;
    ``EdconAxis`` remains available for existing code.
    """

    _coordinate_kind = "linear"
