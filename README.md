# siglent-spd-mcp

[![CI](https://github.com/4pplet/siglent-spd-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/4pplet/siglent-spd-mcp/actions/workflows/ci.yml)

MCP server for controlling **Siglent SPD-series programmable power supplies** over LAN
(called `psu-mcp` before version 0.2.0; that command still works). Exposes the PSU as tools that Claude (or any MCP client) can call to set voltage/current, enable outputs, and take measurements — entirely through natural language.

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
git clone https://github.com/4pplet/siglent-spd-mcp
cd siglent-spd-mcp
uv sync
```

**With pip:**

```bash
git clone https://github.com/4pplet/siglent-spd-mcp
cd siglent-spd-mcp
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

## Configuration

```bash
export PSU_IP=192.168.1.200
```

Or keep the settings in a file and let `uv` load it (the server itself does not read `.env`):

```bash
printf 'PSU_IP=192.168.1.200\n' > .env
uv run --env-file .env siglent-spd-mcp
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
| `PSU_SAFETY_INSTRUCTIONS` | `on` | The safety rules sent to the model when a client connects. `off` leaves them out. |
| `PSU_ENABLE_SEND_RAW` | off | Set to `1` to enable arbitrary SCPI for operator diagnostics only |

## Claude Desktop / Claude Code Setup

Add to your `.mcp.json`:

```json
{
  "mcpServers": {
    "psu": {
      "command": "uv",
      "args": ["run", "siglent-spd-mcp"],
      "cwd": "/path/to/siglent-spd-mcp",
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
export PSU_IP=192.168.1.200
export PSU_MCP_TOKEN="$(openssl rand -hex 32)"
uv run siglent-spd-mcp --transport http --host 0.0.0.0 --port 8000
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
claude mcp add --transport http psu http://bench-pi.lan:8000/mcp \
  --header "Authorization: Bearer $PSU_MCP_TOKEN"
```

Several clients can connect at once. PSU access is serialised, so commands from different
sessions never interleave.

## By hand, without an MCP client

Everything here works from a terminal. To try it without a supply, start the mock first
(`uv run python -m siglent_spd_mcp.mock_psu`, then `PSU_IP=127.0.0.1`).

### 1. Check that the supply answers

SCPI is plain text on TCP port 5025, one command per line:

```bash
printf '*IDN?\n' | nc -w 1 192.168.1.200 5025
# Siglent Technologies,SPD1168X,<serial>,<firmware>
```

No answer: check the cable, the supply's LAN settings (front panel) and that nothing else
holds the connection.

### 2. Check that the server answers

Start it over HTTP on this machine, with a token:

```bash
export PSU_IP=192.168.1.200
export PSU_MCP_TOKEN="$(openssl rand -hex 32)"
uv run siglent-spd-mcp --transport http --port 8000
```

In a second terminal (same `PSU_MCP_TOKEN`), open a session and call a tool with `curl`:

```bash
URL=http://127.0.0.1:8000/mcp
H=(-H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream'
   -H "Authorization: Bearer $PSU_MCP_TOKEN")

# open a session; the server answers with an Mcp-Session-Id header
SID=$(curl -s -D - -o /dev/null "${H[@]}" -X POST $URL -d '{"jsonrpc":"2.0","id":1,"method":"initialize",
  "params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"curl","version":"0"}}}' \
  | awk 'tolower($1)=="mcp-session-id:"{print $2}' | tr -d '\r')
curl -s "${H[@]}" -H "Mcp-Session-Id: $SID" -X POST $URL -d '{"jsonrpc":"2.0","method":"notifications/initialized"}'

# call a tool: idn, status and measure only read
curl -s "${H[@]}" -H "Mcp-Session-Id: $SID" -X POST $URL \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"idn","arguments":{}}}'
# data: {"jsonrpc":"2.0","id":2,"result":{"content":[{"type":"text","text":"Siglent Technologies,SPD1168X,..."}],"isError":false}}
```

A request without the token gets `401`. Other tools take their arguments the same way, for
example `{"name":"set_voltage","arguments":{"channel":1,"voltage":3.3}}`; `tools/list` (same
shape as `tools/call`, no `params`) returns every tool with its arguments.

### 3. Use the supply without the server

From the front panel, or with SCPI directly. The commands the server itself uses:

| Do | Command |
|---|---|
| Identify | `*IDN?` |
| Read the set voltage / current limit | `CH1:VOLTage?` / `CH1:CURRent?` |
| Set them | `CH1:VOLTage 3.3` / `CH1:CURRent 0.5` |
| Output on / off | `OUTPut CH1,ON` / `OUTPut CH1,OFF` |
| Measure | `MEASure:VOLTage?` / `MEASure:CURRent?` / `MEASure:POWEr?` |
| Status (hex bit field: output, CV/CC) | `SYSTem:STATus?` |
| Error queue | `SYSTem:ERRor?` |
| Select a channel (two-channel models) | `INSTrument CH2` |

```python
import socket

psu = socket.create_connection(("192.168.1.200", 5025), timeout=3)

def send(cmd):
    psu.sendall((cmd + "\n").encode())      # end each command with a newline

def ask(cmd):
    send(cmd)
    return psu.makefile().readline().strip()

print(ask("*IDN?"))
print(ask("CH1:VOLTage?"), ask("CH1:CURRent?"))   # look before switching anything on
```

Only one program should talk to the supply at a time: stop the server (or leave its tools
alone) while you send commands yourself.

**With raw SCPI nothing checks what you send.** What the server does for its clients, and you
then have to do yourself:

- Decide the highest voltage and current the connected board tolerates, and set the current
  limit before the voltage.
- Read the setpoints back (`CH1:VOLTage?`, `CH1:CURRent?`) before `OUTPut CH1,ON`: the supply
  keeps its last setpoints, which may be from another board.
- Raise the voltage in steps when the load is unknown, and watch `MEASure:CURRent?`.
- Confirm the output is off after `OUTPut CH1,OFF` (`SYSTem:STATus?`, or the front panel).
- Nothing switches the output off for you: the server's run deadline does not exist here.

### 4. Remove it

Stop the server (Ctrl-C, or stop the service that runs it), remove it from the MCP client
(`claude mcp remove psu`, or delete its entry in `.mcp.json`) and delete the `siglent-spd-mcp`
folder; the Python environment lives inside it (`.venv`). Nothing else is installed. The
supply keeps no trace of the server apart from its last setpoints.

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

**Rules for the model.** When a client connects, the server also sends short safety rules: ask
the user before `output_on`, read the limits first, raise the voltage in steps with an unknown
load, and don't work around a refusal. They are guidance: a client may ignore them, and the
server can't check that anyone was asked. Set `PSU_SAFETY_INSTRUCTIONS=off` to leave them out,
for example when a script runs the supply. Everything above is enforced in code either way.

## Status decoding

`SYSTem:STATus?` returns a hex bit field. It's decoded into output on/off and CV/CC mode per
channel (plus 2-/4-wire sense on the SPD1000X series), following the bit layout in Siglent's
programming guides. The raw value is always included.

## What has been tested on hardware

On a **Siglent SPD1168X**, firmware 2.1.2.12R2, over LAN:

| Tested | Result |
|---|---|
| Identity, status, setpoints and measurements | Pass |
| Output on at 1.0 V with a 50 mA limit, no load | Measured 1.001 V |
| Output on / off as decoded from the status bits | Matches the instrument |
| Run deadline: the watchdog switches the output off and confirms it | Off 3.58 s after a 3 s run |
| Shutdown confirmed at start-up; setpoints restored after a run | Pass |

**Not tested on hardware:** the CC bit of the status field with the supply in constant
current (no load was connected), 4-wire sense, presets, and every model other than the
SPD1168X. Everything else is tested against the mock supply only.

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
python -m siglent_spd_mcp.mock_psu

# In another terminal
export PSU_IP=127.0.0.1
siglent-spd-mcp
```

## Development

```bash
uv sync --extra dev    # or: pip install -e ".[dev]"
uv run pytest -v       # runs against the mock supply, no hardware needed
uv run ruff check src/ tests/
uv run ruff format --check src/ tests/
```

## Architecture

```
Claude / MCP client
        |  MCP protocol (stdio, or streamable HTTP at /mcp)
siglent_spd_mcp.server        <- tool definitions + safety checks
        |  Python function calls
siglent_spd_mcp.psu           <- TCP socket, SCPI helpers, safety layer
        |  SCPI over TCP/IP (port 5025)
Power Supply          <- 192.168.x.x
```

## Contributing, security, changes

- [CONTRIBUTING.md](CONTRIBUTING.md): how to report a problem, run the tests and the mock.
- [SECURITY.md](SECURITY.md): what the server protects against and what it does not.
- [CHANGELOG.md](CHANGELOG.md).

## Acknowledgements

The server skeleton (the stdio start, tool registration and the wrapper that spaces out
instrument calls) was taken from [rigol-mcp](https://github.com/erebusnz/rigol-mcp) by Stig
Manning, MIT licensed; see [NOTICE.md](NOTICE.md).

## Related Projects

- [rigol-mcp](https://github.com/erebusnz/rigol-mcp): MCP server for Rigol DS1000Z, DHO and MHO oscilloscopes

## License

MIT, see [LICENSE](LICENSE).
