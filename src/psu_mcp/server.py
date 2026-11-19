"""PSU MCP server — Siglent SPD power supply control for Claude."""

import argparse
import asyncio
import contextlib
import datetime
import hmac
import json
import logging
import os
import sys
import time

import mcp.types as types
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager

from psu_mcp import psu
from psu_mcp.psu import PSUError, SafetyError

server = Server("psu-mcp")

_psu_lock = asyncio.Lock()
_last_call_time: float = 0.0
_MIN_INTERVAL = 0.1  # 100 ms — SPD1168X needs time between commands


def _with_reconnect(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except (ConnectionError, OSError, TimeoutError):
        psu.invalidate_connection()
        return fn(*args, **kwargs)


async def _call(fn, *args, **kwargs):
    """Call fn with serialisation, rate limiting, and auto-reconnect.

    The blocking socket I/O runs in a worker thread so the event loop stays free
    to serve other HTTP sessions; the lock keeps PSU access strictly sequential.
    """
    global _last_call_time
    async with _psu_lock:
        elapsed = time.monotonic() - _last_call_time
        if elapsed < _MIN_INTERVAL:
            await asyncio.sleep(_MIN_INTERVAL - elapsed)
        try:
            return await asyncio.to_thread(_with_reconnect, fn, *args, **kwargs)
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
                "the front panel or by a preset). Outputs switch off automatically after "
                "PSU_AUTO_OFF_MINUTES without any tool calls (see status)."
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


# --- Auto-off watchdog ---

log = logging.getLogger("psu_mcp")

DEFAULT_AUTO_OFF_MINUTES = 30.0


def _auto_off_seconds_from_env() -> float:
    raw = os.environ.get("PSU_AUTO_OFF_MINUTES", str(DEFAULT_AUTO_OFF_MINUTES))
    try:
        minutes = float(raw)
    except ValueError:
        raise SystemExit(f"PSU_AUTO_OFF_MINUTES must be a number, got {raw!r}") from None
    return max(minutes, 0.0) * 60


class AutoOff:
    """Switch all outputs off after a period without MCP activity.

    Protects against a session that dies, or is forgotten, with the output on. Any tool
    call counts as activity. It fires once per idle period; new activity re-arms it.
    """

    def __init__(self, timeout_s: float):
        self.timeout_s = timeout_s
        self.last_activity = time.monotonic()
        self.tripped = False
        self.last_fired: str | None = None  # ISO timestamp, survives re-arming

    @property
    def enabled(self) -> bool:
        return self.timeout_s > 0

    def touch(self) -> None:
        self.last_activity = time.monotonic()
        self.tripped = False

    def seconds_left(self) -> float | None:
        if not self.enabled or self.tripped:
            return None
        return max(0.0, self.timeout_s - (time.monotonic() - self.last_activity))

    def info(self) -> dict:
        left = self.seconds_left()
        return {
            "enabled": self.enabled,
            "timeout_minutes": round(self.timeout_s / 60, 2),
            "seconds_until_off": None if left is None else round(left),
            "tripped": self.tripped,
            "last_fired": self.last_fired,
        }

    async def check(self) -> bool:
        """Switch outputs off if the idle timeout has passed. Returns True if it fired."""
        if self.seconds_left() != 0.0:
            return False
        channels = await _call(psu.all_outputs_off)
        self.tripped = True
        self.last_fired = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        log.warning(
            "Auto-off: no MCP activity for %g min, switched output(s) %s off",
            round(self.timeout_s / 60, 2),
            channels,
        )
        return True

    async def run(self) -> None:
        """Background loop. Errors (e.g. PSU unreachable) are logged and retried."""
        if not self.enabled:
            return
        interval = min(5.0, max(self.timeout_s / 4, 0.05))
        while True:
            await asyncio.sleep(interval)
            try:
                await self.check()
            except Exception as e:  # keep the watchdog alive whatever happens
                log.error("Auto-off check failed, will retry: %s", e)


auto_off = AutoOff(DEFAULT_AUTO_OFF_MINUTES * 60)


def configure_auto_off() -> AutoOff:
    """Create the watchdog from PSU_AUTO_OFF_MINUTES."""
    global auto_off
    auto_off = AutoOff(_auto_off_seconds_from_env())
    return auto_off


@contextlib.asynccontextmanager
async def _auto_off_running():
    task = asyncio.create_task(auto_off.run())
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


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
        "auto_off": auto_off.info(),
    }


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[types.ContentBlock]:
    return await _dispatch_safe(name, arguments)


async def _dispatch_safe(name: str, arguments: dict) -> list[types.ContentBlock]:
    """Run a tool, turning safety and PSU errors into text the model can read."""
    auto_off.touch()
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


# --- Transports ---

_LOOPBACK = {"127.0.0.1", "localhost", "::1"}
_WILDCARD = {"0.0.0.0", "::", ""}


def _host_patterns(hosts) -> list[str]:
    """Host header patterns (any port) for the given names or addresses."""
    patterns = []
    for host in hosts:
        host = host.strip().lower()
        if not host:
            continue
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"  # IPv6 literal, as it appears in a Host header
        patterns += [host, f"{host}:*"]  # without a port (80/443) and with any port
    return patterns


