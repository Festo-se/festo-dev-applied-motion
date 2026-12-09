# festo-edcon / Modbus Backend

The festo-edcon backend connects Python directly to each Festo drive using Modbus TCP.
Use [`LinearAxis`][applied_motion.backends.linear_axis.LinearAxis] for linear
drives and [`RotaryAxis`][applied_motion.backends.rotary_axis.RotaryAxis] for
rotary drives. [`EdconAxis`][applied_motion.backends.edcon_axis.EdconAxis] is
the original linear implementation and remains supported for existing code;
new applications should use `LinearAxis` instead. The gantry coordinates
these axis objects through [`Gantry`][applied_motion.applied_motion.Gantry].

!!! warning "Live motion"
    Construction opens Modbus connections, configures drives, and enables the
    power stage; homing and movement commands operate real drives. Addresses
    and motion values below are illustrative, not commissioned settings.
    Verify commissioning, motion limits, target positions, and machine
    clearance before connecting or operating a system.
---

## Architecture

```text
┌────────────────────────────────────────────────────────────────────────┐
│                                  Gantry                                │
│ axes: {X: LinearAxis, Y: LinearAxis, R: RotaryAxis}                    │
│ _backend: ModbusGantryBackend                                          │
│                                                                        │
│ ┌────────────┐  ┌────────────┐  ┌────────────┐                         │
│ │ LinearAxis │  │ LinearAxis │  │ RotaryAxis │                         │
│ │  name="X"  │  │  name="Y"  │  │  name="R"  │                         │
│ │  ip=.100   │  │  ip=.101   │  │  ip=.110   │                         │
│ └──────┬─────┘  └──────┬─────┘  └──────┬─────┘                         │
└────────┼────────────────┼────────────────┼────────────────────────────┘
         │                │                │
     Modbus TCP       Modbus TCP       Modbus TCP
         │                │                │
      CMMT-X           CMMT-Y           CMMT-R
```

Unlike FPosBAPI, there is no shared PLC socket. Each axis owns its own transport.

---

## Axis Construction

For new linear axes, construct `LinearAxis` directly. Use `RotaryAxis` for a
rotary drive; their public units differ:

```python
from applied_motion.backends.linear_axis import LinearAxis
from applied_motion.backends.rotary_axis import RotaryAxis

x_axis = LinearAxis(name="X", ip="192.168.0.100")  # mm, mm/s
rotary_axis = RotaryAxis(name="R", ip="192.168.0.110")  # degrees, degrees/s
```

`EdconAxis` remains available for backwards compatibility, but is not the
recommended class for new linear code. Config-created Modbus axes default to
`LinearAxis`; set `type` to `"rotary"` to create a `RotaryAxis`.

Or, create a gantry through config:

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
        "R": {"name": "R", "ip": "192.168.0.110", "type": "rotary"}
    },
    "concurrent_axes": ["X", "Y"]
}
```

Supported fields:

| Key | Required | Description |
|---|---|---|
| `backend` | No* | Defaults to `"modbus"` when omitted. |
| `axes` | Yes | Axis map with `name` + `ip` per axis. Optional `type` is `"linear"` (default) or `"rotary"`. |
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

Linear-axis positions/velocities use **mm**/**mm/s**. Rotary-axis
positions/velocities use **degrees**/**degrees/s**. See the
[RotaryAxis guide](rotary-axis.md) for its conversion and usage details.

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

