# SPDX-FileCopyrightText: 2026 Festo SE & Co. KG
# SPDX-License-Identifier: MIT
"""Unit tests for the applied-motion configurator registration adapter."""

import json
from dataclasses import replace
from importlib.resources import files
from typing import Any
from unittest.mock import MagicMock

import pytest
from configurator import COMPAT, STRICT, ComponentView, Configurator, Registry, ValidationError

from applied_motion.applied_motion import Gantry
from applied_motion.configurator_adapter import (
    build_gantry_from_view,
    close_gantry_construction,
    gantry_registration,
    validate_gantry_view,
)
from applied_motion.gantry_factory import GantryConstruction


def _view(
    component_type: str = "gantry",
    root_version: str | None = "4.0",
    component_version: str | None = "3.0",
) -> ComponentView:
    component = {
        "component_type": component_type,
        "backend": "modbus",
        "axes": {"X": {"name": "X", "ip": "192.168.0.193"}},
        "axis_order": ["X"],
        "concurrent_axes": None,
    }
    if component_version is not None:
        component["component_spec_version"] = component_version
    root: dict[str, Any] = {"components": {"gantry_1": component}}
    if root_version is not None:
        root["spec_version"] = root_version
    return ComponentView("gantry_1", component_type, component, root, "components.gantry_1", root["components"])


def test_build_gantry_from_view_reuses_modbus_factory(mocker):
    construction = MagicMock(spec=GantryConstruction)
    factory = mocker.patch("applied_motion.configurator_adapter._build_modbus_gantry", return_value=construction)

    result = build_gantry_from_view(_view())

    assert result is construction
    factory.assert_called_once()
    assert factory.call_args.kwargs["axes_cfg"] == _view().data["axes"]
    assert factory.call_args.kwargs["axis_order"] == ["X"]
    assert factory.call_args.kwargs["concurrent_axis_names"] is None


def test_legacy_axis_mapping_gets_identity_and_runtime_referencing_override(mocker):
    component = {
        "component_type": "gantry",
        "component_spec_version": "3.0",
        "backend": "modbus",
        "axes": {"ZP": {"ip": "192.168.0.103"}},
    }
    root = {"spec_version": "4.0", "components": {"gantry_1": component}}
    view = ComponentView("gantry_1", "gantry", component, root, "components.gantry_1", root["components"])
    factory = mocker.patch(
        "applied_motion.configurator_adapter._build_modbus_gantry", return_value=MagicMock(spec=GantryConstruction)
    )

    build_gantry_from_view(view, options={"run_referencing": False})

    axes_cfg = factory.call_args.kwargs["axes_cfg"]
    assert axes_cfg["ZP"]["name"] == "ZP"
    assert axes_cfg["ZP"]["run_referencing"] is False
    assert "name" not in component["axes"]["ZP"]
    
@pytest.mark.parametrize("backend", ["can_bus", "opc_ua"])
def test_provider_rejects_unsupported_backend_before_build(backend, mocker):
    factory = mocker.patch("applied_motion.configurator_adapter._build_modbus_gantry")
    view = _view()
    view.data["backend"] = backend

    with pytest.raises(ValueError, match=backend):
        validate_gantry_view(view)

    factory.assert_not_called()


@pytest.mark.parametrize("backend", ["can_bus", "opc_ua"])
def test_provider_rejects_unsupported_backend_before_build(backend, mocker):
    factory = mocker.patch("applied_motion.configurator_adapter._build_modbus_gantry")
    view = _view()
    view.data["backend"] = backend

    with pytest.raises(ValueError, match=backend):
        validate_gantry_view(view)

    factory.assert_not_called()

@pytest.mark.parametrize("backend", ["can_bus", "opc_ua"])
def test_public_gantry_constructor_preserves_unsupported_backend_value_error(backend, mocker):
    source = {
        "spec_version": "4.0",
        "components": {
            "gantry_1": {
                "component_class": "gantry",
                "component_spec_version": "3.0",
                "backend": backend,
                "axes": {"X": {"name": "X", "ip": "192.168.0.100"}},
            }
        }
    }
    factory = mocker.patch("applied_motion.configurator_adapter._build_modbus_gantry")

    with pytest.raises(ValueError, match=backend):
        Gantry(config=source)

    factory.assert_not_called()


def test_build_gantry_from_view_rejects_non_gantry_component():
    with pytest.raises(ValueError, match="Expected a gantry component"):
        build_gantry_from_view(_view("fluid"))


def test_gantry_registration_binds_gantry_builder():
    registration = gantry_registration()

    assert registration.name == "gantry"
    assert registration.component_type == "gantry"
    assert registration.builder is build_gantry_from_view
    assert registration.cleanup is close_gantry_construction
    assert registration.validator is validate_gantry_view
    assert registration.schema_versions == frozenset({"3.0"})
    assert registration.schema_resource is not None
    schema_resource = files(registration.schema_resource.package).joinpath(
        *registration.schema_resource.path.split("/")
    )
    assert json.loads(schema_resource.read_text(encoding="utf-8"))["$id"] == registration.schema_resource.schema_id


def test_strict_dispatch_rejects_gantry_schema_mismatch_before_building():
    built = []
    registration = replace(
        gantry_registration(),
        builder=lambda view: built.append(view.name) or object(),
    )
    source = {
        "spec_version": "4.0",
        "components": {
            "gantry_1": {
                "component_type": "gantry",
                "component_class": "plc",
                "component_spec_version": "3.0",
                "axes": {"X": {"name": "X", "ip": "192.168.0.193"}},
            }
        },
    }

    with pytest.raises(ValidationError) as error:
        Configurator.bootstrap(source, "gantry_1", Registry([registration]), validation_mode=STRICT)

    assert error.value.code == "SCHEMA_VALIDATION_FAILED"
    assert error.value.path == "components.gantry_1.component_class"
    assert built == []


