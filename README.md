# psu-mcp

MCP server for controlling **Siglent SPD-series programmable power supplies** over LAN. Exposes the PSU as tools that Claude (or any MCP client) can call to set voltage/current, enable outputs, and take measurements — entirely through natural language.

Includes a **safety layer** that prevents accidental overvoltage or overcurrent.

## Supported Hardware

Written for the **Siglent SPD1168X**. The model is detected from `*IDN?`, which sets the
number of channels and the hardware maximums used by the safety layer:

| Model | Channels | Max | Notes |
|-------|----------|-----|-------|
| Siglent SPD1168X | 1 | 16 V / 8 A | Primary target |
| Siglent SPD1305X | 1 | 30 V / 5 A | Same command set, untested |
| Siglent SPD3303X / X-E | 2 (CH1, CH2) | 32 V / 3.2 A | Same command set, untested |

The server uses Siglent's command syntax (`CH1:VOLTage`, `OUTPut CH1,ON`, `INSTrument CH1`).
Other vendors (Rigol DP800, Keysight E36xx, R&S HMP) use different commands and are not
supported as-is. Unknown models get a generic 2-channel, 32 V / 5 A profile.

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
| `PSU_MAX_VOLTAGE` | model max | Safety limit: max voltage (V), capped at the model's maximum |
| `PSU_MAX_CURRENT` | model max | Safety limit: max current (A), capped at the model's maximum |
| `PSU_MAX_STEP_VOLTAGE` | `10` | Safety limit: max single-step voltage change (V) |
| `PSU_MAX_STEP_CURRENT` | `3` | Safety limit: max single-step current change (A) |
| `PSU_AUTO_OFF_MINUTES` | `30` | Maximum duration of a powered MCP run in minutes. `0` disables the watchdog. |
| `PSU_BOARD_PROFILE` | (unset) | Path to a YAML board profile with a `board` name and one section per power input |
| `PSU_BOARD_INPUT` | (unset) | Required with `PSU_BOARD_PROFILE`. Selects the exact input section, such as `psu` or `psu_bench_header`. |
| `PSU_ENABLE_SEND_RAW` | off | Set to `1` to enable arbitrary SCPI for operator diagnostics only |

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
        "PSU_MAX_VOLTAGE": "12",
        "PSU_MAX_CURRENT": "2"
      }
    }
  }
}
```

## Running over HTTP (e.g. on a lab Raspberry Pi)

By default the server speaks MCP over stdio and is started by the MCP client. It can also
run as a long-lived service on the lab network, serving **streamable HTTP** at `/mcp`:

```bash
export PSU_IP=192.168.88.10
export PSU_MCP_TOKEN="$(openssl rand -hex 32)"
uv run psu-mcp --transport http --host 0.0.0.0 --port 8000
```

| Variable | Flag | Default | Description |
|---|---|---|---|
| `PSU_MCP_TRANSPORT` | `--transport` | `stdio` | `stdio` or `http` |
| `PSU_MCP_HOST` | `--host` | `127.0.0.1` | Address to listen on |
| `PSU_MCP_PORT` | `--port` | `8000` | Port to listen on |
| `PSU_MCP_TOKEN` | — | (none) | Required bearer token for HTTP clients |
| `PSU_MCP_ALLOW_NO_AUTH` | `--allow-no-auth` | off | Allow a non-loopback address without a token |
| `PSU_MCP_ALLOWED_HOSTS` | `--allowed-hosts` | (none) | Without a token: extra host names clients may use in the URL, comma-separated |

**Authentication.** When `PSU_MCP_TOKEN` is set, every request must carry
`Authorization: Bearer <token>`. The server **refuses to start** on a non-loopback address
without a token, because anyone who can reach it could drive the power supply. Use
`--allow-no-auth` only on a network you fully control. The token is not a substitute for
TLS: put the server behind a reverse proxy with HTTPS if traffic crosses untrusted networks.

Without a token, the server only accepts requests addressed to `localhost`, `127.0.0.1`,
`[::1]`, the `--host` address and any `--allowed-hosts` names, and refuses browser requests
from other origins. This stops a web page on the same machine from reaching the power supply
through DNS rebinding. With a token the check is off (the page can't know the token, and a
reverse proxy in front may pass its own host name). Names match with or without a port and
in any case. A wildcard `--host` (`0.0.0.0`) adds no names: list the addresses or names
clients put in the URL in `--allowed-hosts`. The server prints the accepted names at startup.

Connect Claude Code to it:

```bash
claude mcp add --transport http psu http://labpi:8000/mcp \
  --header "Authorization: Bearer $PSU_MCP_TOKEN"
