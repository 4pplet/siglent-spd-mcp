"""PSU MCP server — Siglent SPD power supply control for Claude."""

import asyncio
import json
import time

import mcp.types as types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from psu_mcp import psu
from psu_mcp.psu import PSUError, SafetyError

server = Server("psu-mcp")

_psu_lock = asyncio.Lock()
_last_call_time: float = 0.0
_MIN_INTERVAL = 0.1  # 100 ms — SPD1168X needs time between commands


async def _call(fn, *args, **kwargs):
    """Call fn with serialisation, rate limiting, and auto-reconnect."""
    global _last_call_time
    async with _psu_lock:
        elapsed = time.monotonic() - _last_call_time
        if elapsed < _MIN_INTERVAL:
            await asyncio.sleep(_MIN_INTERVAL - elapsed)
        try:
            return fn(*args, **kwargs)
        except (ConnectionError, OSError, TimeoutError):
            psu.invalidate_connection()
            return fn(*args, **kwargs)
        finally:
            _last_call_time = time.monotonic()


_CHANNEL = {
    "channel": {
        "type": "integer",
        "minimum": 1,
        "maximum": 2,
        "default": 1,
        "description": (
            "Channel number (default 1). Single-channel models like the SPD1168X only have 1."
        ),
    }
}
_NO_ARGS = {"type": "object", "properties": {}, "required": []}


def _schema(extra: dict | None = None, required: list[str] | None = None) -> dict:
    return {
        "type": "object",
        "properties": {**_CHANNEL, **(extra or {})},
        "required": required or [],
    }


def _text(text: str) -> list[types.ContentBlock]:
    return [types.TextContent(type="text", text=text)]


def _json(data) -> list[types.ContentBlock]:
    return _text(json.dumps(data, indent=2))


@server.list_tools()
async def list_tools() -> list[types.Tool]:
    return [
        # --- Info ---
        types.Tool(
            name="idn",
            description="Identify the power supply. Returns make, model, serial, firmware.",
            inputSchema=_NO_ARGS,
        ),
        types.Tool(
            name="status",
            description=(
                "Get the model, number of channels, active safety limits, and decoded status "
                "(output on/off and CV/CC mode per channel). Call this first."
            ),
            inputSchema=_NO_ARGS,
        ),
        # --- Measurement ---
        types.Tool(
            name="measure",
            description=(
                "Measure actual voltage, current, and power on a channel, plus output state "
                "and CV/CC mode. Returns the real output values (not the set values)."
            ),
            inputSchema=_schema(),
        ),
        types.Tool(
            name="get_channel",
            description=(
                "Get complete channel state: set voltage/current, measured voltage/current/power, "
                "output state and CV/CC mode."
            ),
            inputSchema=_schema(),
        ),
        # --- Output Control ---
        types.Tool(
            name="set_voltage",
            description=(
                "Set channel output voltage. Safety-checked against PSU_MAX_VOLTAGE (capped at "
                "the model's maximum) and PSU_MAX_STEP_VOLTAGE."
            ),
            inputSchema=_schema(
                {"voltage": {"type": "number", "description": "Voltage in volts"}},
                ["voltage"],
            ),
        ),
        types.Tool(
            name="set_current",
            description=(
                "Set channel current limit. Safety-checked against PSU_MAX_CURRENT (capped at "
                "the model's maximum) and PSU_MAX_STEP_CURRENT."
            ),
            inputSchema=_schema(
                {"current": {"type": "number", "description": "Current limit in amps"}},
                ["current"],
            ),
        ),
        types.Tool(
            name="output_on",
            description=(
                "Enable channel output. First reads the set voltage/current back from the PSU "
                "and refuses if they exceed the safety limits (they may have been changed on "
                "the front panel or by a preset)."
            ),
            inputSchema=_schema(),
        ),
        types.Tool(
            name="output_off",
            description="Disable channel output. Terminals go to 0V.",
            inputSchema=_schema(),
        ),
        # --- Save/Recall ---
        types.Tool(
            name="save_preset",
            description="Save current settings to a memory slot (1-5).",
            inputSchema={
                "type": "object",
                "properties": {
                    "slot": {"type": "integer", "minimum": 1, "maximum": 5},
                },
                "required": ["slot"],
            },
        ),
        types.Tool(
            name="recall_preset",
            description=(
                "Recall settings from a memory slot (1-5). Turns all outputs OFF first, then "
                "reports the recalled set points and whether they are within the safety "
                "limits. Use output_on afterwards to enable."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "slot": {"type": "integer", "minimum": 1, "maximum": 5},
                },
                "required": ["slot"],
            },
        ),
        # --- Utility ---
        types.Tool(
            name="send_raw",
            description=(
                "Send an arbitrary SCPI command. "
                "Queries return the response, writes return empty. "
                "Bypasses safety checks — use with caution."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "SCPI command"},
                },
                "required": ["command"],
            },
        ),
        types.Tool(
            name="check_error",
            description="Query the SCPI error queue.",
            inputSchema=_NO_ARGS,
        ),
    ]


