# Motion Profile (Acceleration / Deceleration) Examples

A motion profile sets the acceleration and deceleration of a single move on a
Modbus axis. It is an optional `profile` entry in the move's kinematic
parameters, next to `position`, `velocity`, and `position_type`:

```python
{"X": {"position": 200.0, "velocity": 150.0, "profile": {"acc_pct": 50, "dec_pct": 25}}}
```

| Key       | Meaning                                                           | Allowed values |
|-----------|-------------------------------------------------------------------|----------------|
| `acc_pct` | Acceleration, in percent of the drive's configured maximum        | (0, 100]       |
| `dec_pct` | Deceleration (braking), in percent of the drive's configured maximum | (0, 100]    |

Both keys are optional; give only the one you want to change.

How a profile behaves:

- **One move only.** The overrides are written to the drive with that move's
  position task. Afterwards the axis restores its previous values, also when
  the move fails or raises, so the next move without a profile runs exactly as
  before.
- **Checked before any motion.** A profile that is not a mapping, has a key
  other than `acc_pct` / `dec_pct`, or has a value outside (0, 100] raises
  `ValueError` before the drive is commanded. Through `Gantry.move_to()` this
  surfaces as `MovementError`.
- **Per axis.** Each movement dict carries its own profile, so axes in the same
  batch (including a concurrent batch) can use different profiles.
- **Modbus axes only.** `LinearAxis`, `RotaryAxis`, and `EdconAxis` apply the
  profile. The FPosBAPI backend does not support it: `FPosBAPIAxis.move()`
  ignores the `profile` key and moves with the PLC's own settings.

Typical uses: a lower `dec_pct` for a softer landing at the target (less
overshoot and ringing), and lower `acc_pct` / `dec_pct` together when the axis
carries something that must not slosh or slip.

!!! warning "Live motion"
    Construction opens Modbus connections, configures drives, and enables the
    power stage; the examples below move real axes. Treat all addresses,
    positions, velocities, and percentages as illustrative, not commissioned
    settings. Verify commissioning, limits, target positions, and machine
    clearance before connecting or operating hardware.

---

## 1. One axis, one move

```python title="axis_profile.py" linenums="1"
from applied_motion import LinearAxis

x = LinearAxis(name="X", ip="192.168.0.100")
try:
    # Accelerate at 50 % and brake at 25 % of the drive maximum, for this move only.
    x.move(position=200.0, velocity=150.0, profile={"acc_pct": 50, "dec_pct": 25})

    # No profile: back to the drive's configured acceleration / deceleration.
    x.move(position=100.0, velocity=150.0)
finally:
    x.close()
```

---

## 2. Profiles in a gantry move batch

```python title="gantry_profile.py" linenums="1"
from collections import deque
from pathlib import Path

from applied_motion import Gantry

with Gantry(config=Path("modbus-gantry-config.json"), name="gantry_1") as gantry:
    gantry.move_to(deque([
        {"X": {"position": 180.0, "velocity": 150.0, "profile": {"dec_pct": 25}}},
        {"Y": {"position":  80.0, "velocity": 150.0, "profile": {"dec_pct": 25}}},
        {"Z": {"position":  15.0, "velocity":  25.0}},  # no profile: drive defaults
    ]))
```

The gantry passes each movement's parameters, including `profile`, to that
axis's `move()`. The configuration file is the one from the
[festo-edcon / Modbus examples](edcon.md).

---

## 3. Different profiles in one concurrent batch

```python title="concurrent_profile.py" linenums="1"
from collections import deque
from pathlib import Path

from applied_motion import Gantry

with Gantry(config=Path("modbus-gantry-config.json"), name="gantry_1") as gantry:
    gantry.move_to(deque([
        {"X": {"position": 250.0, "velocity": 200.0, "profile": {"acc_pct": 100, "dec_pct": 100}}},
        {"Y": {"position": 120.0, "velocity": 200.0, "profile": {"acc_pct": 40, "dec_pct": 40}}},
    ]), concurrent=True)
```

X and Y start together; X uses the full drive acceleration, Y a gentler one.

---

## 4. Named profiles chosen by your application

The library has no notion of a policy: which profile a move gets is decided by
the calling code. A small table of named profiles keeps that choice in one
place.

```python title="named_profiles.py" linenums="1"
from collections import deque
from pathlib import Path

from applied_motion import Gantry

PROFILES = {
    "fast": {"acc_pct": 100, "dec_pct": 100},
    "gentle_landing": {"acc_pct": 70, "dec_pct": 25},
    "carrying": {"acc_pct": 25, "dec_pct": 25},
}


def xy_move(x, y, velocity, profile_name=None):
    profile = PROFILES.get(profile_name)
    moves = deque()
    for axis_name, position in (("X", x), ("Y", y)):
        params = {"position": position, "velocity": velocity}
        if profile is not None:
            params["profile"] = profile
        moves.append({axis_name: params})
    return moves


with Gantry(config=Path("modbus-gantry-config.json"), name="gantry_1") as gantry:
    gantry.move_to(xy_move(250.0, 120.0, 200.0, "fast"), concurrent=True)
    gantry.move_to(xy_move(100.0, 100.0, 150.0, "carrying"), concurrent=True)
```

---

## 5. Invalid profiles

```python title="invalid_profile.py" linenums="1"
from collections import deque
from pathlib import Path

from applied_motion import Gantry, MovementError

with Gantry(config=Path("modbus-gantry-config.json"), name="gantry_1") as gantry:
    try:
        gantry.move_to(deque([
            {"X": {"position": 180.0, "velocity": 150.0, "profile": {"jerk_pct": 50}}},
        ]))
    except MovementError as exc:
        # ValueError from the axis: "profile has unknown keys ['jerk_pct']; ..."
        print(f"Rejected before any motion: {exc}")
```

Rejected the same way: a value of `0`, a value above `100`, a non-numeric value
(including `True` / `False`), or a profile that is not a mapping.

---

## Run the standalone demo

The repository includes `examples/motion_profile_demo.py`. Set its drive IPs,
positions, and velocity for your commissioned hardware, set `RUN_MOVES = True`,
then run it from the repository root:

```text
uv run python examples/motion_profile_demo.py
```

The demo makes the same out-and-back X/Y move once with the drive defaults and
once per named profile, and prints how long each move took. With
`RUN_MOVES = False` it only connects and reports the gantry location (the drives
are still enabled).
