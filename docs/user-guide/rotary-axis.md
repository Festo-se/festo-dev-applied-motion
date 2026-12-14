# RotaryAxis

`RotaryAxis` controls a single rotary CMMT drive directly over Modbus TCP using
`festo-edcon`. Use [`LinearAxis`](edcon.md#axis-construction) for linear drives;
`EdconAxis` is retained for existing linear-axis code.

## Units and conversion

The public API uses:

| Quantity | Unit |
|---|---|
| Position / displacement | degrees |
| Velocity | degrees/second |

`RotaryAxis.move()` converts these values to the drive's configured position
and velocity units. It reads the position and velocity scale exponents from
PNUs 11724 and 11725, and accounts for the drive's revolution/minute velocity
units. Current position is returned in degrees. Applications should pass
degrees and degrees/second rather than pre-converting to EDCON units.

The axis also checks the configured modulo mode and clipping range during
initialization. Requested and active modulo modes must match; modulo clipping
limits are intersected with the software limits.

## Direct-axis example

Replace the IP with the commissioned drive address. Referencing can move the
axis: only enable it after confirming the machine's homing direction and travel
are safe.

```python
from applied_motion.backends.rotary_axis import RotaryAxis

axis = RotaryAxis(name="R", ip="192.168.0.110", run_referencing=True)
try:
    # Move by 10 degrees from the current position at 5 degrees/second.
    axis.move(position=10.0, velocity=5.0, position_type="relative")
    print("Position:", axis.get_current_axis_position(), "degrees")
finally:
    axis.close()
```

`run_referencing` defaults to `False`. If referencing is not requested during
construction, ensure the axis is already referenced before issuing a move.
Always close a directly constructed axis when finished.

## Using RotaryAxis through Gantry configuration

For config-created Modbus axes, `type` defaults to `"linear"`. Set it to
`"rotary"` to construct a `RotaryAxis`. The config factory defaults
`run_referencing` to `true`; set it explicitly when you need different startup
behavior.

```json
{
    "backend": "modbus",
    "axes": {
        "X": {"name": "X", "ip": "192.168.0.100"},
        "R": {
            "name": "R",
            "ip": "192.168.0.110",
            "type": "rotary",
            "run_referencing": true
        }
    }
}
```

Movement dictionaries use native units for each axis:

```python
from collections import deque
from applied_motion import Gantry

with Gantry(config="rotary-gantry.json", name="gantry_1") as gantry:
    # Displace R by 10 degrees at 5 degrees/second.
    gantry.move_to(deque([
        {"R": {"position": 10.0, "velocity": 5.0, "position_type": "relative"}},
    ]))
    print(gantry.get_location())
```

See [RotaryAxis examples](../examples/rotary-axis.md) for a runnable script and
additional configuration details.