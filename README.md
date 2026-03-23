# psu-mcp

MCP server for controlling **SCPI-compatible programmable power supplies** over LAN. Exposes the PSU as tools that Claude (or any MCP client) can call to set voltage/current, enable outputs, and take measurements — entirely through natural language.

Includes a **safety layer** that prevents accidental overvoltage or overcurrent.

## Supported Hardware

Tested with **Siglent SPD1168X**. Should work with most SCPI power supplies that use the standard command set:

| Vendor | Models | Notes |
|--------|--------|-------|
| Siglent | SPD1168X, SPD3303X/XE | Tested |
| Rigol | DP800 series | Standard SCPI, should work |
| Keysight | E36xx series | Standard SCPI, should work |
| Rohde & Schwarz | HMP series | Standard SCPI, should work |

The PSU must be connected to your **local network via Ethernet**. SCPI over TCP port 5025.

## Requirements

- Python 3.11+
- [uv](https://docs.astral.sh/uv/) (recommended) or pip
- A SCPI power supply on the same LAN (or use the built-in mock for testing)

## Installation

**With uv (recommended):**

```bash
git clone https://github.com/4pplet/psu-mcp
cd psu-mcp
uv sync
```

**With pip:**

```bash
git clone https://github.com/4pplet/psu-mcp
cd psu-mcp
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

## Configuration

```bash
export PSU_IP=192.168.1.200
```

Or create a `.env` file:

```
PSU_IP=192.168.1.200
```

| Variable | Default | Description |
|---|---|---|
| `PSU_IP` | (required) | PSU IP address or hostname |
| `PSU_PORT` | `5025` | SCPI TCP port |
| `PSU_MAX_VOLTAGE` | `32` | Safety limit: max voltage (V) |
| `PSU_MAX_CURRENT` | `5` | Safety limit: max current (A) |
| `PSU_MAX_STEP_VOLTAGE` | `10` | Safety limit: max single-step voltage change (V) |
| `PSU_MAX_STEP_CURRENT` | `3` | Safety limit: max single-step current change (A) |

## Claude Desktop / Claude Code Setup

Add to your `.mcp.json`:

```json
{
  "mcpServers": {
    "psu": {
      "command": "uv",
      "args": ["run", "psu-mcp"],
      "cwd": "/path/to/psu-mcp",
      "env": {
        "PSU_IP": "192.168.1.200",
        "PSU_MAX_VOLTAGE": "30",
        "PSU_MAX_CURRENT": "3"
      }
    }
  }
}
```

## Safety Layer

All voltage and current changes are validated before being sent to the PSU:

- **Absolute limits**: voltage and current cannot exceed `PSU_MAX_VOLTAGE` / `PSU_MAX_CURRENT`
- **Step limits**: single-step changes cannot exceed `PSU_MAX_STEP_VOLTAGE` / `PSU_MAX_STEP_CURRENT`
- **Negative values**: rejected
- **`send_raw` bypasses safety** — use with caution

Configure limits via environment variables to match your setup. For example, if you're powering a 3.3V MCU, set `PSU_MAX_VOLTAGE=5` to prevent Claude from accidentally applying 30V.

## Tools

### Info

| Tool | Description |
|---|---|
| `idn` | Identify the PSU (make, model, serial, firmware) |
| `status` | System status + current safety limits |

### Measurement

| Tool | Description |
|---|---|
| `measure` | Measure actual voltage, current, and power on a channel |
| `get_channel` | Complete channel state (set + measured values) |

### Output Control

| Tool | Description |
|---|---|
| `set_voltage` | Set channel voltage (safety-checked) |
| `set_current` | Set channel current limit (safety-checked) |
| `output_on` | Enable channel output + return measurements |
| `output_off` | Disable channel output |

### Presets

| Tool | Description |
|---|---|
| `save_preset` | Save current settings to memory slot |
| `recall_preset` | Recall settings from memory slot |

### Utility

| Tool | Description |
|---|---|
| `send_raw` | Send any SCPI command (bypasses safety) |
| `check_error` | Query the SCPI error queue |

## Example Prompts

**Basic power control:**
> "Set channel 1 to 3.3V with a 500mA current limit and turn it on."

**Measure a circuit:**
> "What's the actual voltage and current draw on channel 1?"

**Safe voltage stepping:**
> "Slowly ramp channel 1 from 0V to 12V in 1V steps, measuring current at each step."

**Testing components:**
> "I'm testing an LED. Set channel 1 to 2V at 20mA and turn it on. What's the actual current draw?"

**Dual-channel setup:**
> "Set channel 1 to 5V/1A for the logic and channel 2 to 12V/2A for the motor driver."

## Local Testing Without Hardware

```bash
# Run the mock PSU server
python -m psu_mcp.mock_psu

# In another terminal
export PSU_IP=127.0.0.1
psu-mcp
```

## Development

```bash
uv sync --extra dev    # or: pip install -e ".[dev]"
uv run pytest -v       # 35+ tests
uv run ruff check src/ tests/
uv run ruff format --check src/ tests/
```

## Architecture

```
Claude / MCP client
        |  MCP protocol (stdio)
psu_mcp.server        <- tool definitions + safety checks
        |  Python function calls
psu_mcp.psu           <- TCP socket, SCPI helpers, safety layer
        |  SCPI over TCP/IP (port 5025)
Power Supply          <- 192.168.x.x
```

## Related Projects

- [fluke-8840a-mcp](https://github.com/4pplet/fluke-8840a-mcp) — MCP server for Fluke 8840A/8842A multimeter
- [rigol-mcp](https://github.com/4pplet/rigol-mcp) — MCP server for Rigol DS1000Z oscilloscopes
