"""Tests for the PSU SCPI client against the mock server."""

import pytest

from siglent_spd_mcp import psu


class TestIdentification:
    def test_idn(self, mock_server):
        result = psu.idn()
        assert "Siglent" in result
        assert "SPD1168X" in result

    def test_system_version(self, mock_server):
        result = psu.system_version()
        assert "1999" in result

    def test_system_status_is_hex(self, mock_server):
        result = psu.system_status()
        assert result.startswith("0x")
        int(result, 16)


class TestModelDetection:
    def test_spd1168x(self, mock_server):
        model = psu.get_model()
        assert model.name == "SPD1168X"
        assert model.channels == 1
        assert model.max_voltage == 16.0
        assert model.max_current == 8.0

    def test_spd3303x(self, mock_server_2ch):
        model = psu.get_model()
        assert model.name == "SPD3303X"
        assert model.channels == 2

    def test_unknown_model_is_generic(self):
        model = psu.parse_model("ACME,PS9000,123,1.0")
        assert model.family == "generic"
        assert model.name == "PS9000"
        assert model.channels == 2


class TestChannels:
    def test_get_channel(self, mock_server):
        assert "CH1" in psu.get_channel()

    def test_channel2_rejected_on_single_channel(self, mock_server):
        with pytest.raises(psu.ChannelError, match="SPD1168X"):
            psu.select_channel(2)
        with pytest.raises(psu.ChannelError):
            psu.set_voltage(2, 3.3)
        with pytest.raises(psu.ChannelError):
            psu.output_on(2)

    def test_channel0_rejected(self, mock_server):
        with pytest.raises(psu.ChannelError):
            psu.set_output(0, False)

    def test_select_channel2_on_two_channel(self, mock_server_2ch):
        psu.select_channel(2)
        assert "CH2" in psu.get_channel()

    def test_set_voltage_ch2(self, mock_server_2ch):
        psu.set_voltage(2, 3.3)
        assert float(psu.get_voltage_set(2)) == pytest.approx(3.3, abs=0.01)


class TestVoltage:
    def test_set_voltage(self, mock_server):
        psu.set_voltage(1, 5.0)
        assert float(psu.get_voltage_set(1)) == pytest.approx(5.0, abs=0.01)

    def test_measure_voltage_output_off(self, mock_server):
        psu.set_voltage(1, 5.0)
        assert float(psu.measure_voltage(1)) == pytest.approx(0.0, abs=0.01)

    def test_measure_voltage_output_on(self, mock_server):
        psu.set_voltage(1, 5.0)
        psu.set_output(1, True)
        assert float(psu.measure_voltage(1)) == pytest.approx(5.0, abs=0.1)


class TestCurrent:
    def test_set_current(self, mock_server):
        psu.set_current(1, 1.5)
        assert float(psu.get_current_set(1)) == pytest.approx(1.5, abs=0.01)

    def test_measure_current_output_off(self, mock_server):
        psu.set_current(1, 1.0)
        assert float(psu.measure_current(1)) == pytest.approx(0.0, abs=0.01)

    def test_measure_current_output_on(self, mock_server):
        psu.set_current(1, 1.0)
        psu.set_output(1, True)
        assert float(psu.measure_current(1)) > 0.0


class TestOutput:
    def test_output_on_off(self, mock_server):
        psu.set_voltage(1, 3.3)
        psu.set_current(1, 0.5)
        psu.output_on(1)
        assert float(psu.measure_voltage(1)) > 0.0
        psu.set_output(1, False)
        assert float(psu.measure_voltage(1)) == pytest.approx(0.0, abs=0.01)

    def test_output_on_returns_setpoints(self, mock_server):
        psu.set_voltage(1, 3.3)
        psu.set_current(1, 0.5)
        result = psu.output_on(1)
        assert result["voltage_set"] == pytest.approx(3.3)
        assert result["within_limits"] is True

    def test_output_state(self, mock_server):
        assert psu.get_output_state(1) is False
        psu.set_output(1, True)
        assert psu.get_output_state(1) is True


