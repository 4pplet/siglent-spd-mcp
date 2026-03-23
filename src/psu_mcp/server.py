"""PSU MCP server — SCPI power supply control for Claude."""

import asyncio
import json
import time

import mcp.types as types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from psu_mcp.psu import (
    SafetyError,
    check_error,
    get_channel,
    get_channel_state,
    get_max_current,
    get_max_voltage,
    idn,
    invalidate_connection,
    measure_all,
    recall,
    save,
    send_raw,
    set_current,
    set_output,
    set_voltage,
    system_status,
)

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
            invalidate_connection()
            return fn(*args, **kwargs)
        finally:
            _last_call_time = time.monotonic()


@server.list_tools()
async def list_tools() -> list[types.Tool]:
    return [
        # --- Info ---
        types.Tool(
            name="idn",
            description="Identify the power supply. Returns make, model, serial, firmware.",
            inputSchema={"type": "object", "properties": {}, "required": []},
        ),
        types.Tool(
            name="status",
            description=(
                "Get power supply system status and current safety limits. "
                "Call this first to understand what's connected."
            ),
            inputSchema={"type": "object", "properties": {}, "required": []},
        ),
        # --- Measurement ---
        types.Tool(
            name="measure",
            description=(
                "Measure actual voltage, current, and power on a channel. "
                "Returns the real output values (not the set values)."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "channel": {
                        "type": "integer",
                        "enum": [1, 2],
                        "description": "Channel number (1 or 2)",
                    },
                },
                "required": ["channel"],
            },
        ),
        types.Tool(
            name="get_channel",
            description=(
                "Get complete channel state: set voltage/current + measured voltage/current/power."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "channel": {
                        "type": "integer",
                        "enum": [1, 2],
                        "description": "Channel number (1 or 2)",
                    },
                },
                "required": ["channel"],
            },
        ),
        # --- Output Control ---
        types.Tool(
            name="set_voltage",
            description=(
                "Set channel output voltage. "
                "Safety-checked: must be within PSU_MAX_VOLTAGE "
                "and PSU_MAX_STEP_VOLTAGE limits."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "channel": {
                        "type": "integer",
                        "enum": [1, 2],
                        "description": "Channel number",
                    },
                    "voltage": {
                        "type": "number",
                        "description": "Voltage in volts",
                    },
                },
                "required": ["channel", "voltage"],
            },
        ),
        types.Tool(
            name="set_current",
            description=(
                "Set channel current limit. "
                "Safety-checked: must be within PSU_MAX_CURRENT "
                "and PSU_MAX_STEP_CURRENT limits."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "channel": {
                        "type": "integer",
                        "enum": [1, 2],
                        "description": "Channel number",
                    },
                    "current": {
                        "type": "number",
                        "description": "Current limit in amps",
                    },
                },
                "required": ["channel", "current"],
            },
        ),
        types.Tool(
            name="output_on",
            description=(
                "Enable channel output. The set voltage/current will appear on the terminals."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "channel": {
                        "type": "integer",
                        "enum": [1, 2],
                        "description": "Channel number",
                    },
                },
                "required": ["channel"],
            },
        ),
        types.Tool(
            name="output_off",
            description="Disable channel output. Terminals go to 0V.",
            inputSchema={
                "type": "object",
                "properties": {
                    "channel": {
                        "type": "integer",
                        "enum": [1, 2],
                        "description": "Channel number",
                    },
                },
                "required": ["channel"],
            },
        ),
        # --- Save/Recall ---
        types.Tool(
            name="save_preset",
            description="Save current settings to a memory slot (1-5).",
            inputSchema={
                "type": "object",
                "properties": {
                    "slot": {
                        "type": "integer",
                        "description": "Memory slot number",
                    },
                },
                "required": ["slot"],
            },
        ),
        types.Tool(
            name="recall_preset",
            description="Recall settings from a memory slot (1-5).",
            inputSchema={
                "type": "object",
                "properties": {
                    "slot": {
                        "type": "integer",
                        "description": "Memory slot number",
                    },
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
                    "command": {
                        "type": "string",
                        "description": "SCPI command",
                    },
                },
                "required": ["command"],
            },
        ),
        types.Tool(
            name="check_error",
            description="Query the SCPI error queue.",
            inputSchema={"type": "object", "properties": {}, "required": []},
        ),
    ]


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[types.ContentBlock]:

    # --- Info ---
    if name == "idn":
        return [types.TextContent(type="text", text=await _call(idn))]

    if name == "status":
        sys_status = await _call(system_status)
        ch = await _call(get_channel)
        info = {
            "system_status": sys_status,
            "active_channel": ch,
            "safety_limits": {
                "max_voltage": get_max_voltage(),
                "max_current": get_max_current(),
            },
        }
        return [types.TextContent(type="text", text=json.dumps(info, indent=2))]

    # --- Measurement ---
    if name == "measure":
        data = await _call(measure_all, arguments["channel"])
        return [types.TextContent(type="text", text=json.dumps(data, indent=2))]

    if name == "get_channel":
        data = await _call(get_channel_state, arguments["channel"])
        return [types.TextContent(type="text", text=json.dumps(data, indent=2))]

    # --- Output Control ---
    if name == "set_voltage":
        try:
            await _call(set_voltage, arguments["channel"], arguments["voltage"])
            return [
                types.TextContent(
                    type="text",
                    text=f"CH{arguments['channel']} voltage set to {arguments['voltage']}V",
                )
            ]
        except SafetyError as e:
            return [types.TextContent(type="text", text=f"SAFETY BLOCK: {e}")]

    if name == "set_current":
        try:
            await _call(set_current, arguments["channel"], arguments["current"])
            return [
                types.TextContent(
                    type="text",
                    text=f"CH{arguments['channel']} current limit set to {arguments['current']}A",
                )
            ]
        except SafetyError as e:
            return [types.TextContent(type="text", text=f"SAFETY BLOCK: {e}")]

    if name == "output_on":
        await _call(set_output, arguments["channel"], True)
        data = await _call(measure_all, arguments["channel"])
        return [
            types.TextContent(
                type="text",
                text=f"CH{arguments['channel']} output ON\n{json.dumps(data, indent=2)}",
            )
        ]

    if name == "output_off":
        await _call(set_output, arguments["channel"], False)
        return [
            types.TextContent(
                type="text",
                text=f"CH{arguments['channel']} output OFF",
            )
        ]

    # --- Save/Recall ---
    if name == "save_preset":
        await _call(save, arguments["slot"])
        return [types.TextContent(type="text", text=f"Settings saved to slot {arguments['slot']}")]

    if name == "recall_preset":
        await _call(recall, arguments["slot"])
        return [
            types.TextContent(type="text", text=f"Settings recalled from slot {arguments['slot']}")
        ]

    # --- Utility ---
    if name == "send_raw":
        response = await _call(send_raw, arguments["command"])
        return [types.TextContent(type="text", text=response or "(no response)")]

    if name == "check_error":
        err = await _call(check_error)
        return [types.TextContent(type="text", text=err)]

    raise ValueError(f"Unknown tool: {name}")


def main() -> None:
    asyncio.run(_run())


async def _run() -> None:
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


if __name__ == "__main__":
    main()
