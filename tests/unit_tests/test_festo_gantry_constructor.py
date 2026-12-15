"""Unit tests for Configurator-backed and manually constructed gantries."""

import copy
import json
from unittest.mock import MagicMock

import pytest
from configurator import BuilderError, ValidationError, load_consolidated_config

from applied_motion import Gantry, EdconAxis, LinearAxis, FPosBAPIClient, FPosBAxis
from applied_motion.backends.gantry_backend import ModbusGantryBackend


_MODBUS_CONFIG = {
    "spec_version": "4.0",
    "system_config": {"metadata": {}},
    "component_config": {
        "metadata": {},
        "components": {
            "gantry_1": {
                "component_spec_version": "3.0",
                "component_class": "gantry",
                "backend": "modbus",
                "axes": {
                    "X": {"name": "X", "ip": "192.168.0.193"},
                    "Y": {"name": "Y", "ip": "192.168.0.32"},
                },
                "axis_order": ["X", "Y"],
                "concurrent_axes": None,
            }
        },
    },
}

_FPOSBAPI_CONFIG = {
    "spec_version": "4.0",
    "system_config": {"metadata": {}},
    "component_config": {
        "metadata": {},
        "components": {
            "gantry_1": {
                "component_spec_version": "3.0",
                "component_class": "gantry",
                "backend": "fposbapi",
                "interface": {"type": "tcp/ip", "ip": "192.168.10.25", "port": 1234},
                "axes": {
                    "X": {"name": "X", "index": 1},
                    "Y": {"name": "Y", "index": 2},
                    "Z": {"name": "Z", "index": 3},
                },
                "axis_order": ["X", "Y", "Z"],
                "concurrent_axes": None,
            }
        },
    },
}


@pytest.fixture()
def patched_edcon_axis(mocker):
    """Return a patched axis factory and the mock axes it creates."""
    axes: dict[str, MagicMock] = {}
    mock_cls = mocker.patch("applied_motion.gantry_factory.LinearAxis", autospec=True)

    def create_axis(name, ip, run_referencing=True, min_position=None, max_position=None, **_kwargs):
        axis = MagicMock(spec=LinearAxis)
        axis.name = name
        axis.ip = ip
        axes[name] = axis
        return axis

    mock_cls.side_effect = create_axis
    return mock_cls, axes


@pytest.fixture()
def patched_fposbapi_client(mocker):
    """Return a patched FPosBAPI client factory and its shared client."""
    mock_cls = mocker.patch("applied_motion.gantry_factory.FPosBAPIClient", autospec=True)
    client = MagicMock(spec=FPosBAPIClient)
    client.ip = "192.168.10.25"
    client.port = 1234
    client.send_command.return_value = ["1, ENABLE, 0, NULL, SUCCESS"]
    mock_cls.return_value = client
    return mock_cls, client


def test_constructor_uses_configurator_loaded_superset(patched_fposbapi_client):
    mock_cls, _ = patched_fposbapi_client
    source = load_consolidated_config()
    selected = source["component_config"]["components"]["gantry_1"]

    gantry = Gantry(config=source, name="gantry_1")

    assert isinstance(gantry, Gantry)
    assert set(gantry.axes) == set(selected["axes"])
    mock_cls.assert_called_once_with(
        ip=selected["interface"]["ip"],
        port=selected["interface"]["port"],
    )
    gantry.close()


def test_modbus_constructor_builds_all_axes_and_defaults_referencing(patched_edcon_axis):
    mock_cls, _ = patched_edcon_axis

    gantry = Gantry(config=_MODBUS_CONFIG)

    assert list(gantry.axes) == ["X", "Y"]
    assert gantry.supports_teach() is False
    assert mock_cls.call_count == 2
    assert all(call.kwargs["run_referencing"] is True for call in mock_cls.call_args_list)
    gantry.close()