class TestStatusDecode:
    def test_spd1000x_bits(self):
        result = psu.decode_status("0x0031", "SPD1000X")
        assert result["channels"][1] == {"mode": "CC", "output": True, "timer": False}
        assert result["sense"] == "4-wire"

    def test_spd1000x_idle(self):
        result = psu.decode_status("0x0000", "SPD1000X")
        assert result["channels"][1] == {"mode": "CV", "output": False, "timer": False}
        assert result["sense"] == "2-wire"

    def test_spd3303x_bits(self):
        # CH2 in CC (bit 1), CH1 output on (bit 4), CH2 timer (bit 7)
        result = psu.decode_status("0x0092", "SPD3303X")
        assert result["channels"][1] == {"mode": "CV", "output": True, "timer": False}
        assert result["channels"][2] == {"mode": "CC", "output": False, "timer": True}

    def test_unparseable_status(self):
        assert psu.decode_status("garbage", "SPD1000X") == {"raw": "garbage"}

    def test_generic_family_only_raw(self):
        assert psu.decode_status("0x10", "generic") == {"raw": "0x10"}

    def test_cc_mode_from_mock(self, mock_server):
        psu.set_voltage(1, 5.0)
        psu.set_current(1, 0.05)  # below the mock's 100 mA load → CC
        psu.output_on(1)
        assert psu.measure_all(1)["mode"] == "CC"

    def test_cv_mode_from_mock(self, mock_server):
        psu.set_voltage(1, 5.0)
        psu.set_current(1, 1.0)
        psu.output_on(1)
        data = psu.measure_all(1)
        assert data["mode"] == "CV"
        assert data["output"] is True


class TestPower:
    def test_measure_power(self, mock_server):
        psu.set_voltage(1, 5.0)
        psu.set_current(1, 1.0)
        psu.set_output(1, True)
        assert float(psu.measure_power(1)) > 0.0


class TestChannelState:
    def test_get_channel_state(self, mock_server):
        psu.set_voltage(1, 9.0)
        psu.set_current(1, 2.0)
        state = psu.get_channel_state(1)
        assert state["channel"] == 1
        for key in (
            "output",
            "mode",
            "voltage_set",
            "current_set",
            "voltage_actual",
            "current_actual",
            "power",
        ):
            assert key in state

    def test_measure_all(self, mock_server):
        psu.set_voltage(1, 5.0)
        psu.set_output(1, True)
        assert float(psu.measure_all(1)["voltage"]) > 0.0


class TestLimits:
    def test_default_limits_are_model_max(self, mock_server):
        assert psu.get_max_voltage() == 16.0
        assert psu.get_max_current() == 8.0

    def test_env_limit_capped_at_model_max(self, mock_server, monkeypatch):
        monkeypatch.setenv("PSU_MAX_VOLTAGE", "30")
        monkeypatch.setenv("PSU_MAX_CURRENT", "10")
        assert psu.get_max_voltage() == 16.0
        assert psu.get_max_current() == 8.0

    def test_env_limit_below_model_max(self, mock_server, monkeypatch):
        monkeypatch.setenv("PSU_MAX_VOLTAGE", "5")
        assert psu.get_max_voltage() == 5.0

    def test_voltage_above_model_max_rejected(self, mock_server):
        psu.set_voltage(1, 9.0)
        with pytest.raises(psu.SafetyError, match="exceeds safety limit 16.0V"):
            psu.set_voltage(1, 17.0)


class TestSafety:
    def test_voltage_exceeds_max(self, mock_server, monkeypatch):
        monkeypatch.setenv("PSU_MAX_VOLTAGE", "5")
        with pytest.raises(psu.SafetyError, match="exceeds safety limit"):
            psu.set_voltage(1, 6.0)

    def test_voltage_negative(self, mock_server):
        with pytest.raises(psu.SafetyError, match="negative"):
            psu.set_voltage(1, -1.0)

    def test_current_exceeds_max(self, mock_server, monkeypatch):
        monkeypatch.setenv("PSU_MAX_CURRENT", "3")
        with pytest.raises(psu.SafetyError, match="exceeds safety limit"):
            psu.set_current(1, 3.5)

    def test_current_negative(self, mock_server):
        with pytest.raises(psu.SafetyError, match="negative"):
            psu.set_current(1, -0.5)

    def test_voltage_step_limit(self, mock_server, monkeypatch):
        monkeypatch.setenv("PSU_MAX_STEP_VOLTAGE", "5")
        psu.set_voltage(1, 3.0)
        with pytest.raises(psu.SafetyError, match="step"):
            psu.set_voltage(1, 12.0)  # 9V step > 5V limit

    def test_voltage_step_within_limit(self, mock_server, monkeypatch):
        monkeypatch.setenv("PSU_MAX_STEP_VOLTAGE", "5")
        psu.set_voltage(1, 3.0)
        psu.set_voltage(1, 7.0)  # 4V step, within limit

    def test_current_step_limit(self, mock_server, monkeypatch):
        monkeypatch.setenv("PSU_MAX_STEP_CURRENT", "1")
        psu.set_current(1, 0.5)
        with pytest.raises(psu.SafetyError, match="step"):
            psu.set_current(1, 3.0)  # 2.5A step > 1A limit

    def test_first_step_checked_against_psu_setpoint(self, mock_server, mock_state, monkeypatch):
        """The first change after startup is step-checked against what the PSU is set to."""
        monkeypatch.setenv("PSU_MAX_STEP_VOLTAGE", "5")
        mock_state["ch1_voltage"] = 12.0  # set on the front panel
        with pytest.raises(psu.SafetyError, match="step"):
            psu.set_voltage(1, 1.0)  # 11V step

    def test_first_step_from_zero_checked(self, mock_server, monkeypatch):
        monkeypatch.setenv("PSU_MAX_STEP_VOLTAGE", "5")
        with pytest.raises(psu.SafetyError, match="step"):
            psu.set_voltage(1, 9.0)  # PSU is at 0V

    def test_output_on_refuses_out_of_limit_setpoint(self, mock_server, mock_state, monkeypatch):
        monkeypatch.setenv("PSU_MAX_VOLTAGE", "5")
        mock_state["ch1_voltage"] = 15.0  # set on the front panel
        with pytest.raises(psu.SafetyError, match="Refusing to enable CH1"):
            psu.output_on(1)
        assert mock_state["ch1_output"] is False

    def test_output_on_refuses_out_of_limit_current(self, mock_server, mock_state, monkeypatch):
        monkeypatch.setenv("PSU_MAX_CURRENT", "0.5")
        mock_state["ch1_current"] = 2.0
        with pytest.raises(psu.SafetyError, match="current"):
            psu.output_on(1)
        assert mock_state["ch1_output"] is False

    def test_step_uses_front_panel_setpoint(self, mock_server, mock_state, monkeypatch):
        monkeypatch.setenv("PSU_MAX_STEP_VOLTAGE", "5")
        psu.set_voltage(1, 3.0)
        mock_state["ch1_voltage"] = 12.0  # changed from the front panel
        with pytest.raises(psu.SafetyError, match="step"):
            psu.set_voltage(1, 3.0)  # 9V step from the real 12V set point


