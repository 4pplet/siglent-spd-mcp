"""Mock PSU TCP server for local testing without hardware.

Run standalone:  python -m psu_mcp.mock_psu
Simulates a 2-channel SCPI power supply (Siglent SPD1168X-like).
"""

import asyncio
import random
import sys

_state = {}


def _reset_state() -> dict:
    return {
        "ch1_voltage": 0.0,
        "ch1_current": 0.0,
        "ch1_output": False,
        "ch2_voltage": 0.0,
        "ch2_current": 0.0,
        "ch2_output": False,
        "active_channel": 1,
        "errors": [],
    }


def _measure_voltage(ch: int) -> float:
    key = f"ch{ch}_voltage"
    out_key = f"ch{ch}_output"
    if not _state.get(out_key, False):
        return 0.0
    return _state.get(key, 0.0) + random.gauss(0, 0.001)


def _measure_current(ch: int) -> float:
    out_key = f"ch{ch}_output"
    if not _state.get(out_key, False):
        return 0.0
    # Simulate some load current (fraction of limit)
    limit = _state.get(f"ch{ch}_current", 0.0)
    return min(limit, 0.1) + random.gauss(0, 0.0001)


def _handle_command(cmd: str) -> str | None:
    cmd = cmd.strip()
    upper = cmd.upper()

    if upper == "*IDN?":
        return "Siglent Technologies,SPD1168X,SPD00001,1.1.1.8"

    if upper == "*RST":
        _state.update(_reset_state())
        return None

    if upper.startswith("*SAV") or upper.startswith("*RCL"):
        return None

    if upper == "SYSTEM:VERSION?" or upper == "SYST:VERS?":
        return "1999.0"

    if upper == "SYSTEM:STATUS?" or upper == "SYST:STAT?":
        ch1_out = "ON" if _state["ch1_output"] else "OFF"
        ch2_out = "ON" if _state["ch2_output"] else "OFF"
        return (
            f"CH1:{_state['ch1_voltage']}V/{_state['ch1_current']}A/{ch1_out},"
            f"CH2:{_state['ch2_voltage']}V/{_state['ch2_current']}A/{ch2_out}"
        )

    if upper == "SYSTEM:ERROR?" or upper == "SYST:ERR?":
        if _state["errors"]:
            return _state["errors"].pop(0)
        return "+0,No error"

    # Channel selection
    if upper.startswith("INSTRUMENT ") or upper.startswith("INST "):
        ch_str = upper.split()[-1]
        ch = int(ch_str.replace("CH", ""))
        _state["active_channel"] = ch
        return None

    if upper == "INSTRUMENT?" or upper == "INST?":
        return f"CH{_state['active_channel']}"

    # Output control: OUTPUT CH1,ON / OUTPUT CH1,OFF
    if upper.startswith("OUTPUT ") or upper.startswith("OUTP "):
        parts = upper.split(None, 1)[1]  # "CH1,ON"
        ch_str, state_str = parts.split(",")
        ch = int(ch_str.strip().replace("CH", ""))
        _state[f"ch{ch}_output"] = state_str.strip() == "ON"
        return None

    # Voltage set: CH1:VOLTAGE 5.0
    for ch in (1, 2):
        prefix_v = f"CH{ch}:VOLTAGE"
        prefix_v_short = f"CH{ch}:VOLT"
        if upper.startswith(prefix_v + " ") or upper.startswith(prefix_v_short + " "):
            val = float(cmd.split()[-1])
            _state[f"ch{ch}_voltage"] = val
            return None
        if upper == prefix_v + "?" or upper == prefix_v_short + "?":
            return f"{_state[f'ch{ch}_voltage']:.4f}"

        prefix_i = f"CH{ch}:CURRENT"
        prefix_i_short = f"CH{ch}:CURR"
        if upper.startswith(prefix_i + " ") or upper.startswith(prefix_i_short + " "):
            val = float(cmd.split()[-1])
            _state[f"ch{ch}_current"] = val
            return None
        if upper == prefix_i + "?" or upper == prefix_i_short + "?":
            return f"{_state[f'ch{ch}_current']:.4f}"

    # Measurements
    if upper == "MEASURE:VOLTAGE?" or upper == "MEAS:VOLT?":
        ch = _state["active_channel"]
        return f"{_measure_voltage(ch):.6f}"

    if upper == "MEASURE:CURRENT?" or upper == "MEAS:CURR?":
        ch = _state["active_channel"]
        return f"{_measure_current(ch):.6f}"

    if upper == "MEASURE:POWER?" or upper == "MEAS:POW?":
        ch = _state["active_channel"]
        v = _measure_voltage(ch)
        i = _measure_current(ch)
        return f"{v * i:.6f}"

    # Unknown
    _state["errors"].append(f'-100,"Command error: {cmd}"')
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


async def run_mock_server(host: str = "127.0.0.1", port: int = 5025) -> asyncio.Server:
    _state.update(_reset_state())
    srv = await asyncio.start_server(handle_client, host, port)
    print(f"Mock PSU listening on {host}:{port}")
    return srv


async def _main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 5025
    srv = await run_mock_server(port=port)
    async with srv:
        await srv.serve_forever()


if __name__ == "__main__":
    asyncio.run(_main())
