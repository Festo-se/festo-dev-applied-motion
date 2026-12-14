# RotaryAxis Examples

These examples use `RotaryAxis`, the direct Modbus/festo-edcon class for
rotary CMMT drives. Public position and velocity values are in degrees and
degrees/second. Use `LinearAxis` for linear drives.

## Run the standalone demo

The repository includes `examples/rotary_axis_demo.py`. Set its drive IP and
motion constants for your commissioned hardware, then run it from the
repository root:

```text
uv run python examples/rotary_axis_demo.py
```

The demo optionally references the axis, verifies that it is referenced, makes
a short relative move, reports the resulting position, and closes the drive
connection. Referencing and motion can move hardware; verify clear travel and
commissioning before enabling or running the example.

## Construct a RotaryAxis directly

```python
from applied_motion.backends.rotary_axis import RotaryAxis

axis = RotaryAxis(name="R", ip="192.168.0.110")
try:
    if not axis.is_homed():
        axis.home()  # Home only if this is safe for the commissioned mechanism.

    axis.move(position=10.0, velocity=5.0, position_type="relative")
    print(f"R position: {axis.get_current_axis_position():.2f} degrees")
finally:
    axis.close()
```

## Select rotary axes in a gantry config

Modbus axes default to the linear class. Add `"type": "rotary"` to select
`RotaryAxis`; rotary values in `Gantry.move_to()` are also degrees and
degrees/second.

```json
{
    "backend": "modbus",
    "axes": {
        "R": {
            "name": "R",
            "ip": "192.168.0.110",
            "type": "rotary",
            "run_referencing": true
        }
    }
}
```

For the full class behavior, including modulo-mode checks and unit conversions,
see the [RotaryAxis user guide](../user-guide/rotary-axis.md).