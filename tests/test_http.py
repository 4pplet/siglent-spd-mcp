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

from psu_mcp import server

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
        for var in ("PSU_MCP_TRANSPORT", "PSU_MCP_HOST", "PSU_MCP_PORT", "PSU_MCP_ALLOW_NO_AUTH"):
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
