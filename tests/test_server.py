"""Tests for the MCP tool layer against the mock server."""

import json

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from siglent_spd_mcp import server


async def _call(name: str, arguments: dict | None = None) -> str:
    result = await server._dispatch_safe(name, arguments or {})
    return result.content[0].text


async def test_status_reports_model_and_limits(mock_server):
    info = json.loads(await _call("status"))
    assert info["model"] == "SPD1168X"
    assert info["channels"] == 1
    assert info["safety_limits"]["max_voltage"] == 16.0
    assert info["status"]["channels"]["1"]["output"] is False


async def test_channel_defaults_to_1(mock_server):
    assert "CH1 voltage set to 3.3V" in await _call("set_voltage", {"voltage": 3.3})


async def test_channel2_on_single_channel_is_error_text(mock_server):
    text = await _call("set_voltage", {"channel": 2, "voltage": 3.3})
    assert text.startswith("ERROR:")
    assert "SPD1168X" in text


async def test_safety_block_text(mock_server):
    text = await _call("set_voltage", {"voltage": 20.0})
    assert text.startswith("SAFETY BLOCK:")


async def test_output_on_refused_text(mock_server, mock_state, monkeypatch):
    monkeypatch.setenv("PSU_MAX_VOLTAGE", "5")
    mock_state["ch1_voltage"] = 12.0
    text = await _call("output_on")
    assert text.startswith("SAFETY BLOCK:")
    assert mock_state["ch1_output"] is False


async def test_output_on_reports_measurements(mock_server):
    await _call("set_voltage", {"voltage": 5.0})
    await _call("set_current", {"current": 1.0})
    text = await _call("output_on")
    assert text.startswith("CH1 output ON")
    assert '"mode": "CV"' in text


async def test_recall_preset_json(mock_server):
    await _call("save_preset", {"slot": 1})
    data = json.loads(await _call("recall_preset", {"slot": 1}))
    assert data["outputs"] == "off"


async def test_raw_scpi_is_opt_in(monkeypatch):
    monkeypatch.delenv("PSU_ENABLE_SEND_RAW", raising=False)
    assert "send_raw" not in {tool.name for tool in await server.list_tools()}
    reply = await _call("send_raw", {"command": "*IDN?"})
    assert reply.startswith("SAFETY BLOCK:")


async def test_off_requires_instrument_confirmation(mock_server, mock_state, monkeypatch):
    mock_state["ch1_output"] = True
    monkeypatch.setattr(server.psu, "set_output", lambda channel, state: None)
    result = await server._dispatch_safe("output_off", {})
    assert result.isError
    assert "still reports output ON" in result.content[0].text


@pytest.fixture
def instructions(monkeypatch):
    """Configure from the given setting; put the server back afterwards."""
    monkeypatch.setattr(server.server, "instructions", server.server.instructions)

    def configure(value: str | None):
        if value is None:
            monkeypatch.delenv("PSU_SAFETY_INSTRUCTIONS", raising=False)
        else:
            monkeypatch.setenv("PSU_SAFETY_INSTRUCTIONS", value)
        server.configure_instructions()

    return configure


async def _received_by_client() -> str | None:
    async with create_connected_server_and_client_session(server.server) as session:
        return (await session.initialize()).instructions


@pytest.mark.parametrize("value", [None, "", "on", "1", "TRUE"])
async def test_client_gets_the_safety_rules_by_default(instructions, value):
    instructions(value)
    text = await _received_by_client()
    assert "Before output_on" in text
    assert "wait for their yes" in text


@pytest.mark.parametrize("value", ["off", "0", "false", "No"])
async def test_safety_rules_can_be_turned_off(instructions, value):
    instructions(value)
    assert await _received_by_client() is None


def test_a_typo_does_not_turn_the_safety_rules_off(instructions):
    with pytest.raises(SystemExit, match="must be on or off"):
        instructions("offf")
    assert server.server.instructions == server.SAFETY_INSTRUCTIONS


async def test_limits_hold_with_the_safety_rules_off(instructions, mock_server, mock_state):
    instructions("off")
    mock_state["ch1_voltage"] = 20.0
    assert (await _call("output_on")).startswith("SAFETY BLOCK:")
    assert mock_state["ch1_output"] is False
    assert "send_raw" not in {tool.name for tool in await server.list_tools()}


def test_safety_rules_are_short_enough_to_arrive_whole():
    # Clients may cut long instructions short.
    assert len(server.SAFETY_INSTRUCTIONS) < 2000
