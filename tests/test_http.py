"""Tests for the streamable HTTP transport, against the mock PSU."""

import contextlib
import json
import socket
import threading
import time

import httpx
import pytest
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from siglent_spd_mcp import server

TOKEN = "test-token"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _serve(token: str | None):
    port = _free_port()
    config = uvicorn.Config(
        server.build_http_app(token), host="127.0.0.1", port=port, log_level="warning"
    )
    srv = uvicorn.Server(config)
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)

    def stop():
        srv.should_exit = True
        thread.join(timeout=5)

    return f"http://127.0.0.1:{port}/mcp", stop


@pytest.fixture()
def http_server(mock_server):
    url, stop = _serve(TOKEN)
    yield url
    stop()


@pytest.fixture()
def http_server_no_token(mock_server):
    url, stop = _serve(None)
    yield url
    stop()


@contextlib.asynccontextmanager
async def _session(url: str, headers: dict):
    async with (
        httpx.AsyncClient(headers=headers, timeout=30) as http,
        streamable_http_client(url, http_client=http) as (read, write, _),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        yield session


async def _session_call(url: str, headers: dict, name: str, args: dict | None = None) -> str:
    async with _session(url, headers) as session:
        result = await session.call_tool(name, args or {})
        return result.content[0].text


async def test_list_tools_over_http(http_server):
    async with _session(http_server, {"Authorization": f"Bearer {TOKEN}"}) as session:
        names = {t.name for t in (await session.list_tools()).tools}
    assert {"status", "set_voltage", "output_on", "output_off"} <= names


async def test_status_over_http(http_server):
    text = await _session_call(http_server, {"Authorization": f"Bearer {TOKEN}"}, "status")
    info = json.loads(text)
    assert info["model"] == "SPD1168X"


async def test_safety_block_over_http(http_server):
    text = await _session_call(
        http_server, {"Authorization": f"Bearer {TOKEN}"}, "set_voltage", {"voltage": 20.0}
    )
    assert text.startswith("SAFETY BLOCK:")


def test_missing_token_rejected(http_server):
    response = httpx.post(http_server, json={})
    assert response.status_code == 401


def test_wrong_token_rejected(http_server):
    response = httpx.post(http_server, json={}, headers={"Authorization": "Bearer nope"})
    assert response.status_code == 401


async def test_no_token_configured_allows_access(http_server_no_token):
    text = await _session_call(http_server_no_token, {}, "idn")
    assert "SPD1168X" in text


class TestExposureGuard:
    def test_loopback_without_token_ok(self):
        server.check_http_exposure("127.0.0.1", None, False)
        server.check_http_exposure("localhost", None, False)

    def test_network_without_token_refused(self):
        with pytest.raises(SystemExit, match="without authentication"):
            server.check_http_exposure("0.0.0.0", None, False)

    def test_network_with_token_ok(self):
        server.check_http_exposure("0.0.0.0", "secret", False)

    def test_network_without_token_explicit_opt_out(self):
        server.check_http_exposure("0.0.0.0", None, True)


class TestArgs:
    def test_defaults(self, monkeypatch):
        for var in (
            "PSU_MCP_TRANSPORT",
            "PSU_MCP_HOST",
            "PSU_MCP_PORT",
            "PSU_MCP_ALLOW_NO_AUTH",
            "PSU_MCP_ALLOWED_HOSTS",
        ):
            monkeypatch.delenv(var, raising=False)
        args = server._parse_args([])
        assert (args.transport, args.host, args.port, args.allow_no_auth) == (
            "stdio",
            "127.0.0.1",
            8000,
            False,
        )

    def test_env(self, monkeypatch):
        monkeypatch.setenv("PSU_MCP_TRANSPORT", "http")
        monkeypatch.setenv("PSU_MCP_HOST", "0.0.0.0")
        monkeypatch.setenv("PSU_MCP_PORT", "8101")
        args = server._parse_args([])
        assert (args.transport, args.host, args.port) == ("http", "0.0.0.0", 8101)

    def test_cli_overrides_env(self, monkeypatch):
        monkeypatch.setenv("PSU_MCP_TRANSPORT", "http")
        args = server._parse_args(["--transport", "stdio"])
        assert args.transport == "stdio"


ACCEPT = "application/json, text/event-stream"


def test_no_token_refuses_foreign_host(http_server_no_token):
    # DNS rebinding: a page on attacker.example resolving to 127.0.0.1 sends its own Host.
    response = httpx.post(
        http_server_no_token, json={}, headers={"Host": "attacker.example:8000", "Accept": ACCEPT}
    )
    assert response.status_code == 421


def test_no_token_refuses_foreign_origin(http_server_no_token):
    response = httpx.post(
        http_server_no_token,
        json={},
        headers={"Origin": "http://attacker.example", "Accept": ACCEPT},
    )
    assert response.status_code == 403


def test_token_accepts_proxy_host(http_server):
    # Behind a reverse proxy the Host is the proxy's name; the token is the check.
    response = httpx.post(
        http_server,
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        headers={"Host": "bench-pi.lan", "Authorization": f"Bearer {TOKEN}", "Accept": ACCEPT},
    )
    assert response.status_code not in (401, 403, 421)


class TestRebindingSettings:
    def test_loopback_and_bind_host(self):
        s = server.dns_rebinding_settings("192.168.1.5")
        assert {"127.0.0.1:*", "localhost:*", "[::1]:*", "192.168.1.5:*", "localhost"} <= set(
            s.allowed_hosts
        )
        assert "http://localhost:*" in s.allowed_origins

    def test_wildcard_bind_adds_nothing(self):
        assert "0.0.0.0:*" not in server.dns_rebinding_settings("0.0.0.0").allowed_hosts

    def test_extra_hosts(self):
        s = server.dns_rebinding_settings("0.0.0.0", ["bench-pi.lan", "fe80::1"])
        assert {"bench-pi.lan:*", "[fe80::1]:*"} <= set(s.allowed_hosts)


INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"},
    },
}


