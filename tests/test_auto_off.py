"""Tests for the auto-off watchdog, against the mock PSU."""

import asyncio
import json
import time

import pytest

from siglent_spd_mcp import psu, server


@pytest.fixture()
def short_auto_off(monkeypatch):
    """A 0.3 s watchdog installed as the server's auto-off."""
    watchdog = server.AutoOff(0.3)
    monkeypatch.setattr(server, "auto_off", watchdog)
    return watchdog


async def test_fires_after_idle_timeout(mock_server, mock_state, short_auto_off):
    psu.set_output(1, True)
    short_auto_off.start()
    assert await short_auto_off.check() is False  # not idle long enough yet
    await asyncio.sleep(0.35)
    assert await short_auto_off.check() is True
    assert mock_state["ch1_output"] is False
    assert short_auto_off.tripped is True
    assert short_auto_off.last_fired is not None


async def test_status_preserves_trip_and_same_run_cannot_extend(mock_server, short_auto_off):
    short_auto_off.start()
    first_deadline = short_auto_off.deadline
    short_auto_off.start(0.3)
    assert short_auto_off.deadline == first_deadline
    short_auto_off.deadline = time.monotonic() - 1
    assert await short_auto_off.check()
    info = json.loads((await server._dispatch_safe("status", {})).content[0].text)["auto_off"]
    assert info["tripped"] is True
    assert info["last_fired"] == short_auto_off.last_fired
    short_auto_off.start()
    assert short_auto_off.tripped is False
    assert short_auto_off.last_fired == info["last_fired"]


async def test_read_only_polling_does_not_extend_run(mock_server, mock_state, monkeypatch):
    watchdog = server.AutoOff(30)
    monkeypatch.setattr(server, "auto_off", watchdog)
    await server._dispatch_safe("output_on", {"duration_seconds": 10})
    assert mock_state["ch1_output"] is True
    original = watchdog.deadline
    for name in ("status", "measure", "get_channel", "idn"):
        await server._dispatch_safe(name, {})
    assert watchdog.deadline == original
    watchdog.deadline = time.monotonic() - 1
    assert await watchdog.check()
    assert mock_state["ch1_output"] is False
    assert not await watchdog.check()


async def test_switches_all_channels_off(mock_server_2ch, mock_state, short_auto_off):
    psu.set_output(1, True)
    psu.set_output(2, True)
    short_auto_off.start()
    await asyncio.sleep(0.35)
    await short_auto_off.check()
    assert mock_state["ch1_output"] is False
    assert mock_state["ch2_output"] is False


async def test_disabled_never_fires(mock_server, mock_state, monkeypatch):
    watchdog = server.AutoOff(0)
    psu.set_output(1, True)
    assert watchdog.enabled is False
    assert watchdog.seconds_left() is None
    assert await watchdog.check() is False
    assert mock_state["ch1_output"] is True


async def test_background_loop_switches_off(mock_server, mock_state, short_auto_off):
    psu.set_output(1, True)
    short_auto_off.start()
    async with server._auto_off_running():
        await asyncio.sleep(0.6)
    assert mock_state["ch1_output"] is False


async def test_background_loop_survives_errors(
    mock_server, mock_state, short_auto_off, monkeypatch
):
    calls = {"n": 0}
    real = psu.all_outputs_off

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionError("PSU unreachable")
        return real()

    monkeypatch.setattr(psu, "all_outputs_off", flaky)
    psu.set_output(1, True)
    short_auto_off.start()
    async with server._auto_off_running():
        await asyncio.sleep(0.8)
    assert calls["n"] >= 2
    assert mock_state["ch1_output"] is False


async def test_status_reports_auto_off(mock_server, short_auto_off):
    info = json.loads((await server._dispatch_safe("status", {})).content[0].text)
    assert info["auto_off"]["enabled"] is True
    assert info["auto_off"]["tripped"] is False
    assert info["auto_off"]["seconds_until_off"] is None


class TestConfig:
    def test_default_30_minutes(self, monkeypatch):
        monkeypatch.delenv("PSU_AUTO_OFF_MINUTES", raising=False)
        assert server._auto_off_seconds_from_env() == 30 * 60

    def test_zero_disables(self, monkeypatch):
        monkeypatch.setenv("PSU_AUTO_OFF_MINUTES", "0")
        assert server.AutoOff(server._auto_off_seconds_from_env()).enabled is False

    def test_fractional_minutes(self, monkeypatch):
        monkeypatch.setenv("PSU_AUTO_OFF_MINUTES", "1.5")
        assert server._auto_off_seconds_from_env() == 90

    def test_invalid_value(self, monkeypatch):
        monkeypatch.setenv("PSU_AUTO_OFF_MINUTES", "soon")
        with pytest.raises(SystemExit, match="must be a number"):
            server._auto_off_seconds_from_env()


async def test_startup_requires_confirmed_shutdown(mock_server, mock_state, monkeypatch):
    watchdog = server.AutoOff(30, shutdown_on_start=True)
    monkeypatch.setattr(server, "auto_off", watchdog)
    psu.set_output(1, True)
    refused = await server._dispatch_safe("output_on", {})
    assert refused.isError and watchdog.startup_pending
    assert await watchdog.check()
    assert not watchdog.startup_pending and not mock_state["ch1_output"]
    enabled = await server._dispatch_safe("output_on", {"duration_seconds": 15})
    assert not enabled.isError and watchdog.run_active
