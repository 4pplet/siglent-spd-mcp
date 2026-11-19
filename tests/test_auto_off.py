"""Tests for the auto-off watchdog, against the mock PSU."""

import asyncio
import json

import pytest

from psu_mcp import psu, server


@pytest.fixture()
def short_auto_off(monkeypatch):
    """A 0.3 s watchdog installed as the server's auto-off."""
    watchdog = server.AutoOff(0.3)
    monkeypatch.setattr(server, "auto_off", watchdog)
    return watchdog


async def test_fires_after_idle_timeout(mock_server, mock_state, short_auto_off):
    psu.set_output(1, True)
    short_auto_off.touch()
    assert await short_auto_off.check() is False  # not idle long enough yet
    await asyncio.sleep(0.35)
    assert await short_auto_off.check() is True
    assert mock_state["ch1_output"] is False
    assert short_auto_off.tripped is True
    assert short_auto_off.last_fired is not None


async def test_last_fired_survives_rearm(mock_server, short_auto_off):
    await asyncio.sleep(0.35)
    await short_auto_off.check()
    fired = short_auto_off.last_fired
    info = json.loads((await server._dispatch_safe("status", {}))[0].text)  # re-arms
    assert info["auto_off"]["tripped"] is False
    assert info["auto_off"]["last_fired"] == fired


async def test_fires_only_once_per_idle_period(mock_server, mock_state, short_auto_off):
    await asyncio.sleep(0.35)
    assert await short_auto_off.check() is True
    psu.set_output(1, True)  # e.g. turned on from the front panel afterwards
    assert await short_auto_off.check() is False
    assert mock_state["ch1_output"] is True


async def test_activity_rearms_and_resets(mock_server, mock_state, short_auto_off):
    await asyncio.sleep(0.35)
    await short_auto_off.check()
    short_auto_off.touch()
    assert short_auto_off.tripped is False
    psu.set_output(1, True)
    await asyncio.sleep(0.2)
    short_auto_off.touch()  # activity before the timeout
    await asyncio.sleep(0.2)
    assert await short_auto_off.check() is False
    assert mock_state["ch1_output"] is True


async def test_tool_calls_count_as_activity(mock_server, short_auto_off):
    await asyncio.sleep(0.2)
    await server._dispatch_safe("idn", {})
    assert short_auto_off.seconds_left() > 0.25


async def test_switches_all_channels_off(mock_server_2ch, mock_state, short_auto_off):
    psu.set_output(1, True)
    psu.set_output(2, True)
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
    short_auto_off.touch()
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
    async with server._auto_off_running():
        await asyncio.sleep(0.8)
    assert calls["n"] >= 2
    assert mock_state["ch1_output"] is False


async def test_status_reports_auto_off(mock_server, short_auto_off):
    info = json.loads((await server._dispatch_safe("status", {}))[0].text)
    assert info["auto_off"]["enabled"] is True
    assert info["auto_off"]["tripped"] is False
    assert info["auto_off"]["seconds_until_off"] is not None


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
