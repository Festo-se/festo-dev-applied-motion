# SPDX-FileCopyrightText: 2026 Festo SE & Co. KG
# SPDX-License-Identifier: MIT
"""Applied-motion registration adapter for the configurator kernel."""

from collections.abc import Mapping
from typing import Any, cast

from configurator import (
    COMPAT,
    ComponentView,
    Registration,
    SchemaResource,
    ValidationMode,
)

from applied_motion.applied_motion import Gantry
from applied_motion.gantry_factory import (
    GantryConstruction,
    _build_fposbapi_gantry,
    _build_modbus_gantry,
)

_SUPPORTED_ROOT_SPEC_VERSION = "4.0"
_SUPPORTED_COMPONENT_SPEC_VERSION = "3.0"


def build_gantry_from_view(
    view: ComponentView,
    *,
    mode: ValidationMode = COMPAT,
    options: Mapping[str, Any] | None = None,
    resolver: Any = None,
    runtime: Any = None,
) -> GantryConstruction | Gantry:
    """Build a gantry from the provider-selected component data.

    Args:
        view: Configurator-selected view for one ``gantry`` component.
        mode: Configurator validation mode, accepted for builder protocol
            compatibility.
        options: Configurator build options, accepted for builder protocol
            compatibility.
        resolver: Configurator resolver, accepted for builder protocol
            compatibility.
        runtime: Shared runtime registry for transparent construction. When
            absent, the compatibility builder returns a construction bundle.

    Returns:
        Applied-motion gantry instance when called by a runtime, otherwise a
        construction bundle containing axes, concurrency, and backend ownership.

    Raises:
        ValueError: If the view is not a gantry component or its backend is
            unsupported by the existing applied-motion factory.
    """
    _ = mode, resolver
    component, backend, axes_cfg, axis_order, concurrent_axes = _validated_gantry_data(view, options)
    if backend == "modbus":
        construction = _build_modbus_gantry(
            axes_cfg=axes_cfg,
            axis_order=axis_order,
            concurrent_axis_names=concurrent_axes,
        )
    elif backend == "fposbapi":
        interface = component["interface"]
        if not isinstance(interface, Mapping):
            raise ValueError("FPosBAPI config must contain an 'interface' mapping")
        construction = _build_fposbapi_gantry(
            interface=interface,
            axes_cfg=axes_cfg,
            concurrent_axis_names=concurrent_axes,
        )
        if options is not None and options.get("run_referencing") is True:
            construction.backend.home(construction.axes)
    else:
        raise ValueError(f"Unsupported backend: {backend!r}")
    if runtime is None:
        return construction
    return Gantry._from_construction(construction, runtime)


def validate_gantry_view(
    view: ComponentView,
    *,
    options: Mapping[str, Any] | None = None,
    **_: Any,
) -> None:
    """Validate a selected gantry without opening a backend or axis.

    Args:
        view: Selected configurator component view.
        options: Optional application-level build options.

    Raises:
        ValueError: If the selected component has an unsupported version or
            does not satisfy the applied-motion configuration contract.
    """
    _validated_gantry_data(view, options)


def _validated_gantry_data(
    view: ComponentView,
    options: Mapping[str, Any] | None,
) -> tuple[dict[str, Any], str, Mapping[str, Any], list[str], list[str] | None]:
    """Validate selected gantry data and return values needed by its builder.

    Args:
        view: Selected Configurator view for a gantry component.
        options: Optional application-level build options.

    Returns:
        Adapted component data, backend name, axis mapping, homing order, and
        optional concurrent-axis names.

    Raises:
        ValueError: If versions, component fields, or backend-specific values
            are invalid.
    """
    _validate_gantry_view(view)
    component = _adapt_gantry_data(view.data, options)
    backend = _validate_backend_name(component.get("backend", "modbus"))

    axes_cfg = component.get("axes")
    if not isinstance(axes_cfg, Mapping):
        raise ValueError(f"Config component {view.name!r} must contain an 'axes' mapping")

    axis_order = _validate_axis_references(component.get("axis_order", list(axes_cfg)), "axis_order", axes_cfg)
    concurrent_raw = component.get("concurrent_axes")
    concurrent_axes = _validate_axis_references(concurrent_raw, "concurrent_axes", axes_cfg) if concurrent_raw else None

    if backend == "modbus":
        _validate_modbus_axes(axes_cfg)
    else:
        _validate_fposbapi_component(component, axes_cfg)

    return component, backend, axes_cfg, axis_order, concurrent_axes


def _validate_gantry_view(view: ComponentView) -> None:
    """Validate the selected component identity and supported schema versions."""
    if view.component_type != "gantry":
        raise ValueError(f"Expected a gantry component, got {view.component_type!r}")
    root_version = view.root.get("spec_version")
    if root_version != _SUPPORTED_ROOT_SPEC_VERSION:
        raise ValueError(f"Unsupported spec_version: {root_version}. Expected {_SUPPORTED_ROOT_SPEC_VERSION}")
    component_version = view.data.get("component_spec_version")
    if component_version != _SUPPORTED_COMPONENT_SPEC_VERSION:
        raise ValueError(
            f"Unsupported component_spec_version: {component_version}. Expected {_SUPPORTED_COMPONENT_SPEC_VERSION}"
        )


def _validate_backend_name(backend: Any) -> str:
    """Return a supported backend name or raise for unsupported values."""
    if not isinstance(backend, str) or backend not in {"modbus", "fposbapi"}:
        raise ValueError(f'Unsupported backend: {backend!r}. Expected "modbus" or "fposbapi".')
    return backend


