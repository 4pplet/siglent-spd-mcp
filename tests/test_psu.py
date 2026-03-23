"""Tests for the PSU SCPI client against the mock server."""

import pytest

from psu_mcp import psu


class TestIdentification:
    def test_idn(self, mock_server):
        result = psu.idn()
        assert "Siglent" in result
        assert "SPD1168X" in result

    def test_system_version(self, mock_server):
        result = psu.system_version()
        assert "1999" in result

    def test_system_status(self, mock_server):
        result = psu.system_status()
        assert "CH1" in result


class TestChannelSelection:
    def test_get_channel(self, mock_server):
        result = psu.get_channel()
        assert "CH" in result

    def test_select_channel(self, mock_server):
        psu.select_channel(2)
        result = psu.get_channel()
        assert "CH2" in result


class TestVoltage:
    def test_set_voltage(self, mock_server):
        psu.set_voltage(1, 5.0)
        result = psu.get_voltage_set(1)
        assert float(result) == pytest.approx(5.0, abs=0.01)

    def test_set_voltage_ch2(self, mock_server):
        psu.set_voltage(2, 3.3)
        result = psu.get_voltage_set(2)
        assert float(result) == pytest.approx(3.3, abs=0.01)

    def test_measure_voltage_output_off(self, mock_server):
        psu.set_voltage(1, 5.0)
        result = float(psu.measure_voltage(1))
        assert result == pytest.approx(0.0, abs=0.01)  # Output is off

    def test_measure_voltage_output_on(self, mock_server):
        psu.set_voltage(1, 5.0)
        psu.set_output(1, True)
        result = float(psu.measure_voltage(1))
        assert result == pytest.approx(5.0, abs=0.1)


class TestCurrent:
    def test_set_current(self, mock_server):
        psu.set_current(1, 1.5)
        result = psu.get_current_set(1)
        assert float(result) == pytest.approx(1.5, abs=0.01)

    def test_measure_current_output_off(self, mock_server):
        psu.set_current(1, 1.0)
        result = float(psu.measure_current(1))
        assert result == pytest.approx(0.0, abs=0.01)

    def test_measure_current_output_on(self, mock_server):
        psu.set_current(1, 1.0)
        psu.set_output(1, True)
        result = float(psu.measure_current(1))
        assert result > 0.0


class TestOutput:
    def test_output_on_off(self, mock_server):
        psu.set_voltage(1, 3.3)
        psu.set_current(1, 0.5)
        psu.set_output(1, True)
        v = float(psu.measure_voltage(1))
        assert v > 0.0
        psu.set_output(1, False)
        v = float(psu.measure_voltage(1))
        assert v == pytest.approx(0.0, abs=0.01)


class TestPower:
    def test_measure_power(self, mock_server):
        psu.set_voltage(1, 5.0)
        psu.set_current(1, 1.0)
        psu.set_output(1, True)
        result = float(psu.measure_power(1))
        assert result > 0.0


class TestChannelState:
    def test_get_channel_state(self, mock_server):
        psu.set_voltage(1, 12.0)
        psu.set_current(1, 2.0)
        state = psu.get_channel_state(1)
        assert state["channel"] == 1
        assert "voltage_set" in state
        assert "current_set" in state
        assert "voltage_actual" in state
        assert "current_actual" in state
        assert "power" in state

    def test_measure_all(self, mock_server):
        psu.set_voltage(1, 5.0)
        psu.set_output(1, True)
        data = psu.measure_all(1)
        assert float(data["voltage"]) > 0.0


class TestSafety:
    def test_voltage_exceeds_max(self, mock_server, monkeypatch):
        monkeypatch.setenv("PSU_MAX_VOLTAGE", "30")
        with pytest.raises(psu.SafetyError, match="exceeds safety limit"):
            psu.set_voltage(1, 35.0)

    def test_voltage_negative(self, mock_server):
        with pytest.raises(psu.SafetyError, match="negative"):
            psu.set_voltage(1, -1.0)

    def test_current_exceeds_max(self, mock_server, monkeypatch):
        monkeypatch.setenv("PSU_MAX_CURRENT", "3")
        with pytest.raises(psu.SafetyError, match="exceeds safety limit"):
            psu.set_current(1, 5.0)

    def test_current_negative(self, mock_server):
        with pytest.raises(psu.SafetyError, match="negative"):
            psu.set_current(1, -0.5)

    def test_voltage_step_limit(self, mock_server, monkeypatch):
        monkeypatch.setenv("PSU_MAX_STEP_VOLTAGE", "5")
        psu.set_voltage(1, 3.0)  # First set (no step check)
        with pytest.raises(psu.SafetyError, match="step"):
            psu.set_voltage(1, 20.0)  # 17V step > 5V limit

    def test_voltage_step_within_limit(self, mock_server, monkeypatch):
        monkeypatch.setenv("PSU_MAX_STEP_VOLTAGE", "5")
        psu.set_voltage(1, 3.0)
        psu.set_voltage(1, 7.0)  # 4V step, within limit

    def test_current_step_limit(self, mock_server, monkeypatch):
        monkeypatch.setenv("PSU_MAX_STEP_CURRENT", "1")
        psu.set_current(1, 0.5)
        with pytest.raises(psu.SafetyError, match="step"):
            psu.set_current(1, 3.0)  # 2.5A step > 1A limit


class TestSaveRecall:
    def test_save(self, mock_server):
        psu.save(1)  # Should not raise

    def test_recall(self, mock_server):
        psu.recall(1)  # Should not raise


class TestUtility:
    def test_send_raw_query(self, mock_server):
        result = psu.send_raw("*IDN?")
        assert "Siglent" in result

    def test_send_raw_write(self, mock_server):
        result = psu.send_raw("*RST")
        assert result == ""

    def test_check_error_none(self, mock_server):
        result = psu.check_error()
        assert "No error" in result

    def test_check_error_after_bad_command(self, mock_server):
        psu.send_raw("BOGUS:CMD")
        result = psu.check_error()
        assert "-100" in result


class TestReconnect:
    def test_invalidate_and_reconnect(self, mock_server):
        result1 = psu.idn()
        assert "Siglent" in result1
        psu.invalidate_connection()
        result2 = psu.idn()
        assert "Siglent" in result2
