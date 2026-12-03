"""Shared fixtures for the siglent-spd-mcp tests."""

import asyncio
import socket
import threading
import time

import pytest

from siglent_spd_mcp import mock_psu, psu


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_mock(monkeypatch, model: str):
    port = _free_port()
    monkeypatch.setenv("PSU_IP", "127.0.0.1")
    monkeypatch.setenv("PSU_PORT", str(port))
    limits = ("PSU_MAX_VOLTAGE", "PSU_MAX_CURRENT", "PSU_MAX_STEP_VOLTAGE", "PSU_MAX_STEP_CURRENT")
    for var in limits:
        monkeypatch.delenv(var, raising=False)

    loop = asyncio.new_event_loop()
    server = loop.run_until_complete(mock_psu.run_mock_server("127.0.0.1", port, model))

    # start_server() already accepts connections; the loop just has to run.
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()

    for _ in range(50):
        try:
            s = socket.create_connection(("127.0.0.1", port), timeout=1)
            s.close()
            break
        except OSError:
            time.sleep(0.05)

    # Forget the model and set points from any previous test
    psu.reset_state()

    async def _shutdown():
        # Runs inside the mock's loop: asyncio objects are not thread-safe, so the
        # server must be closed (and client handlers cancelled) from its own thread.
        server.close()
        tasks = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def _stop():
        psu.reset_state()
        asyncio.run_coroutine_threadsafe(_shutdown(), loop).result(timeout=2)
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=2)
        loop.close()

    return port, _stop


@pytest.fixture()
def mock_server(monkeypatch):
    """Mock Siglent SPD1168X (1 channel, 16 V / 8 A)."""
    port, stop = _start_mock(monkeypatch, "SPD1168X")
    yield port
    stop()


@pytest.fixture()
def mock_server_2ch(monkeypatch):
    """Mock Siglent SPD3303X (2 channels, 32 V / 3.2 A)."""
    port, stop = _start_mock(monkeypatch, "SPD3303X")
    yield port
    stop()


@pytest.fixture()
def mock_state():
    """Direct access to the mock's internal state, to simulate front-panel changes."""
    return mock_psu._state
