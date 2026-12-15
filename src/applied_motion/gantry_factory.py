# SPDX-FileCopyrightText: 2026 Festo SE & Co. KG
# SPDX-License-Identifier: MIT

"""Factory helpers for building gantry axes and backend state from config."""

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from math import inf
from typing import Any

from applied_motion.backends.axis_protocol import Axis
from applied_motion.backends.edcon_axis import EdconAxis
from applied_motion.backends.fposbapi_axis import FPosBAxis
from applied_motion.backends.fposbapi_client import FPosBAPIClient
from applied_motion.backends.linear_axis import LinearAxis
from applied_motion.backends.rotary_axis import RotaryAxis
from applied_motion.backends.gantry_backend import (
    FPosBAPIGantryBackend,
    GantryBackend,
    ModbusGantryBackend,
)


AxisMap = dict[str, Axis]
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class GantryConstruction:
    """Fully built gantry components returned by config factories.

    Args:
        axes: Mapping of axis names to constructed axis objects.
        concurrent_axes: Optional concurrent movement subset.
        backend: Backend strategy that owns shared gantry behavior.
    """

    axes: AxisMap
    concurrent_axes: AxisMap | None
    backend: GantryBackend
    _closed: bool = field(default=False, init=False, repr=False, compare=False)

    def close(self) -> None:
        """Release backend-owned resources exactly once.

        The construction bundle is the ownership boundary for resources
        created by a gantry factory. Axis proxies use the backend-owned
        resources and are therefore not closed independently.
        """
        if self._closed:
            return
        object.__setattr__(self, "_closed", True)
        self.backend.close()


def _build_modbus_gantry(
    axes_cfg: Mapping[str, Mapping[str, Any]],
    axis_order: Sequence[str],
    concurrent_axis_names: Sequence[str] | None,
) -> GantryConstruction:
    """Build a Modbus gantry through the configurator runtime.

    Args:
        axes_cfg: Mapping of axis names to Modbus axis configuration mappings.
        axis_order: Preferred order for homing the configured axes.
        concurrent_axis_names: Optional names of axes allowed to move concurrently.

    Returns:
        Gantry construction bundle for Modbus backend.
    """
    axes: AxisMap = {}
    owned_axes: list[EdconAxis] = []
    try:
        for axis_name, axis_config in axes_cfg.items():
            axis_type = axis_config.get("type", "linear")
            axis_kwargs: dict[str, Any] = {
                "name": axis_config["name"],
                "ip": axis_config["ip"],
                "run_referencing": axis_config.get("run_referencing", True),
                "min_position": axis_config.get("min_position", -inf),
                "max_position": axis_config.get("max_position", inf),
            }
            axis: EdconAxis
            if axis_type == "linear":
                # The target window is in metres, so only linear axes take it.
                axis = LinearAxis(**axis_kwargs, target_window_m=axis_config.get("target_window_m"))
            else:
                axis = RotaryAxis(**axis_kwargs)
            axes[axis_name] = axis
            owned_axes.append(axis)
    except Exception:
        try:
            ModbusGantryBackend(owned_axes=owned_axes).close()
        except Exception:
            logger.exception("Failed to clean up Modbus axes after gantry construction failed")
        raise
    concurrent_axis_map: AxisMap | None = (
        {axis_name: axes[axis_name] for axis_name in concurrent_axis_names if axis_name in axes}
        if concurrent_axis_names
        else None
    )
    return GantryConstruction(
        axes=axes,
        concurrent_axes=concurrent_axis_map,
        backend=ModbusGantryBackend(owned_axes=owned_axes, home_order=axis_order),
    )


def _build_fposbapi_gantry(
    interface: Mapping[str, Any],
    axes_cfg: Mapping[str, Mapping[str, Any]],
    concurrent_axis_names: Sequence[str] | None,
) -> GantryConstruction:
    """Build an FPosBAPI gantry through the configurator runtime.

    Args:
        interface: FPosBAPI connection configuration, including its IP address.
        axes_cfg: Mapping of axis names to FPosBAPI axis configuration mappings.
        concurrent_axis_names: Optional names of axes allowed to move concurrently.

    Returns:
        Gantry construction bundle for FPosBAPI backend.
    """
    client_kwargs = {"timeout": interface["timeout"]} if "timeout" in interface else {}
    client = FPosBAPIClient(ip=interface["ip"], port=interface.get("port", 1234), **client_kwargs)
    backend_handler = FPosBAPIGantryBackend(client)
    try:
        client.send_command("ENABLE")
        axes: AxisMap = {
            axis_name: FPosBAxis(
                name=axis_config["name"],
                index=axis_config["index"],
                client=client,
            )
            for axis_name, axis_config in axes_cfg.items()
        }
        concurrent_axis_map: AxisMap | None = (
            {axis_name: axes[axis_name] for axis_name in concurrent_axis_names if axis_name in axes}
            if concurrent_axis_names
            else None
        )
        return GantryConstruction(axes=axes, concurrent_axes=concurrent_axis_map, backend=backend_handler)
    except Exception:
        backend_handler.close()
        raise
