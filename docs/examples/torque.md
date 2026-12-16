# Torque Read Examples

A Modbus axis can report the motor's actual torque. `read_torque()` reads it
from the drive on demand:

```python
torque_nm = axis.read_torque()  # float in N m, or None
```

| What           | Value                                                            |
|----------------|------------------------------------------------------------------|
| Drive parameter | `torqueActDrive`, P1.151.0 (PNU 11070), actual motor torque     |
| Unit           | N m                                                              |
| Returns        | `float`, or `None` when the read failed                          |

How a torque read behaves:

- **On demand, one value per call.** Each call is one transaction through the
  drive's parameter mailbox: a few Modbus round trips. Nothing polls in the
  background; to follow torque over time, call it in a loop (examples 2 and 3).
- **Safe during a move.** Mailbox transactions on one connection are
  serialised, so a monitoring thread can read torque while the same axis moves
  and parallel reads never get each other's values. Each axis has its own
  connection, so reads on different axes don't wait for each other.
- **`None` on a failed read.** The read returns `None` when the drive reports a
  mailbox error or doesn't finish within 0.5 s (the error is logged). A broken
  connection raises instead.
- **Modbus axes only.** `LinearAxis`, `RotaryAxis`, and `EdconAxis` have
  `read_torque()`. FPosBAPI axes don't; use `getattr(axis, "read_torque", None)`
  when a gantry may mix backends (example 4).

Typical uses: detecting contact or rubbing during a slow probe (torque rises
when the axis meets resistance), and checking how hard an axis works through a
move, e.g. to compare motion profiles or spot a binding mechanism.

!!! warning "Live motion"
    Construction opens Modbus connections, configures drives, and enables the
    power stage; examples 2-4 move real axes. Treat all addresses, positions,
    velocities, and rates as illustrative, not commissioned settings. Verify
    commissioning, limits, target positions, and machine clearance before
    connecting or operating hardware.

---

## 1. One reading

```python title="read_torque.py" linenums="1"
from applied_motion import LinearAxis

z = LinearAxis(name="ZP", ip="192.168.0.103")
try:
    torque_nm = z.read_torque()
    if torque_nm is None:
        print("Torque read failed (see the log)")
    else:
        print(f"ZP torque: {torque_nm:.4f} N m")
finally:
    z.close()
```

---

## 2. Sampling torque while an axis moves

`move()` blocks until the move ends, so sample from a second thread.

```python title="torque_during_move.py" linenums="1"
import threading
import time

from applied_motion import LinearAxis

SAMPLE_HZ = 40.0

z = LinearAxis(name="ZP", ip="192.168.0.103")
samples = []  # (seconds since start, position in mm, torque in N m or None)
stop = threading.Event()


def sample() -> None:
    t0 = time.monotonic()
    while not stop.is_set():
        tick = time.monotonic()
        samples.append((tick - t0, z.get_current_axis_position(), z.read_torque()))
        stop.wait(max(0.0, 1.0 / SAMPLE_HZ - (time.monotonic() - tick)))


sampler = threading.Thread(target=sample, daemon=True)
try:
    sampler.start()
    z.move(position=80.0, velocity=2.0)  # slow approach
finally:
    stop.set()
    sampler.join(timeout=2.0)
    z.close()

readings = [tq for _, _, tq in samples if tq is not None]
print(f"{len(samples)} samples, {len(samples) - len(readings)} failed")
if readings:
    print(f"torque min {min(readings):.4f}  max {max(readings):.4f} N m")
```

Each sample is one mailbox transaction plus a position read, so the rate you
actually get depends on the network and the drive; compare the sample count
with the move's duration.

---

## 3. Several axes of a gantry

The gantry's axes are in `gantry.axes`. Sampling X, Y, and ZP each time costs
one transaction per axis per sample.

```python title="gantry_torque.py" linenums="1"
import threading
import time
from collections import deque
from pathlib import Path

from applied_motion import Gantry

AXES = ("X", "Y", "ZP")
SAMPLE_HZ = 20.0

with Gantry(config=Path("modbus-gantry-config.json"), name="gantry_1") as gantry:
    rows = []
    stop = threading.Event()

    def sample() -> None:
        while not stop.is_set():
            tick = time.monotonic()
            rows.append((tick, {name: gantry.axes[name].read_torque() for name in AXES}))
            stop.wait(max(0.0, 1.0 / SAMPLE_HZ - (time.monotonic() - tick)))

    sampler = threading.Thread(target=sample, daemon=True)
    sampler.start()
    try:
        gantry.move_to(deque([
            {"X": {"position": 200.0, "velocity": 150.0}},
            {"Y": {"position": 120.0, "velocity": 150.0}},
        ]), concurrent=True)
    finally:
        stop.set()
        sampler.join(timeout=2.0)

    for name in AXES:
        values = [torques[name] for _, torques in rows if torques[name] is not None]
        if values:
            print(f"{name}: peak |torque| {max(abs(v) for v in values):.4f} N m over {len(values)} samples")
```

The configuration file is the one from the
[festo-edcon / Modbus examples](edcon.md), with axes named X, Y, and ZP.

---

## 4. Gantries that may include axes without torque

```python title="optional_torque.py" linenums="1"
from pathlib import Path

from applied_motion import Gantry

with Gantry(config=Path("gantry-config.json"), name="gantry_1") as gantry:
    for name, axis in gantry.axes.items():
        read_torque = getattr(axis, "read_torque", None)
        if read_torque is None:
            print(f"{name}: no torque reading on this backend")
            continue
        torque_nm = read_torque()
        print(f"{name}: {'read failed' if torque_nm is None else f'{torque_nm:.4f} N m'}")
```

---

## Run the standalone demo

The repository includes `examples/torque_demo.py`. Set its drive IP, positions,
velocity, and sample rate for your commissioned hardware, set
`RUN_MOVES = True`, then run it from the repository root:

```text
uv run python examples/torque_demo.py
```

The demo samples one axis's torque at a fixed rate during an out-and-back move
and prints the sample count, failed reads, and the minimum, mean, and maximum
torque for each leg. With `RUN_MOVES = False` it only takes a few readings at
standstill (the drive is still enabled).