def test_fposbapi_constructor_builds_shared_axis_proxies(patched_fposbapi_client):
    mock_cls, client = patched_fposbapi_client

    gantry = Gantry(config=_FPOSBAPI_CONFIG)

    assert set(gantry.axes) == {"X", "Y", "Z"}
    assert all(isinstance(axis, FPosBAxis) for axis in gantry.axes.values())
    assert all(axis._client is client for axis in gantry.axes.values())
    assert gantry.supports_teach() is True
    mock_cls.assert_called_once_with(ip="192.168.10.25", port=1234)
    client.send_command.assert_called_once_with("ENABLE")
    gantry.close()


def test_constructor_selects_requested_component_and_concurrency(patched_edcon_axis):
    config = copy.deepcopy(_MODBUS_CONFIG)
    config["component_config"]["components"]["gantry_2"] = {
        "component_spec_version": "3.0",
        "component_class": "gantry",
        "backend": "modbus",
        "axes": {"Y": {"name": "Y", "ip": "192.168.0.201"}},
        "concurrent_axes": ["Y"],
    }

    gantry = Gantry(config=config, name="gantry_2")

    assert list(gantry.axes) == ["Y"]
    assert gantry.concurrent_axes == {"Y": gantry.axes["Y"]}
    gantry.close()


def test_partial_axis_order_preserves_inventory_and_controls_modbus_homing(patched_edcon_axis):
    _, axes = patched_edcon_axis
    config = copy.deepcopy(_MODBUS_CONFIG)
    component = config["component_config"]["components"]["gantry_1"]
    component["axis_order"] = ["Y"]

    gantry = Gantry(config=config)
    home_order = []
    axes["X"].home.side_effect = lambda: home_order.append("X")
    axes["Y"].home.side_effect = lambda: home_order.append("Y")

    gantry.home()

    assert set(gantry.axes) == {"X", "Y"}
    assert home_order == ["Y", "X"]
    gantry.close()


def test_modbus_home_force_false_keeps_axis_order_and_passes_force(patched_edcon_axis):
    _, axes = patched_edcon_axis
    config = copy.deepcopy(_MODBUS_CONFIG)
    config["component_config"]["components"]["gantry_1"]["axis_order"] = ["Y"]

    gantry = Gantry(config=config)
    home_calls = []
    axes["X"].home.side_effect = lambda **kw: home_calls.append(("X", kw))
    axes["Y"].home.side_effect = lambda **kw: home_calls.append(("Y", kw))

    gantry.home(rehome_if_referenced=False)

    assert home_calls == [("Y", {"rehome_if_referenced": False}), ("X", {"rehome_if_referenced": False})]
    gantry.close()


def test_axis_order_is_optional_for_both_backends(patched_edcon_axis, patched_fposbapi_client):
    modbus_config = copy.deepcopy(_MODBUS_CONFIG)
    modbus_config["component_config"]["components"]["gantry_1"].pop("axis_order")
    modbus_gantry = Gantry(config=modbus_config)

    fposbapi_config = copy.deepcopy(_FPOSBAPI_CONFIG)
    fposbapi_config["component_config"]["components"]["gantry_1"].pop("axis_order")
    fposbapi_gantry = Gantry(config=fposbapi_config)

    assert set(modbus_gantry.axes) == {"X", "Y"}
    assert set(fposbapi_gantry.axes) == {"X", "Y", "Z"}
    modbus_gantry.close()
    fposbapi_gantry.close()


def test_fposbapi_home_sends_one_coordinated_command(patched_fposbapi_client):
    _, client = patched_fposbapi_client
    gantry = Gantry(config=_FPOSBAPI_CONFIG)

    gantry.home()

    assert [call.args for call in client.send_command.call_args_list].count(("HOME",)) == 1
    client.is_homed.assert_not_called()
    gantry.close()


def test_fposbapi_home_force_false_skips_home_when_gantry_is_homed(patched_fposbapi_client):
    _, client = patched_fposbapi_client
    client.is_homed.return_value = True
    gantry = Gantry(config=_FPOSBAPI_CONFIG)

    gantry.home(rehome_if_referenced=False)

    client.is_homed.assert_called_once_with()
    assert [call.args for call in client.send_command.call_args_list].count(("HOME",)) == 0
    gantry.close()