```

Several clients can connect at once. PSU access is serialised, so commands from different
sessions never interleave.

## Safety Layer

The server validates voltage and current against the lowest of the instrument rating,
`PSU_MAX_VOLTAGE` / `PSU_MAX_CURRENT`, and the selected board input's limits. Configure
`PSU_BOARD_PROFILE` and `PSU_BOARD_INPUT` in the server environment. For example, a board
profile might contain `board: controller` and a `psu` mapping with `max_voltage: 3.6` and
`max_current: 0.3`. Select `PSU_BOARD_INPUT=psu` for that connection. Restart the server
when changing boards or power inputs. `status` shows the selected input and effective limits.

- Setters use the actual instrument setpoint for each step check, reject nonfinite values,
  and read back the result. `output_on` checks both setpoints before issuing the command.
- `output_off` confirms the instrument reports OFF before returning success. `recall_preset`
  confirms all outputs are off before and after recall and reports the recalled setpoints.
- The first `output_on` in a run starts a fixed deadline shared by all channels. Pass
  `duration_seconds` for a shorter run. Read-only calls, repeated enables and other tool
  calls leave the deadline in place. The watchdog retries until the instrument confirms
  the outputs are off. At process startup it also confirms a shutdown before allowing a new
  run, so a restart cannot grant extra time to an earlier run.
- This watchdog runs on the host and needs a working connection to shut down the instrument.
- `send_raw` is disabled by default. Enabling it gives the client unrestricted SCPI access.


## Status decoding

`SYSTem:STATus?` returns a hex bit field. It's decoded into output on/off and CV/CC mode per
channel (plus 2-/4-wire sense on the SPD1000X series), following the bit layout in Siglent's
programming guides. **The bit layout has not been verified on hardware yet**; the raw value is
always included.

## Tools

### Info

| Tool | Description |
|---|---|
| `idn` | Identify the PSU (make, model, serial, firmware) |
| `status` | Model, channel count, decoded status (output, CV/CC) + active safety limits |

### Measurement

| Tool | Description |
|---|---|
| `measure` | Measure actual voltage, current, and power, plus output state and CV/CC mode |
| `get_channel` | Complete channel state (set + measured values, output, mode) |

### Output Control

| Tool | Description |
|---|---|
| `set_voltage` | Set channel voltage (safety-checked) |
| `set_current` | Set channel current limit (safety-checked) |
| `output_on` | Check live setpoints, start the run deadline and confirm output status |
| `output_off` | Disable channel output and confirm instrument status |

### Presets

| Tool | Description |
|---|---|
| `save_preset` | Save current settings to memory slot (1–5) |
| `recall_preset` | Turn outputs off, recall a memory slot (1–5), report set points vs. limits |

### Utility

| Tool | Description |
|---|---|
| `send_raw` | Send arbitrary SCPI when explicitly enabled |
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

**Dual-channel setup (SPD3303X):**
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
        |  MCP protocol (stdio, or streamable HTTP at /mcp)
psu_mcp.server        <- tool definitions + safety checks
        |  Python function calls
psu_mcp.psu           <- TCP socket, SCPI helpers, safety layer
        |  SCPI over TCP/IP (port 5025)
Power Supply          <- 192.168.x.x
```

## Related Projects

- [fluke-8840a-mcp](https://github.com/4pplet/fluke-8840a-mcp) — MCP server for Fluke 8840A/8842A multimeter
- [rigol-mcp](https://github.com/erebusnz/rigol-mcp) — MCP server for Rigol DS1000Z and DHO oscilloscopes