def _client(app, host):
    from starlette.testclient import TestClient

    return TestClient(app, base_url=f"http://{host}")


class TestHostCheck:
    @pytest.mark.parametrize(
        "host", ["localhost", "localhost:8000", "127.0.0.1:8000", "[::1]:8000"]
    )
    def test_loopback_accepted(self, host):
        with _client(server.build_http_app(None), "localhost") as client:
            response = client.post("/mcp", json=INIT, headers={"Accept": ACCEPT, "Host": host})
        assert response.status_code == 200, response.text

    @pytest.mark.parametrize("host", ["bench-pi.lan", "bench-pi.lan:8000", "BENCH-PI.lan"])
    def test_allowed_host_with_or_without_port(self, host):
        app = server.build_http_app(None, bind_host="0.0.0.0", extra_hosts=["Bench-Pi.LAN"])
        with _client(app, host) as client:
            response = client.post("/mcp", json=INIT, headers={"Accept": ACCEPT})
        assert response.status_code == 200, response.text

    def test_wildcard_bind_refuses_lan_address(self):
        app = server.build_http_app(None, bind_host="0.0.0.0")
        with _client(app, "192.168.1.5:8000") as client:
            response = client.post("/mcp", json=INIT, headers={"Accept": ACCEPT})
        assert response.status_code == 421

    @pytest.mark.parametrize("method", ["GET", "DELETE"])
    def test_foreign_host_refused_on_open_session(self, method):
        # A rebinding page that learned a session id still can't use it from its own Host.
        with _client(server.build_http_app(None), "localhost:8000") as client:
            opened = client.post("/mcp", json=INIT, headers={"Accept": ACCEPT})
            session = opened.headers["mcp-session-id"]
            response = client.request(
                method,
                "/mcp",
                headers={
                    "Host": "attacker.example:8000",
                    "Accept": "text/event-stream",
                    "mcp-session-id": session,
                },
            )
        assert response.status_code == 421


class TestBearer:
    def test_scheme_case_insensitive(self):
        app = server.build_http_app("secret")
        with _client(app, "bench-pi.lan") as client:
            response = client.post(
                "/mcp", json=INIT, headers={"Accept": ACCEPT, "Authorization": "bearer secret"}
            )
        assert response.status_code == 200, response.text

    def test_token_alone_refused(self):
        app = server.build_http_app("secret")
        with _client(app, "bench-pi.lan") as client:
            response = client.post(
                "/mcp", json=INIT, headers={"Accept": ACCEPT, "Authorization": "secret"}
            )
        assert response.status_code == 401
