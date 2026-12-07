# Getting Started

`festo-dev-applied-motion` gives you one Python API (`Gantry`) across both supported backend types:

| Backend | Hardware | Transport |
|---|---|---|
| **Modbus / festo-edcon** (`LinearAxis`, `RotaryAxis`) | CMMT / CMMT-ST drives | Modbus TCP per axis |
| **FPosBAPI** (`FPosBAxis`) | CECC-X PLC with CoDeSys FPosBAPI server | Shared TCP ASCII protocol |

Use this page for the quickest path to a running configuration, then jump into the backend-specific guide.

!!! warning "Live controller I/O and motion"
    Constructing a configured gantry connects to its controller. Edcon
    construction opens Modbus connections, configures drives, and enables the
    power stage; FPosBAPI construction connects and sends `ENABLE`. The
    addresses, axis indexes, and motion values below are illustrative, not
    commissioned settings. Confirm the deployed controller configuration and
    commissioning prerequisites before connecting or operating hardware.

---

## Hardware requirements (FPosBAPI)

- **CECC-X PLC** with the FPosBAPI CoDeSys application deployed and running.
- The PLC listens on **TCP port 1234** by default.
- The controlling PC must be on the same Ethernet subnet as the PLC.

---

## Installation

### From a package registry

```bash
uv add festo-dev-applied-motion
```

### From the Git repository

```bash
uv pip install git+https://github.com/Festo-se/festo-dev-applied-motion.git
```

### Editable install from source

```bash
git clone https://github.com/Festo-se/festo-dev-applied-motion.git
cd festo-dev-applied-motion
uv pip install -e .
```

---

## Quick start

Construct a gantry directly from a JSON configuration dict (or path to a JSON file) describing your hardware. Registration and runtime setup happen internally; no configurator or registration imports are needed:

```python
from collections import deque
from applied_motion import Gantry

with Gantry(config="my-gantry-config.json", name="gantry_1") as gantry:
    # Home all axes before commanding motion
    gantry.home()

    # Move the X axis to 150 mm at 80 mm/s
    gantry.move_to(deque([{"X": {"position": 150.0, "velocity": 80.0}}]))

    # Read back all axis positions
    print(gantry.get_location())
    # → {'X': 150.0, 'Y': 0.0, 'Z': 0.0}
```

See [FPosBAPI Examples](../examples/fposbapi.md) for complete examples.

---

## Quick start (Modbus / festo-edcon)

For direct-drive setups, configure each axis with `name` and `ip`, and set backend to `"modbus"`.

> **Critical prerequisite (Edcon / Modbus):**
> Each physical axis must be commissioned in **Festo Automation Suite** first (network settings, drive readiness, and motion commissioning).
> Network reachability alone does not establish that a drive is commissioned or ready for the intended application.

```json title="my-modbus-gantry-config.json"
{
    "spec_version": "4.0",
    "component_config": {
        "metadata": {},
        "components": {
            "gantry_1": {
                "component_class": "gantry",
                "component_spec_version": "3.0",
                "backend": "modbus",
                "axes": {
                    "X": {"name": "X", "ip": "192.168.0.100"},
                    "Y": {"name": "Y", "ip": "192.168.0.101"},
                    "Z": {"name": "Z", "ip": "192.168.0.102"}
                },
                "concurrent_axes": ["X", "Y"]
            }
        }
    }
}
```

```python
from collections import deque
from pathlib import Path

from applied_motion import Gantry

with Gantry(config=Path("my-modbus-gantry-config.json"), name="gantry_1") as gantry:
    gantry.home()
    gantry.move_to(deque([{"X": {"position": 120.0, "velocity": 60.0}}]))
    print(gantry.get_location())
```

See [festo-edcon Examples](../examples/edcon.md) for linear-drive patterns.

### RotaryAxis configuration

For rotary drives, select `"type": "rotary"`. The public motion units are
degrees and degrees/second. This complete config leaves referencing disabled
at startup; call `gantry.home()` only after confirming homing is safe for the
mechanism.

```json title="my-rotary-gantry-config.json"
{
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
                    "R": {
                        "name": "R",
                        "ip": "192.168.0.110",
                        "type": "rotary",
                        "run_referencing": false
                    }
                },
                "axis_order": ["R"],
                "concurrent_axes": null
            }
        }
    }
}
```

After replacing the example IP with your commissioned drive address, load the
config and command a relative move in degrees:

```python
from collections import deque
from pathlib import Path

from applied_motion import Gantry

with Gantry(config=Path("my-rotary-gantry-config.json"), name="gantry_1") as gantry:
    gantry.home()
    gantry.move_to(deque([
        {"R": {"position": 10.0, "velocity": 5.0, "position_type": "relative"}},
    ]))
    print(gantry.get_location())
```

See the [RotaryAxis guide](../user-guide/rotary-axis.md) and
[examples](../examples/rotary-axis.md) for more details.

---

## Configuration file format

A minimal three-axis FPosBAPI config looks like this:

```json title="my-gantry-config.json"
{
    "spec_version": "4.0",
    "component_config": {
        "metadata": {},
        "components": {
            "gantry_1": {
                "component_class": "gantry",
                "component_spec_version": "3.0",
                "backend": "fposbapi",
                "interface": {
                    "type": "tcp/ip",
                    "ip": "192.168.10.25",
                    "port": 1234
                },
                "axes": {
                    "X": {"name": "X", "index": 1},
                    "Y": {"name": "Y", "index": 2},
                    "Z": {"name": "Z", "index": 3}
                },
                "concurrent_axes": null
            }
        }
    }
}
```