def _validate_axis_names(value: Any, field_name: str) -> list[str]:
    """Return a list of axis names after validating its element types."""
    if not isinstance(value, list) or not all(isinstance(axis_name, str) for axis_name in value):
        raise ValueError(f"Config {field_name} must be a list of axis-name strings")
    return cast(list[str], value)


def _validate_axis_references(value: Any, field_name: str, axes_cfg: Mapping[str, Any]) -> list[str]:
    """Validate an axis-name list and ensure each name exists in the axis map."""
    axis_names = _validate_axis_names(value, field_name)
    unknown_axis_order = [axis_name for axis_name in axis_names if axis_name not in axes_cfg]
    if unknown_axis_order:
        raise ValueError(f"Config {field_name} references unknown axes: {unknown_axis_order}")
    return axis_names


def _validate_modbus_axes(axes_cfg: Mapping[str, Any]) -> None:
    """Validate the per-axis fields required by the Modbus backend."""
    for axis_name, axis_cfg in axes_cfg.items():
        if not isinstance(axis_cfg, Mapping):
            raise ValueError(f"Axis config for {axis_name!r} must be a dict")
        if not isinstance(axis_cfg.get("name"), str):
            raise ValueError(f"Modbus axis {axis_name!r} must define string field 'name'")
        if not isinstance(axis_cfg.get("ip"), str):
            raise ValueError(f"Modbus axis {axis_name!r} must define string field 'ip'")
        target_window_m = axis_cfg.get("target_window_m")
        if target_window_m is not None and (
            isinstance(target_window_m, bool) or not isinstance(target_window_m, (int, float)) or target_window_m <= 0
        ):
            raise ValueError(f"Modbus axis {axis_name!r} field 'target_window_m' must be a positive number or null")
        if target_window_m is not None and axis_cfg.get("type", "linear") != "linear":
            raise ValueError(f"Modbus axis {axis_name!r} field 'target_window_m' is only supported on linear axes")


def _validate_fposbapi_component(component: Mapping[str, Any], axes_cfg: Mapping[str, Any]) -> None:
    """Validate the interface and per-axis fields required by FPosBAPI."""
    interface = component.get("interface")
    if not isinstance(interface, Mapping):
        raise ValueError("FPosBAPI config must contain an 'interface' mapping")
    if not isinstance(interface.get("ip"), str):
        raise ValueError("FPosBAPI interface must define string field 'ip'")
    if "port" in interface and not isinstance(interface["port"], int):
        raise ValueError("FPosBAPI interface 'port' must be an int")
    if (
        "timeout" in interface
        and interface["timeout"] is not None
        and not isinstance(interface["timeout"], (int, float))
    ):
        raise ValueError("FPosBAPI interface 'timeout' must be numeric or null")
    _validate_fposbapi_axes(axes_cfg)


def _validate_fposbapi_axes(axes_cfg: Mapping[str, Any]) -> None:
    """Validate the per-axis fields required by FPosBAPI."""
    for axis_name, axis_cfg in axes_cfg.items():
        if not isinstance(axis_cfg, Mapping):
            raise ValueError(f"Axis config for {axis_name!r} must be a dict")
        if not isinstance(axis_cfg.get("name"), str):
            raise ValueError(f"FPosBAPI axis {axis_name!r} must define string field 'name'")
        if not isinstance(axis_cfg.get("index"), int):
            raise ValueError(f"FPosBAPI axis {axis_name!r} must define int field 'index'")


def _adapt_gantry_data(component: Mapping[str, Any], options: Mapping[str, Any] | None) -> dict[str, Any]:
    """Copy selected gantry data and adapt legacy axis names without mutation.

    Args:
        component: Configurator-selected component mapping.
        options: Optional build options.

    Returns:
        A copied component mapping with axis identity/referencing overrides.
    """
    adapted_component = dict(component)
    axes = adapted_component.get("axes")
    if isinstance(axes, Mapping):
        adapted_axes: dict[str, Any] = {}
        for axis_name, axis_config in axes.items():
            if isinstance(axis_config, Mapping):
                adapted_axis = dict(axis_config)
                adapted_axis.setdefault("name", axis_name)
                if options is not None and "run_referencing" in options:
                    adapted_axis["run_referencing"] = options["run_referencing"]
                adapted_axes[axis_name] = adapted_axis
            else:
                adapted_axes[axis_name] = axis_config
        adapted_component["axes"] = adapted_axes

    return adapted_component


def gantry_registration() -> Registration:
    """Return the explicit configurator registration for gantry components.

    Returns:
        Registration that binds the logical ``gantry`` component type to the
        applied-motion construction adapter.
    """
    return Registration(
        name="gantry",
        component_type="gantry",
        schema_versions=frozenset({_SUPPORTED_COMPONENT_SPEC_VERSION}),
        schema_resource=SchemaResource(
            "urn:festo:applied-motion:gantry:3.0",
            "applied_motion",
            "data/schemas/gantry-3.0.schema.json",
        ),
        builder=build_gantry_from_view,
        validator=validate_gantry_view,
        cleanup=close_gantry_construction,
    )


def close_gantry_construction(instance: Any) -> None:
    """Close a builder-created gantry construction.

    Args:
        instance: Construction returned by the gantry builder.

    Raises:
        TypeError: If the managed instance is not a gantry construction.
    """
    if isinstance(instance, GantryConstruction):
        instance.close()
        return
    if isinstance(instance, Gantry):
        instance._close_backend()
        return
    raise TypeError(f"Expected GantryConstruction or Gantry, got {type(instance).__name__}")