class TestSaveRecall:
    def test_save(self, mock_server):
        psu.save(1)

    def test_invalid_slot(self, mock_server):
        with pytest.raises(psu.PSUError, match="1-5"):
            psu.save(0)
        with pytest.raises(psu.PSUError, match="1-5"):
            psu.recall(6)

    def test_recall_turns_outputs_off(self, mock_server, mock_state):
        psu.set_voltage(1, 3.3)
        psu.save(1)
        psu.output_on(1)
        result = psu.recall(1)
        assert mock_state["ch1_output"] is False
        assert result["outputs"] == "off"
        assert result["channels"][0]["voltage_set"] == pytest.approx(3.3)
        assert result["channels"][0]["within_limits"] is True

    def test_recall_out_of_limit_preset(self, mock_server, mock_state, monkeypatch):
        mock_state["presets"][2] = {"ch1_voltage": 15.0, "ch1_current": 1.0}
        monkeypatch.setenv("PSU_MAX_VOLTAGE", "5")
        result = psu.recall(2)
        ch1 = result["channels"][0]
        assert ch1["within_limits"] is False
        assert "15.0V" in ch1["violations"][0]
        with pytest.raises(psu.SafetyError):
            psu.output_on(1)

    def test_recall_two_channel(self, mock_server_2ch):
        psu.save(1)
        result = psu.recall(1)
        assert [c["channel"] for c in result["channels"]] == [1, 2]


class TestUtility:
    def test_send_raw_query(self, mock_server):
        assert "Siglent" in psu.send_raw("*IDN?")

    def test_send_raw_write(self, mock_server):
        assert psu.send_raw("*RST") == ""

    def test_check_error_none(self, mock_server):
        assert "No error" in psu.check_error()

    def test_check_error_after_bad_command(self, mock_server):
        psu.send_raw("BOGUS:CMD")
        assert "-100" in psu.check_error()


class TestReconnect:
    def test_invalidate_and_reconnect(self, mock_server):
        assert "Siglent" in psu.idn()
        psu.invalidate_connection()
        assert "Siglent" in psu.idn()


def test_limits_enforce_the_selected_board_input(mock_server, tmp_path, monkeypatch):
    profile = tmp_path / "board.yaml"
    profile.write_text(
        "board: test-card\npsu:\n  max_voltage: 12\n  max_current: 0.2\n"
        "psu_bench_header:\n  max_voltage: 5.25\n  max_current: 0.5\n"
    )
    monkeypatch.setenv("PSU_BOARD_PROFILE", str(profile))
    with pytest.raises(ValueError, match="explicit PSU_BOARD_INPUT"):
        psu.validate_safety_config()
    monkeypatch.setenv("PSU_BOARD_INPUT", "psu_bench_header")
    monkeypatch.setenv("PSU_MAX_CURRENT", "0.4")
    psu.validate_safety_config()
    assert psu.get_max_voltage() == 5.25
    assert psu.get_max_current() == 0.4
    with pytest.raises(psu.SafetyError, match="exceeds safety limit"):
        psu.set_voltage(1, 6)
    with pytest.raises(psu.SafetyError, match="exceeds safety limit"):
        psu.set_current(1, 0.5)