Replace the illustrative address with the commissioned CECC-X PLC address. The `index` values must match the axis numbering configured in the deployed CoDeSys program; the example values do not define a universal axis-to-index mapping.

---

## `component_config` fields that matter most

For production-style config files, `Gantry(config=..., name=...)` reads under:

- `component_config.components.<gantry_name>`

Most startup issues come from a small set of fields. Validate these first.

### 1) Gantry identity and backend selection

Inside `component_config.components`, choose one gantry object (usually `gantry_1`) with:

- `backend`: must be `"modbus"` or `"fposbapi"`
- `axes`: per-axis map (shape depends on backend)
- Optional motion fields: `axis_order`, `concurrent_axes`

Example:

```json
"component_config": {
    "components": {
        "gantry_1": {
            "backend": "fposbapi",
            "axes": {
                "X": {"name": "X", "index": 1},
                "Y": {"name": "Y", "index": 2},
                "Z": {"name": "Z", "index": 3}
            },
            "concurrent_axes": null
        }
    }
}
```

### 2) `interface` (FPosBAPI only)

For `backend: "fposbapi"`, `interface` identifies CECC-X endpoint:

- `interface.type`: use `"tcp/ip"`
- `interface.ip`: CECC-X PLC IPv4 address
- `interface.port`: FPosBAPI server port (typically `1234`)

How to identify values on your system:

- `ip`: read PLC Ethernet IP from your PLC engineering/deployment setup.
- `port`: use configured FPosBAPI server port in CoDeSys project/runtime (default `1234` if unchanged).

### 3) `axes` mapping

#### For FPosBAPI

Each axis entry requires:

- `name`: logical axis label used in Python movement dicts (for example `"X"`)
- `index`: 1-based PLC axis index used by FPosBAPI program

Example:

```json
"axes": {
    "X": {"name": "X", "index": 1},
    "Y": {"name": "Y", "index": 2},
    "Z": {"name": "Z", "index": 3}
}
```

How to identify `index` values:

- Open CoDeSys project for CECC-X.
- Check axis numbering used by FPosBAPI server logic.
- Copy that exact numbering into config. Do not assume physical wiring order equals PLC index order.

#### For Modbus / Edcon

Each axis entry requires:

- `name`: logical axis label used in Python movement dicts
- `ip`: drive IP for that axis

Example:

```json
"axes": {
    "X": {"name": "X", "ip": "192.168.0.100"},
    "Y": {"name": "Y", "ip": "192.168.0.101"},
    "Z": {"name": "Z", "ip": "192.168.0.102"}
}
```

How to identify `ip` values:

- Read each drive IP from Festo Automation Suite after commissioning.
- Confirm host machine can reach each drive IP on same subnet.

> **Commissioning reminder (must-do):**
> Edcon axis communication assumes drives were fully commissioned in **Festo Automation Suite**.
> Confirm the drive commissioning and configured endpoint before connecting; a successful network ping is not a commissioning check.

### 4) Optional motion ordering and `concurrent_axes`

- `axis_order`: optional preferred order for per-axis homing. It never defines
    which axes exist; every entry in `axes` is validated and constructed.
    Unlisted axes follow `axes` mapping order. `move_to()` uses the order of its
    movement deque instead.
- `concurrent_axes`: optional list of axis names defined to run in same movement batch when `concurrent=False`.
    - Use `null` to disable backend-driven grouping.

Example:

```json
"concurrent_axes": ["X", "Y"]
```

### 5) Build your own config from plant data

Use this process to fill values safely:

1. Pick backend (`"modbus"` direct-drive or `"fposbapi"` CECC-X PLC).
2. Create axis inventory table from real hardware:
     - logical name (`X`, `Y`, `Z`...)
    - commissioned device IP (Modbus) or the axis index from the deployed PLC program (FPosBAPI)
3. Enter `axes` from that table.
4. Add `axis_order` only when a preferred per-axis homing sequence is needed.
5. Add `concurrent_axes` only for axis pairs validated as safe to run together.

Practical inventory example:

- Physical drives in cabinet:
    - CMMT-X at `192.168.0.100`
    - CMMT-Y at `192.168.0.101`
    - CMMT-Z at `192.168.0.102`
- Resulting Modbus `axes` map:
    - `X` uses `192.168.0.100`
    - `Y` uses `192.168.0.101`
    - `Z` uses `192.168.0.102`

For FPosBAPI, equivalent mapping comes from CoDeSys axis index assignment rather than per-axis drive IPs.

---

## Next steps

- **[FPosBAPI User Guide](../user-guide/fposbapi.md)** — protocol and PLC-backed architecture details.
- **[festo-edcon User Guide](../user-guide/edcon.md)** — direct-drive architecture and motion behavior.
- **[FPosBAPI Examples](../examples/fposbapi.md)** — copy-paste oriented FPosBAPI workflows.
- **[festo-edcon Examples](../examples/edcon.md)** — copy-paste oriented Modbus/festo-edcon workflows.
- **API Reference** — auto-generated class/method reference (shown in docs navigation after build).