def test_fposbapi_home_force_false_sends_one_home_when_gantry_is_not_homed(patched_fposbapi_client):
    _, client = patched_fposbapi_client
    client.is_homed.return_value = False
    gantry = Gantry(config=_FPOSBAPI_CONFIG)

    gantry.home(rehome_if_referenced=False)

    client.is_homed.assert_called_once_with()
    assert [call.args for call in client.send_command.call_args_list].count(("HOME",)) == 1
    gantry.close()


def test_fposbapi_home_force_false_does_not_home_when_status_query_fails(patched_fposbapi_client):
    _, client = patched_fposbapi_client
    client.is_homed.side_effect = RuntimeError("homed state unavailable")
    gantry = Gantry(config=_FPOSBAPI_CONFIG)

    with pytest.raises(RuntimeError, match="homed state unavailable"):
        gantry.home(rehome_if_referenced=False)

    assert [call.args for call in client.send_command.call_args_list].count(("HOME",)) == 0
    gantry.close()


def test_run_referencing_override_is_applied_by_backend(patched_edcon_axis, patched_fposbapi_client):
    mock_axis_factory, _ = patched_edcon_axis
    modbus_gantry = Gantry(config=_MODBUS_CONFIG, run_referencing=False)
    assert all(call.kwargs["run_referencing"] is False for call in mock_axis_factory.call_args_list)

    _, client = patched_fposbapi_client
    fposbapi_gantry = Gantry(config=_FPOSBAPI_CONFIG, run_referencing=True)
    home_calls = [call for call in client.send_command.call_args_list if call.args == ("HOME",)]

    assert len(home_calls) == 1
    modbus_gantry.close()
    fposbapi_gantry.close()


def test_constructor_accepts_json_file_path(tmp_path, patched_edcon_axis):
    config_path = tmp_path / "gantry.json"
    config_path.write_text(json.dumps(_MODBUS_CONFIG), encoding="utf-8")

    gantry = Gantry(config=config_path)

    assert set(gantry.axes) == {"X", "Y"}
    gantry.close()


@pytest.mark.parametrize("backend", ["can_bus", "opc_ua"])
def test_unsupported_backend_is_rejected_before_axis_construction(backend, patched_edcon_axis):
    mock_cls, _ = patched_edcon_axis
    config = copy.deepcopy(_MODBUS_CONFIG)
    config["component_config"]["components"]["gantry_1"]["backend"] = backend

    with pytest.raises(ValueError, match=backend):
        Gantry(config=config)

    mock_cls.assert_not_called()


def test_provider_rejects_unsupported_root_and_component_versions(patched_edcon_axis):
    root_version = copy.deepcopy(_MODBUS_CONFIG)
    root_version["spec_version"] = "3.0"
    with pytest.raises(ValueError, match="Unsupported spec_version"):
        Gantry(config=root_version)

    component_version = copy.deepcopy(_MODBUS_CONFIG)
    component_version["component_config"]["components"]["gantry_1"].pop("component_spec_version")
    with pytest.raises(ValidationError, match="Unsupported schema version"):
        Gantry(config=component_version)


def test_provider_rejects_invalid_axis_data_and_references(patched_edcon_axis):
    missing_ip = copy.deepcopy(_MODBUS_CONFIG)
    missing_ip["component_config"]["components"]["gantry_1"]["axes"]["X"].pop("ip")
    with pytest.raises(ValueError, match="Modbus axis 'X' must define string field 'ip'"):
        Gantry(config=missing_ip)

    unknown_order = copy.deepcopy(_MODBUS_CONFIG)
    unknown_order["component_config"]["components"]["gantry_1"]["axis_order"] = ["Z"]
    with pytest.raises(ValueError, match="axis_order references unknown axes"):
        Gantry(config=unknown_order)


def test_modbus_axis_target_window_is_passed_to_the_axis(patched_edcon_axis):
    mock_cls, _ = patched_edcon_axis
    config = copy.deepcopy(_MODBUS_CONFIG)
    config["component_config"]["components"]["gantry_1"]["axes"]["X"]["target_window_m"] = 5e-5

    gantry = Gantry(config=config)

    windows = {c.kwargs["name"]: c.kwargs["target_window_m"] for c in mock_cls.call_args_list}
    assert windows == {"X": 5e-5, "Y": None}
    gantry.close()


