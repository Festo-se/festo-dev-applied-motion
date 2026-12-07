# festo-edcon / Modbus Backend

The festo-edcon backend connects Python directly to each Festo drive using Modbus TCP.
Each logical axis is represented by an [`EdconAxis`][applied_motion.EdconAxis], and the gantry coordinates those axis objects through [`Gantry`][applied_motion.Gantry].

!!! warning "Live motion"
    Construction opens Modbus connections, configures drives, and enables the
    power stage; homing and movement commands operate real drives. Addresses
    and motion values below are illustrative, not commissioned settings.
    Verify commissioning, motion limits, target positions, and machine
    clearance before connecting or operating a system.

---

## Architecture

```text
┌───────────────────────────────────────┐
│                 Gantry                │
│  axes: {X: EdconAxis, Y: EdconAxis…}  │
│  _backend: ModbusGantryBackend        │
│                                       │
│   ┌──────────┐   ┌──────────┐         │
│   │EdconAxis │   │EdconAxis │  ...    │
│   │ name="X" │   │ name="Y" │         │
│   │ ip=.100  │   │ ip=.101  │         │
│   └────┬─────┘   └────┬─────┘         │
└────────┼──────────────┼───────────────┘
         │              │
     Modbus TCP     Modbus TCP
         │              │
      CMMT-X         CMMT-Y
```

Unlike FPosBAPI, there is no shared PLC socket. Each axis owns its own transport.

---

## Axis Construction

You can construct axes directly:

```python
from applied_motion import EdconAxis

x_axis = EdconAxis(name="X", ip="192.168.0.100")
y_axis = EdconAxis(name="Y", ip="192.168.0.101")
```

Or, create through config:

```python
from pathlib import Path
from applied_motion import Gantry

with Gantry(config=Path("modbus-gantry-config.json"), name="gantry_1") as gantry:
    gantry.home()
```

---

## Config Shape (Modbus component fragment)

This abbreviated fragment is not a complete managed configuration document.
The addresses are illustrative; replace them only with commissioned values.

```json
{
    "backend": "modbus",
    "axes": {
        "X": {"name": "X", "ip": "192.168.0.100"},
        "Y": {"name": "Y", "ip": "192.168.0.101"},
        "Z": {"name": "Z", "ip": "192.168.0.102"}
    },
    "concurrent_axes": ["X", "Y"]
}
```

Supported fields:

| Key | Required | Description |
|---|---|---|
| `backend` | No* | Defaults to `"modbus"` when omitted. |
| `axes` | Yes | Axis map with `name` + `ip` per axis. |
| `min_position` | No | Per-axis optional lower cap in mm; the effective lower bound remains inside the drive-reported software limit. |
| `max_position` | No | Per-axis optional upper cap in mm; the effective upper bound remains inside the drive-reported software limit. |
| `axis_order` | No | Optional preferred Modbus homing order. It never limits configured axes; unlisted axes follow `axes` mapping order. `move_to()` follows the caller's movement deque. |
| `concurrent_axes` | No | Optional subset of axis names that may be batched together. |

\*Omitting `backend` still selects Modbus.

---

## Motion Behavior

### `home()`

For Modbus backend, `Gantry.home()` calls `home()` on each axis sequentially.

### `move_to(movements, timeout=None, concurrent=False)`

- `concurrent=True` dispatches all valid moves in one parallel batch.
- `concurrent=False` (default) still uses `concurrent_axes` grouping when configured.

Each movement is a single-axis dict:

```python
{"X": {"position": 120.0, "velocity": 60.0}}
```

All user-facing position values are in **mm**.

### Software-limit clipping

On construction, `EdconAxis` reads the drive's software limits. Optional
`min_position` and `max_position` values in an axis config can narrow those
limits; they do not expand beyond the drive-reported bounds. The effective
public limits are set 1 mm inside the more restrictive bounds. `move()` clamps
an absolute target, or the resulting absolute target of a relative move, to
these effective limits before dispatching it to the drive. An out-of-range
request can therefore move the axis to a limit; this behavior is not a safety
interlock and does not replace commissioning or clearance checks.

---

## Status and Diagnostics

Use `get_status()` for per-axis health plus summary booleans:

```python
status = gantry.get_status()
print(status["summary"]["healthy"])
print(status["axes"]["X"])
```

For Modbus backend, `controller` fields in status are `None` (no shared PLC controller API).

---

## Live controller checks and move results

Configured construction opens and enables each drive; it also references axes
by default unless `run_referencing=False` is supplied. Disabling referencing
does not disable connection setup or the power stage. This read-only example
checks the effective bounds and current position from a real configured axis:

```python
from pathlib import Path

from applied_motion import Gantry

with Gantry(config=Path("modbus-gantry-config.json"), name="gantry_1", run_referencing=False) as gantry:
    axis = gantry.axes["X"]
    print(f"Effective limits: {axis.min_position} to {axis.max_position} mm")
    print(f"Current position: {axis.get_current_axis_position()} mm")
```

`EdconAxis.move()` returns `False` when the drive reports an unsuccessful motion
task. `Gantry.move_to()` logs that nonzero result; it does not establish the
physical axis state or apply a retry policy.