def _status_info() -> dict:
    model = psu.get_model()
    return {
        "model": model.name,
        "channels": model.channels,
        "status": psu.status(),
        "active_channel": psu.get_channel(),
        "safety_limits": {
            "max_voltage": psu.get_max_voltage(),
            "max_current": psu.get_max_current(),
            "max_step_voltage": psu.get_max_step_voltage(),
            "max_step_current": psu.get_max_step_current(),
            "model_max_voltage": model.max_voltage,
            "model_max_current": model.max_current,
        },
    }


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[types.ContentBlock]:
    return await _dispatch_safe(name, arguments)


async def _dispatch_safe(name: str, arguments: dict) -> list[types.ContentBlock]:
    """Run a tool, turning safety and PSU errors into text the model can read."""
    try:
        return await _dispatch(name, arguments)
    except SafetyError as e:
        return _text(f"SAFETY BLOCK: {e}")
    except PSUError as e:
        return _text(f"ERROR: {e}")


async def _dispatch(name: str, arguments: dict) -> list[types.ContentBlock]:
    ch = int(arguments.get("channel", 1))

    # --- Info ---
    if name == "idn":
        return _text(await _call(psu.idn))

    if name == "status":
        return _json(await _call(_status_info))

    # --- Measurement ---
    if name == "measure":
        return _json(await _call(psu.measure_all, ch))

    if name == "get_channel":
        return _json(await _call(psu.get_channel_state, ch))

    # --- Output Control ---
    if name == "set_voltage":
        await _call(psu.set_voltage, ch, arguments["voltage"])
        return _text(f"CH{ch} voltage set to {arguments['voltage']}V")

    if name == "set_current":
        await _call(psu.set_current, ch, arguments["current"])
        return _text(f"CH{ch} current limit set to {arguments['current']}A")

    if name == "output_on":
        await _call(psu.output_on, ch)
        data = await _call(psu.measure_all, ch)
        return _text(f"CH{ch} output ON\n{json.dumps(data, indent=2)}")

    if name == "output_off":
        await _call(psu.set_output, ch, False)
        return _text(f"CH{ch} output OFF")

    # --- Save/Recall ---
    if name == "save_preset":
        await _call(psu.save, arguments["slot"])
        return _text(f"Settings saved to slot {arguments['slot']}")

    if name == "recall_preset":
        return _json(await _call(psu.recall, arguments["slot"]))

    # --- Utility ---
    if name == "send_raw":
        response = await _call(psu.send_raw, arguments["command"])
        return _text(response or "(no response)")

    if name == "check_error":
        return _text(await _call(psu.check_error))

    raise ValueError(f"Unknown tool: {name}")


def main() -> None:
    asyncio.run(_run())


async def _run() -> None:
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


if __name__ == "__main__":
    main()