@pytest.mark.parametrize("bad", [0, -5e-5, "5e-5", True])
def test_provider_rejects_invalid_target_window(patched_edcon_axis, bad):
    mock_cls, _ = patched_edcon_axis
    config = copy.deepcopy(_MODBUS_CONFIG)
    config["component_config"]["components"]["gantry_1"]["axes"]["X"]["target_window_m"] = bad

    with pytest.raises(ValueError, match="target_window_m"):
        Gantry(config=config)
    mock_cls.assert_not_called()


def test_provider_rejects_target_window_on_rotary_axis(patched_edcon_axis):
    mock_cls, _ = patched_edcon_axis
    config = copy.deepcopy(_MODBUS_CONFIG)
    config["component_config"]["components"]["gantry_1"]["axes"]["X"].update(type="rotary", target_window_m=5e-5)

    with pytest.raises(ValueError, match="'target_window_m' is only supported on linear axes"):
        Gantry(config=config)
    mock_cls.assert_not_called()


def test_fposbapi_provider_rejects_invalid_interface_and_axis_data(patched_fposbapi_client):
    missing_interface_ip = copy.deepcopy(_FPOSBAPI_CONFIG)
    missing_interface_ip["component_config"]["components"]["gantry_1"]["interface"].pop("ip")
    with pytest.raises(ValueError, match="FPosBAPI interface must define string field 'ip'"):
        Gantry(config=missing_interface_ip)

    missing_axis_index = copy.deepcopy(_FPOSBAPI_CONFIG)
    missing_axis_index["component_config"]["components"]["gantry_1"]["axes"]["Z"].pop("index")
    with pytest.raises(ValueError, match="FPosBAPI axis 'Z' must define int field 'index'"):
        Gantry(config=missing_axis_index)


def test_partial_modbus_build_failure_closes_created_axes(mocker):
    axis_x = MagicMock(spec=LinearAxis)
    mocker.patch(
        "applied_motion.gantry_factory.LinearAxis",
        autospec=True,
        side_effect=[axis_x, RuntimeError("Y connection failed")],
    )

    with pytest.raises(BuilderError, match="Builder failed"):
        Gantry(config=_MODBUS_CONFIG)

    axis_x.close.assert_called_once_with()


def test_configurator_loaded_runtime_can_be_shared_between_gantries(mocker):
    axes = [MagicMock(spec=LinearAxis) for _ in range(3)]
    mocker.patch("applied_motion.gantry_factory.LinearAxis", autospec=True, side_effect=axes)
    first = Gantry(config=_MODBUS_CONFIG)
    second_config = {
        "spec_version": "4.0",
        "components": {
            "gantry_2": {
                "component_class": "gantry",
                "component_spec_version": "3.0",
                "backend": "modbus",
                "axes": {"Y": {"name": "Y", "ip": "192.168.0.201"}},
            }
        },
    }

    joined = Gantry(config=second_config, name="gantry_2", registry=first.registry)

    assert joined.registry is first.registry
    assert joined._registry_owner is False
    joined.close()
    assert first.registry.closed is False
    first.close()
    assert first.registry.closed is True
    for axis in axes:
        axis.close.assert_called_once_with()


def test_injected_axes_are_closed_only_when_explicitly_owned():
    axis = MagicMock(spec=EdconAxis)
    unowned = Gantry(axes={"X": axis}, _backend=ModbusGantryBackend())

    unowned.close()
    axis.close.assert_not_called()

    owned = Gantry(axes={"X": axis}, _backend=ModbusGantryBackend(owned_axes=(axis,)))
    owned.close()
    axis.close.assert_called_once_with()


def test_constructor_rejects_config_with_manual_axes():
    axis = object.__new__(EdconAxis)
    axis.name = "X"
    with pytest.raises(ValueError, match="either config or axes"):
        Gantry(axes={"X": axis}, config=_MODBUS_CONFIG)


def test_manual_constructor_requires_axes():
    with pytest.raises(ValueError, match="axes must be provided"):
        Gantry()