@pytest.mark.parametrize(
    ("backend", "axes", "interface"),
    [
        (
            "modbus",
            {"X": {"ip": "192.168.0.193", "run_referencing": False}},
            None,
        ),
        (
            "fposbapi",
            {"X": {"index": 1}},
            {"ip": "192.168.10.25", "port": 1234},
        ),
    ],
    ids=["modbus-axis", "fposbapi-axis"],
)
def test_strict_gantry_schema_accepts_supported_backend_axis_shapes(backend, axes, interface):
    built = []
    component = {
        "component_type": "gantry",
        "component_class": "gantry",
        "component_spec_version": "3.0",
        "backend": backend,
        "axes": axes,
    }
    if interface is not None:
        component["interface"] = interface
    registration = replace(
        gantry_registration(),
        builder=lambda view: built.append(view.name) or object(),
        cleanup=None,
    )

    result = Configurator.bootstrap(
        {"spec_version": "4.0", "components": {"gantry_1": component}},
        "gantry_1",
        Registry([registration]),
        validation_mode=STRICT,
    )

    assert result.components == ("gantry_1",)
    assert built == ["gantry_1"]
    result.close()


@pytest.mark.parametrize(
    ("backend", "axes", "interface", "expected_path"),
    [
        (
            "modbus",
            {"X": {"ip": 192}},
            None,
            "components.gantry_1.axes.X.ip",
        ),
        (
            "fposbapi",
            {"X": {"index": "1"}},
            {"ip": "192.168.10.25"},
            "components.gantry_1.axes.X.index",
        ),
        (
            "fposbapi",
            {"X": {"index": 1}},
            {"ip": "192.168.10.25", "port": "1234"},
            "components.gantry_1.interface.port",
        ),
    ],
)
def test_strict_gantry_schema_rejects_malformed_nested_backend_fields_before_building(
    backend, axes, interface, expected_path
):
    built = []
    component = {
        "component_type": "gantry",
        "component_class": "gantry",
        "component_spec_version": "3.0",
        "backend": backend,
        "axes": axes,
    }
    if interface is not None:
        component["interface"] = interface
    registration = replace(
        gantry_registration(),
        builder=lambda view: built.append(view.name) or object(),
        cleanup=None,
    )

    with pytest.raises(ValidationError) as error:
        Configurator.bootstrap(
            {"spec_version": "4.0", "components": {"gantry_1": component}},
            "gantry_1",
            Registry([registration]),
            validation_mode=STRICT,
        )

    assert error.value.code == "SCHEMA_VALIDATION_FAILED"
    assert error.value.path == expected_path
    assert built == []


def test_strict_gantry_schema_leaves_axis_name_references_to_provider_validator():
    built = []
    registration = replace(
        gantry_registration(),
        builder=lambda view: built.append(view.name) or object(),
        cleanup=None,
    )
    component = {
        "component_type": "gantry",
        "component_class": "gantry",
        "component_spec_version": "3.0",
        "backend": "modbus",
        "axes": {"X": {"ip": "192.168.0.193"}},
        "axis_order": ["missing_axis"],
    }

    with pytest.raises(ValidationError) as error:
        Configurator.bootstrap(
            {"spec_version": "4.0", "components": {"gantry_1": component}},
            "gantry_1",
            Registry([registration]),
            validation_mode=STRICT,
        )

    assert error.value.code == "VALIDATOR_FAILED"
    assert "unknown axes" in str(error.value.cause)
    assert built == []


def test_compat_dispatch_does_not_apply_provider_schema():
    built = []
    registration = replace(
        gantry_registration(),
        builder=lambda view: built.append(view.name) or object(),
    )
    source = {
        "spec_version": "4.0",
        "components": {
            "gantry_1": {
                "component_type": "gantry",
                "component_class": "plc",
                "component_spec_version": "3.0",
                "axes": {"X": {"name": "X", "ip": "192.168.0.193"}},
            }
        }
    }

    result = Configurator.bootstrap(source, "gantry_1", Registry([registration]), validation_mode=COMPAT)

    assert result.components == ("gantry_1",)
    assert built == ["gantry_1"]
    assert registration.schema_versions == frozenset({"3.0"})


def test_gantry_registration_validates_without_opening_backend():
    assert validate_gantry_view(_view()) is None


@pytest.mark.parametrize("root_version", [None, "3.0", "5.0"])
def test_gantry_validator_rejects_unsupported_root_version(root_version):
    with pytest.raises(ValueError, match="Unsupported spec_version"):
        validate_gantry_view(_view(root_version=root_version))


@pytest.mark.parametrize("component_version", [None, "2.0"])
def test_gantry_validator_rejects_missing_or_unsupported_component_version(component_version):
    with pytest.raises(ValueError, match="Unsupported component_spec_version"):
        validate_gantry_view(_view(component_version=component_version))


def test_gantry_construction_closes_backend_once():
    backend = MagicMock()
    construction = GantryConstruction(axes={}, concurrent_axes=None, backend=backend)

    construction.close()
    construction.close()

    backend.close.assert_called_once_with()


def test_gantry_cleanup_rejects_non_construction_instance():
    with pytest.raises(TypeError, match="Expected GantryConstruction or Gantry"):
        close_gantry_construction(object())