def dns_rebinding_settings(bind_host: str, extra_hosts=()):
    """Host/Origin checks for a server that runs without a token.

    Without a token, a web page in a browser on the same machine could reach the server
    through DNS rebinding (its own name resolving to 127.0.0.1), so only requests addressed
    to the loopback names, the bind address and any extra names are accepted. With a token
    this isn't needed: the page can't know it, and a reverse proxy in front may pass any Host.
    """
    from mcp.server.transport_security import TransportSecuritySettings

    names = set(_LOOPBACK) | set(extra_hosts)
    if bind_host not in _WILDCARD:
        names.add(bind_host)
    hosts = _host_patterns(sorted(names))
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=hosts,
        allowed_origins=[f"http://{h}" for h in hosts] + [f"https://{h}" for h in hosts],
    )


async def _run_stdio() -> None:
    async with _auto_off_running(), stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def _require_bearer(app, token: str):
    """ASGI wrapper that rejects requests without ``Authorization: Bearer <token>``."""
    expected = token.encode()

    def authorized(header: bytes) -> bool:
        scheme, _, credentials = header.partition(b" ")
        # The scheme is case-insensitive (RFC 7235); the token is compared in constant time.
        return scheme.lower() == b"bearer" and hmac.compare_digest(credentials.strip(), expected)

    async def wrapped(scope, receive, send):
        if scope["type"] == "http":
            provided = dict(scope["headers"]).get(b"authorization", b"")
            if not authorized(provided):
                await send(
                    {
                        "type": "http.response.start",
                        "status": 401,
                        "headers": [
                            (b"content-type", b"text/plain"),
                            (b"www-authenticate", b"Bearer"),
                        ],
                    }
                )
                await send({"type": "http.response.body", "body": b"Unauthorized\n"})
                return
        await app(scope, receive, send)

    return wrapped


class _ASGIEndpoint:
    """Wrap an ASGI callable so Starlette's Route treats it as an app, not a view."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        await self.app(scope, receive, send)


def build_http_app(token: str | None = None, bind_host: str = "127.0.0.1", extra_hosts=()):
    """Starlette app serving the MCP server over streamable HTTP at ``/mcp``.

    Without a token, requests must be addressed to a loopback name, the bind address or one
    of ``extra_hosts`` (DNS-rebinding protection, see ``dns_rebinding_settings``).
    """
    from starlette.applications import Starlette
    from starlette.routing import Route

    security = None if token else dns_rebinding_settings(bind_host, extra_hosts)
    session_manager = StreamableHTTPSessionManager(app=server, security_settings=security)

    handler = session_manager.handle_request
    if token:
        handler = _require_bearer(handler, token)

    @contextlib.asynccontextmanager
    async def lifespan(_app):
        async with session_manager.run(), _auto_off_running():
            yield

    return Starlette(routes=[Route("/mcp", endpoint=_ASGIEndpoint(handler))], lifespan=lifespan)


def check_http_exposure(host: str, token: str | None, allow_no_auth: bool) -> None:
    """Refuse to expose PSU control on the network without a token."""
    if host not in _LOOPBACK and not token and not allow_no_auth:
        raise SystemExit(
            f"Refusing to serve on {host} without authentication: anyone on the network "
            "could control the power supply. Set PSU_MCP_TOKEN (clients send it as "
            "'Authorization: Bearer <token>'), or pass --allow-no-auth if you really mean it."
        )


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    env = os.environ
    parser = argparse.ArgumentParser(prog="psu-mcp", description=__doc__)
    parser.add_argument(
        "--transport",
        choices=["stdio", "http"],
        default=env.get("PSU_MCP_TRANSPORT", "stdio"),
        help="stdio (default, started by the MCP client) or http (streamable HTTP at /mcp)",
    )
    parser.add_argument("--host", default=env.get("PSU_MCP_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(env.get("PSU_MCP_PORT", "8000")))
    parser.add_argument(
        "--allow-no-auth",
        action="store_true",
        default=env.get("PSU_MCP_ALLOW_NO_AUTH", "") == "1",
        help="allow serving on a non-loopback address without PSU_MCP_TOKEN",
    )
    parser.add_argument(
        "--allowed-hosts",
        default=env.get("PSU_MCP_ALLOWED_HOSTS", ""),
        help="without a token: extra host names clients may use in the URL (comma-separated)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    # stderr only: in stdio mode, stdout carries the MCP protocol.
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    configure_auto_off()
    if args.transport == "stdio":
        asyncio.run(_run_stdio())
        return

    import uvicorn

    token = os.environ.get("PSU_MCP_TOKEN") or None
    check_http_exposure(args.host, token, args.allow_no_auth)
    extra_hosts = [h for h in args.allowed_hosts.split(",") if h.strip()]
    if not token:
        allowed = ", ".join(dns_rebinding_settings(args.host, extra_hosts).allowed_hosts)
        print(f"No token set: accepting requests addressed to {allowed}", file=sys.stderr)
    app = build_http_app(token, bind_host=args.host, extra_hosts=extra_hosts)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
