# Festo Applied Motion

`festo-dev-applied-motion` is a Python library for controlling Festo electrically driven motion components through a common gantry API.

It supports:

| Backend | Hardware | Transport |
| --- | --- | --- |
| **Modbus / `festo-edcon`** | CMMT and CMMT-ST drives | Modbus TCP per axis |
| **FPosBAPI** | CECC-X PLC running the FPosBAPI CoDeSys server | Shared TCP connection |

> [!WARNING]
> This library can command real mechanical motion. Commission and test the hardware first, keep the machine clear, and verify that every target position and velocity is safe before running an example.
> Construction can perform controller I/O before any explicit move: Edcon construction opens Modbus connections, configures drives, and enables the power stage; FPosBAPI construction connects and sends `ENABLE`. `is_ready_for_motion()` reports axis state only; it is not a safety interlock, and `move_to()` does not use it to block commands.

## Installation

Install from a package registry:

```bash
uv add festo-dev-applied-motion
```

Install the current repository in editable mode:

```bash
git clone https://github.com/Festo-se/festo-dev-applied-motion.git
cd festo-dev-applied-motion
uv pip install -e .
```

For the optional commissioning CLI, install the `cli` extra:

```bash
uv add "festo-dev-applied-motion[cli]"
```

## Quick start

Create a JSON configuration for the gantry, then construct it with `Gantry(config=...)`:

```python
from collections import deque

from applied_motion import Gantry

with Gantry(config="gantry.json", name="gantry_1") as gantry:
    gantry.home()
    gantry.move_to(
        deque([
            {"X": {"position": 150.0, "velocity": 80.0}},
        ])
    )
    print(gantry.get_location())
```

Positions are measured in **millimetres (mm)** and velocities in **millimetres per second (mm/s)**.

## Configuration

`Gantry(config=..., name=...)` accepts a configuration dictionary or a path to a JSON file. The constructor establishes the shared runtime internally and exposes it as `gantry.registry`; ordinary config-based use does not require callers to compose provider registrations. The repository includes [`gantry.json`](gantry.json) as a component-level reference for both backend styles.

For a coordinated system, load the Configurator-owned consolidated document
and pass the selected gantry component to the public constructor:

```python
from applied_motion import Gantry
from configurator import load_consolidated_config

config = load_consolidated_config()
with Gantry(config=config, name="gantry_1") as gantry:
    # Use the configured gantry here.
    ...
```

The consolidated document uses root `spec_version` `4.0`; gantry components
declare owner-managed `component_spec_version` `3.0`. `load_consolidated_config()`
loads the document, while the gantry provider validates the selected component
when it is constructed. This does not validate every component in the full
document. Use `gantry.json` for an explicitly selected component-level example;
do not treat its connection values as commissioned hardware settings.

`axes` is the complete axis inventory; `axis_order` is optional and only sets
preferred Modbus homing order. Any axes not listed there are still validated,
constructed, and homed afterward. `move_to()` follows the caller's movement
deque order.

> [!IMPORTANT]
> Modbus drives must be commissioned in Festo Automation Suite before motion commands are issued. FPosBAPI axis indices must match the numbering in the CECC-X CoDeSys application.

## Core API

`Gantry` provides a backend-independent interface for common operations:

- `home()` — home all axes.
- `move_to(movements, timeout=None, concurrent=False)` — execute queued single-axis moves sequentially or concurrently.
- `get_location()` — read the current position of every axis.
- `get_status()` — return per-axis state, aggregate health, and controller diagnostics where available.
- `is_stopped()` and `is_ready_for_motion()` — query aggregate axis state.
- `supports_teach()`, `teach_pos()`, and `teach_tray()` — use PLC teaching operations when supported by FPosBAPI.
- `list_commands()` — list available backend commands.

Movement entries are single-axis dictionaries. Set `position_type` to `"relative"` for relative motion; absolute motion is the default:

```python
from collections import deque

movements = deque(
	[
		{"X": {"position": 120.0, "velocity": 60.0}},
		{"Y": {"position": 10.0, "velocity": 30.0, "position_type": "relative"}},
	]
)
gantry.move_to(movements)
```

## Commissioning CLI

The optional CLI provides an interactive motion shell and one-shot commands:

```bash
applied-motion --config gantry.json status
applied-motion --config gantry.json where
applied-motion --config gantry.json home
applied-motion --config gantry.json jog X + 5
applied-motion --config gantry.json shell
```

Use `--help` for command-specific options. The `teach-pos` and `teach-tray` commands are available for FPosBAPI configurations.

## Examples and documentation

- [Getting started](docs/getting-started/index.md)
- [FPosBAPI user guide](docs/user-guide/fposbapi.md)
- [Modbus / `festo-edcon` user guide](docs/user-guide/edcon.md)
- [CLI reference](docs/user-guide/cli.md)
- [FPosBAPI examples](docs/examples/fposbapi.md)
- [Modbus / `festo-edcon` examples](docs/examples/edcon.md)
- [`examples/` directory](examples/)

## Development

Install development dependencies and run the test suite:

```bash
uv sync
uv run pytest
```

Hardware-dependent tests are marked with `hardware` and can be excluded with `-m "not hardware"`.
