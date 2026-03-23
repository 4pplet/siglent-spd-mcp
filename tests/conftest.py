"""Shared fixtures for psu-mcp tests."""

import asyncio
import socket
import threading
import time

import pytest

from psu_mcp import mock_psu
from psu_mcp.psu import _last_current, _last_voltage


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture()
def mock_server(monkeypatch):
    """Start a mock PSU server and configure env vars."""
    port = _free_port()
    monkeypatch.setenv("PSU_IP", "127.0.0.1")
    monkeypatch.setenv("PSU_PORT", str(port))

    loop = asyncio.new_event_loop()
    server = loop.run_until_complete(mock_psu.run_mock_server("127.0.0.1", port))

    def _serve():
        loop.run_until_complete(server.serve_forever())

    thread = threading.Thread(target=_serve, daemon=True)
    thread.start()

    for _ in range(50):
        try:
            s = socket.create_connection(("127.0.0.1", port), timeout=1)
            s.close()
            break
        except OSError:
            time.sleep(0.05)

    # Clear safety tracking state
    _last_voltage.clear()
    _last_current.clear()

    yield port

    from psu_mcp.psu import invalidate_connection

    invalidate_connection()
    server.close()
    loop.call_soon_threadsafe(loop.stop)
    thread.join(timeout=2)
    loop.close()
