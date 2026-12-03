"""Mock PSU TCP server for local testing without hardware.

Run standalone:  python -m siglent_spd_mcp.mock_psu [port] [model]
Simulates a Siglent SPD1168X (1 channel) by default, or an SPD3303X (2 channels).
``SYSTem:STATus?`` returns a hex bit field like the real supplies.
"""

import asyncio
import random
import re
import sys

_MODELS = {
    "SPD1168X": {"channels": 1, "family": "SPD1000X"},
    "SPD3303X": {"channels": 2, "family": "SPD3303X"},
}

_state: dict = {}


def _reset_state(model: str = "SPD1168X") -> dict:
    info = _MODELS[model]
    state: dict = {
        "model": model,
        "channels": info["channels"],
        "family": info["family"],
        "active_channel": 1,
        "errors": [],
        "presets": {},
    }
    for ch in range(1, info["channels"] + 1):
        state[f"ch{ch}_voltage"] = 0.0
        state[f"ch{ch}_current"] = 0.0
        state[f"ch{ch}_output"] = False
    return state


def _load_current(ch: int) -> float:
    """Simulated load: draws up to 100 mA, so a limit below that puts the channel in CC."""
    return min(_state.get(f"ch{ch}_current", 0.0), 0.1)


def _is_cc(ch: int) -> bool:
    return _state[f"ch{ch}_output"] and _state[f"ch{ch}_current"] <= 0.1


def _measure_voltage(ch: int) -> float:
    if not _state.get(f"ch{ch}_output", False):
        return 0.0
    return _state.get(f"ch{ch}_voltage", 0.0) + random.gauss(0, 0.001)


def _measure_current(ch: int) -> float:
    if not _state.get(f"ch{ch}_output", False):
        return 0.0
    return _load_current(ch) + random.gauss(0, 0.0001)


def _status_bits() -> int:
    bits = 0
    if _state["family"] == "SPD1000X":
        bits |= _is_cc(1) << 0
        bits |= _state["ch1_output"] << 4
    else:  # SPD3303X
        for ch in (1, 2):
            bits |= _is_cc(ch) << (ch - 1)
            bits |= _state[f"ch{ch}_output"] << (ch + 3)
    return bits


def _error(cmd: str) -> None:
    _state["errors"].append(f'-100,"Command error: {cmd}"')


def _valid_channel(ch: int) -> bool:
    return 1 <= ch <= _state["channels"]


def _handle_command(cmd: str) -> str | None:
    cmd = cmd.strip()
    upper = cmd.upper()

    if upper == "*IDN?":
        return f"Siglent Technologies,{_state['model']},SPD00001,1.1.1.8"

    if upper == "*RST":
        _state.update(_reset_state(_state["model"]))
        return None

    m = re.fullmatch(r"\*(SAV|RCL)\s+(\d+)", upper)
    if m:
        slot = int(m.group(2))
        keys = [k for k in _state if re.fullmatch(r"ch\d_(voltage|current)", k)]
        if m.group(1) == "SAV":
            _state["presets"][slot] = {k: _state[k] for k in keys}
        elif slot in _state["presets"]:
            _state.update(_state["presets"][slot])
        return None

    if upper in ("SYSTEM:VERSION?", "SYST:VERS?"):
        return "1999.0"

    if upper in ("SYSTEM:STATUS?", "SYST:STAT?"):
        return f"0x{_status_bits():04X}"

    if upper in ("SYSTEM:ERROR?", "SYST:ERR?"):
        if _state["errors"]:
            return _state["errors"].pop(0)
        return "+0,No error"

    # Channel selection: INSTRUMENT CH1
    m = re.fullmatch(r"INST(?:RUMENT)?\s+CH(\d)", upper)
    if m:
        ch = int(m.group(1))
        if _valid_channel(ch):
            _state["active_channel"] = ch
        else:
            _error(cmd)
        return None

    if upper in ("INSTRUMENT?", "INST?"):
        return f"CH{_state['active_channel']}"

    # Output control: OUTPUT CH1,ON / OUTPUT CH1,OFF
    m = re.fullmatch(r"OUTP(?:UT)?\s+CH(\d)\s*,\s*(ON|OFF)", upper)
    if m:
        ch = int(m.group(1))
        if _valid_channel(ch):
            _state[f"ch{ch}_output"] = m.group(2) == "ON"
        else:
            _error(cmd)
        return None

    # Set points: CH1:VOLTAGE 5.0 / CH1:VOLT? / CH1:CURRENT 1.0 / CH1:CURR?
    m = re.fullmatch(r"CH(\d):(VOLT|CURR)(?:AGE|ENT)?(\?|\s+(\S+))", upper)
    if m:
        ch = int(m.group(1))
        if not _valid_channel(ch):
            _error(cmd)
            return None
        key = f"ch{ch}_{'voltage' if m.group(2) == 'VOLT' else 'current'}"
        if m.group(3) == "?":
            return f"{_state[key]:.4f}"
        _state[key] = float(m.group(4))
        return None

    # Measurements (on the active channel)
    ch = _state["active_channel"]
    if upper in ("MEASURE:VOLTAGE?", "MEAS:VOLT?"):
        return f"{_measure_voltage(ch):.6f}"

    if upper in ("MEASURE:CURRENT?", "MEAS:CURR?"):
        return f"{_measure_current(ch):.6f}"

    if upper in ("MEASURE:POWER?", "MEAS:POW?"):
        return f"{_measure_voltage(ch) * _measure_current(ch):.6f}"

    _error(cmd)
    return None


async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    addr = writer.get_extra_info("peername")
    print(f"Mock PSU: client connected from {addr}")
    try:
        while True:
            data = await reader.readline()
            if not data:
                break
            cmd = data.decode().strip()
            if not cmd:
                continue
            response = _handle_command(cmd)
            if response is not None:
                writer.write((response + "\n").encode())
                await writer.drain()
    except (ConnectionResetError, BrokenPipeError):
        pass
    finally:
        writer.close()
        await writer.wait_closed()
        print(f"Mock PSU: client disconnected from {addr}")


async def run_mock_server(
    host: str = "127.0.0.1", port: int = 5025, model: str = "SPD1168X"
) -> asyncio.Server:
    _state.clear()
    _state.update(_reset_state(model))
    srv = await asyncio.start_server(handle_client, host, port)
    print(f"Mock {model} listening on {host}:{port}")
    return srv


async def _main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 5025
    model = sys.argv[2] if len(sys.argv) > 2 else "SPD1168X"
    srv = await run_mock_server(port=port, model=model)
    async with srv:
        await srv.serve_forever()


if __name__ == "__main__":
    asyncio.run(_main())
