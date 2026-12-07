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
    component, backend, axes_cfg, axis_order, concurrent_axes = _validated_gantry_data(
        view, options
    )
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
        raise ValueError(
            f"Config component {view.name!r} must contain an 'axes' mapping"
        )

    axis_order = _validate_axis_references(
        component.get("axis_order", list(axes_cfg)), "axis_order", axes_cfg
    )
    concurrent_raw = component.get("concurrent_axes")
    concurrent_axes = (
        _validate_axis_references(concurrent_raw, "concurrent_axes", axes_cfg)
        if concurrent_raw
        else None
    )

    if backend == "modbus":
        _validate_modbus_axes(axes_cfg)
    else:
        _validate_fposbapi_component(component, axes_cfg)

    return component, backend, axes_cfg, axis_order, concurrent_axes


def _validate_gantry_view(view: ComponentView) -> None:
    """Validate the selected component identity and supported schema versions."""
    if view.component_type != "gantry":
        raise ValueError(f"Expected a gantry component, got {view.component_type!r}")
    GantryConfig(_adapt_gantry_source(view, options), view.name)


def _adapt_gantry_source(
    view: ComponentView, options: Mapping[str, Any] | None
) -> dict[str, Any]:
    """Copy a selected source and adapt legacy axis names without mutation."""
    root = dict(view.root)
    components = root.get("components")
    if not isinstance(components, Mapping):
        return root
    component = components.get(view.name)
    if not isinstance(component, Mapping):
        return root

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
    raise TypeError(
        f"Expected GantryConstruction or Gantry, got {type(instance).__name__}"
    )
