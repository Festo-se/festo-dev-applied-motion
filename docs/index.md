# Festo Applied Motion

`festo-dev-applied-motion` is a Python library for controlling Festo electric motion systems with a consistent gantry API.

It supports two production backends:

| Backend | Best for | Transport |
|---|---|---|
| **Modbus / festo-edcon** (`LinearAxis`, `RotaryAxis`) | Direct per-drive control (CMMT/CMMT-ST) | Modbus TCP per axis |
| **FPosBAPI** (`FPosBAxis`) | CECC-X PLC controlled multi-axis gantries | Single shared TCP socket |

## Install

```bash
uv add festo-dev-applied-motion
```

Or from source:

```bash
git clone https://github.com/Festo-se/festo-dev-applied-motion.git
cd festo-dev-applied-motion
uv pip install -e .
```

## Quick links

- [Getting Started](getting-started/index.md)
- [FPosBAPI User Guide](user-guide/fposbapi.md)
- [festo-edcon User Guide](user-guide/edcon.md)
- [RotaryAxis User Guide](user-guide/rotary-axis.md)
- [FPosBAPI Examples](examples/fposbapi.md)
- [festo-edcon Examples](examples/edcon.md)
- [RotaryAxis Examples](examples/rotary-axis.md)
- API reference pages (auto-generated during docs build; available in left navigation)

## Notes

- Linear-axis positions and velocities use **mm** and **mm/s**; rotary-axis values use **degrees** and **degrees/s**.
- `Gantry(config=source, name=...)` is the canonical config-backed constructor; its shared runtime is established internally as `gantry.registry`.
- `Gantry(axes=...)` remains available for manually constructed axes.
- Config-backed construction performs backend I/O: Edcon construction opens Modbus connections, configures drives, and enables the power stage; FPosBAPI construction connects and sends `ENABLE`. `is_ready_for_motion()` reports axis state and is not a safety interlock.

> [!WARNING]
> The guides and examples can connect to controllers, enable drives, home axes,
> or command motion. Treat listed addresses and motion values as illustrative;
> verify commissioning and machine-specific limits before use.

## Festo resources

- [Repository](https://github.com/Festo-se/festo-dev-applied-motion)
- [Issues Tracker](https://github.com/Festo-se/festo-dev-applied-motion/issues)
