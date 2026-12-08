# festo-edcon / Modbus Examples

Copy-paste oriented examples for direct-drive setups using `LinearAxis` or
`RotaryAxis` with `Gantry`. `EdconAxis` remains available for existing code,
but new linear-axis examples should use `LinearAxis`.

!!! warning "Live motion"
    Construction opens Modbus connections, configures drives, and enables the
    power stage; examples can also home drives and move real axes. Treat all
    addresses and motion values as illustrative, not commissioned settings.
    Verify commissioning, limits, target positions, and machine-clearance
    requirements before connecting or operating hardware.

---

## 1. Build from configuration

```python title="connect_config.py" linenums="1"
from pathlib import Path

from applied_motion import Gantry

with Gantry(config=Path("modbus-gantry-config.json"), name="gantry_1") as gantry:
    print(repr(gantry))
```

The constructor establishes `gantry.registry` internally. Config-based use does
not require importing a configurator or assembling registrations.

Config example:

```json title="modbus-gantry-config.json"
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

---

## 2. Construct manually (without config)

```python title="connect_manual.py" linenums="1"
from applied_motion.backends.linear_axis import LinearAxis
from applied_motion.applied_motion import Gantry

x = LinearAxis(name="X", ip="192.168.0.100")
y = LinearAxis(name="Y", ip="192.168.0.101")
z = LinearAxis(name="Z", ip="192.168.0.102")
axes = (x, y, z)

try:
    with Gantry(axes={"X": x, "Y": y, "Z": z}) as gantry:
        print(repr(gantry))
finally:
    for axis in axes:
        axis.close()
```

Manually supplied axes remain caller-owned. Close each axis with its own
`close()` method when finished; the gantry does not own those axis resources.

For a rotary axis, use [`RotaryAxis Examples`](rotary-axis.md); the class API
uses degrees and degrees/second.

---

## 3. Home then move sequentially

```python title="sequential_move.py" linenums="1"
from collections import deque
from pathlib import Path

from applied_motion import Gantry

with Gantry(config=Path("modbus-gantry-config.json"), name="gantry_1") as gantry:
    gantry.home()

    movements = deque([
        {"X": {"position": 120.0, "velocity": 60.0}},
        {"Y": {"position":  80.0, "velocity": 50.0}},
        {"Z": {"position":  15.0, "velocity": 25.0}},
    ])

    gantry.move_to(movements)
```

---

## 4. Relative move

```python title="relative_move.py" linenums="1"
from collections import deque
from pathlib import Path

from applied_motion import Gantry

with Gantry(config=Path("modbus-gantry-config.json"), name="gantry_1") as gantry:
    gantry.home()

    gantry.move_to(deque([
        {"X": {"position": 10.0, "velocity": 30.0, "position_type": "relative"}},
    ]))
```

---

## 5. Run one full batch concurrently

```python title="concurrent_batch.py" linenums="1"
from collections import deque
from pathlib import Path

from applied_motion import Gantry

with Gantry(config=Path("modbus-gantry-config.json"), name="gantry_1") as gantry:
    gantry.home()

    movements = deque([
        {"X": {"position": 180.0, "velocity": 80.0}},
        {"Y": {"position":  40.0, "velocity": 80.0}},
    ])

    gantry.move_to(movements, concurrent=True)
```

---

## 6. Read status and position

```python title="status_and_location.py" linenums="1"
from pathlib import Path
from pprint import pprint

from applied_motion import Gantry

with Gantry(config=Path("modbus-gantry-config.json"), name="gantry_1") as gantry:
    print(gantry.get_location())
    pprint(gantry.get_status())
```

---

## 7. Observe automatic software-limit clipping

`EdconAxis.move()` clamps an out-of-range absolute target to the axis's
effective software bounds before sending the motion command. This example
requests a position just beyond the upper bound and reads the resulting
position. The request is intentionally out of range; the axis may move to its
upper software boundary.

!!! danger "Opt-in live boundary motion"
    This is not a harmless validation check or a dry run. Constructing the
    gantry connects to and enables the drives; the requested move can travel to
    the upper software boundary. Run only on commissioned equipment after
    verifying the axis limits, clearance, and an appropriate velocity, and
    with explicit per-run approval. `run_referencing=False` disables automatic
    referencing only; it does not prevent the connection or drive enablement.

```python title="clip_to_limit.py" linenums="1"
from pathlib import Path

from applied_motion import Gantry

config_path = Path("modbus-gantry-config.json")
axis_name = "X"  # Replace with an axis in the commissioned configuration.

with Gantry(config=config_path, name="gantry_1", run_referencing=False) as gantry:
    axis = gantry.axes[axis_name]
    print(f"Effective limits: {axis.min_position} to {axis.max_position} mm")

    margin_mm = float(input("Enter a positive request margin in mm: "))
    velocity_mm_s = float(input("Enter the commissioned move velocity in mm/s: "))
    if margin_mm <= 0 or velocity_mm_s <= 0:
        raise ValueError("Margin and velocity must be positive")

    requested_mm = axis.max_position + margin_mm
    print(f"Requesting {requested_mm} mm; effective upper bound is {axis.max_position} mm")
    if input("Type CLIP AXIS to issue this live move: ") == "CLIP AXIS":
        succeeded = axis.move(position=requested_mm, velocity=velocity_mm_s)
        actual_mm = axis.get_current_axis_position()
        print(f"Move task succeeded: {succeeded}")
        print(f"Position after move: {actual_mm} mm (upper bound: {axis.max_position} mm)")
    else:
        print("Move cancelled")
```
