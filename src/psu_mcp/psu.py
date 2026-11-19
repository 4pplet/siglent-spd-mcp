"""TCP SCPI client for Siglent SPD-series programmable power supplies.

Written for the Siglent SPD1168X. Uses Siglent's command syntax
(``CH1:VOLTage``, ``OUTPut CH1,ON``, ``INSTrument CH1``), so other vendors'
supplies (Rigol DP800, Keysight E36xx, ...) are not supported as-is.
"""

import contextlib
import os
import socket
import time
from dataclasses import dataclass

# Module-level cached connection
_sock: socket.socket | None = None

# Fallback safety limits for unknown models (can be overridden via env vars)
DEFAULT_MAX_VOLTAGE = 32.0
DEFAULT_MAX_CURRENT = 5.0
DEFAULT_MAX_STEP_VOLTAGE = 10.0  # Max single-step change
DEFAULT_MAX_STEP_CURRENT = 3.0

# Track last-known set points for step-change safety. Seeded from the PSU on
# first use so the step check also covers the first change after startup.
_last_voltage: dict[int, float] = {}
_last_current: dict[int, float] = {}


# --- Errors ---


class PSUError(Exception):
    """Base class for errors reported back to the MCP client."""


class SafetyError(PSUError):
    """Raised when a command would violate safety limits."""


class ChannelError(PSUError):
    """Raised when a channel does not exist on the connected model."""


# --- Model detection ---


@dataclass(frozen=True)
class ModelInfo:
    name: str
    channels: int
    max_voltage: float
    max_current: float
    family: str  # "SPD1000X", "SPD3303X" or "generic"


_MODELS: dict[str, ModelInfo] = {
    "SPD1168X": ModelInfo("SPD1168X", 1, 16.0, 8.0, "SPD1000X"),
    "SPD1305X": ModelInfo("SPD1305X", 1, 30.0, 5.0, "SPD1000X"),
    "SPD3303X": ModelInfo("SPD3303X", 2, 32.0, 3.2, "SPD3303X"),
    "SPD3303X-E": ModelInfo("SPD3303X-E", 2, 32.0, 3.2, "SPD3303X"),
}

_model: ModelInfo | None = None


def parse_model(idn_response: str) -> ModelInfo:
    """Map an ``*IDN?`` response to a known model, or a generic 2-channel profile."""
    parts = [p.strip() for p in idn_response.split(",")]
    name = parts[1].upper() if len(parts) > 1 else ""
    return _MODELS.get(name, ModelInfo(name or "unknown", 2, 32.0, 5.0, "generic"))


def get_model() -> ModelInfo:
    """Return the connected model, querying ``*IDN?`` once and caching it."""
    global _model
    if _model is None:
        _model = parse_model(idn())
    return _model


def reset_state() -> None:
    """Forget the cached model and set points, and close the connection."""
    global _model
    invalidate_connection()
    _model = None
    _last_voltage.clear()
    _last_current.clear()


def check_channel(channel: int) -> None:
    """Raise ChannelError if the channel doesn't exist on the connected model."""
    model = get_model()
    if not 1 <= channel <= model.channels:
        raise ChannelError(
            f"Channel {channel} does not exist on the {model.name} "
            f"({model.channels} channel{'s' if model.channels > 1 else ''})"
        )


# --- Configuration ---


def get_ip() -> str:
    ip = os.environ.get("PSU_IP")
    if not ip:
        raise RuntimeError("PSU_IP environment variable is not set")
    return ip


def get_port() -> int:
    return int(os.environ.get("PSU_PORT", "5025"))


def _limit(env: str, model_max: float) -> float:
    """Env-var limit if set, else the model maximum; never above the model maximum."""
    raw = os.environ.get(env)
    value = float(raw) if raw else model_max
    return min(value, model_max)


def get_max_voltage() -> float:
    return _limit("PSU_MAX_VOLTAGE", get_model().max_voltage)


def get_max_current() -> float:
    return _limit("PSU_MAX_CURRENT", get_model().max_current)


def get_max_step_voltage() -> float:
    return float(os.environ.get("PSU_MAX_STEP_VOLTAGE", str(DEFAULT_MAX_STEP_VOLTAGE)))


def get_max_step_current() -> float:
    return float(os.environ.get("PSU_MAX_STEP_CURRENT", str(DEFAULT_MAX_STEP_CURRENT)))


# --- Transport ---


def get_connection() -> socket.socket:
    """Return cached TCP connection, opening it if needed."""
    global _sock
    if _sock is None:
        _sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        _sock.settimeout(10.0)
        _sock.connect((get_ip(), get_port()))
    return _sock


def invalidate_connection() -> None:
    """Close and discard the cached connection."""
    global _sock
    if _sock is not None:
        with contextlib.suppress(Exception):
            _sock.close()
        _sock = None


def send(command: str) -> None:
    """Send a SCPI command (no response expected)."""
    sock = get_connection()
    # SPD1168X is sensitive to termination — use \n
    sock.sendall((command.strip() + "\n").encode())
    # Brief delay for SPD1168X command processing
    time.sleep(0.05)


def query(command: str) -> str:
    """Send a SCPI query and return the response."""
    sock = get_connection()
    sock.sendall((command.strip() + "\n").encode())
    buf = b""
    while True:
        chunk = sock.recv(4096)
        if not chunk:
            raise ConnectionError("Connection closed by instrument")
        buf += chunk
        if b"\n" in buf:
            break
    return buf.decode().strip()


def _query_float(command: str) -> float:
    response = query(command)
    try:
        return float(response)
    except ValueError:
        raise PSUError(f"Unexpected response to {command!r}: {response!r}") from None


# --- Safety Layer ---


def _seed_setpoints(channel: int) -> None:
    """Read the PSU's actual set points once, so step checks cover the first change."""
    if channel not in _last_voltage:
        _last_voltage[channel] = _query_float(f"CH{channel}:VOLTage?")
    if channel not in _last_current:
        _last_current[channel] = _query_float(f"CH{channel}:CURRent?")


def check_voltage(channel: int, voltage: float) -> None:
    """Validate voltage against safety limits."""
    max_v = get_max_voltage()
    if voltage < 0:
        raise SafetyError(f"Voltage cannot be negative: {voltage}V")
    if voltage > max_v:
        raise SafetyError(
            f"Voltage {voltage}V exceeds safety limit {max_v}V (set PSU_MAX_VOLTAGE to override)"
        )
    max_step = get_max_step_voltage()
    if channel in _last_voltage:
        step = abs(voltage - _last_voltage[channel])
        if step > max_step:
            raise SafetyError(
                f"Voltage step {step:.2f}V exceeds max step {max_step}V "
                f"(set PSU_MAX_STEP_VOLTAGE to override). "
                f"Current: {_last_voltage[channel]}V, requested: {voltage}V"
            )


def check_current(channel: int, current: float) -> None:
    """Validate current against safety limits."""
    max_i = get_max_current()
    if current < 0:
        raise SafetyError(f"Current cannot be negative: {current}A")
    if current > max_i:
        raise SafetyError(
            f"Current {current}A exceeds safety limit {max_i}A (set PSU_MAX_CURRENT to override)"
        )
    max_step = get_max_step_current()
    if channel in _last_current:
        step = abs(current - _last_current[channel])
        if step > max_step:
            raise SafetyError(
                f"Current step {step:.2f}A exceeds max step {max_step}A "
                f"(set PSU_MAX_STEP_CURRENT to override). "
                f"Current: {_last_current[channel]}A, requested: {current}A"
            )


def read_setpoints(channel: int) -> dict:
    """Read the set points from the PSU and check them against the safety limits.

    Also refreshes the step-check tracking, since the set points may have been
    changed on the front panel or by a preset recall.
    """
    check_channel(channel)
    voltage = _query_float(f"CH{channel}:VOLTage?")
    current = _query_float(f"CH{channel}:CURRent?")
    _last_voltage[channel] = voltage
    _last_current[channel] = current
    max_v, max_i = get_max_voltage(), get_max_current()
    violations = []
    if voltage > max_v:
        violations.append(f"set voltage {voltage}V exceeds safety limit {max_v}V")
    if current > max_i:
        violations.append(f"set current {current}A exceeds safety limit {max_i}A")
    return {
        "channel": channel,
        "voltage_set": voltage,
        "current_set": current,
        "within_limits": not violations,
        "violations": violations,
    }


# --- Identification & status ---


def idn() -> str:
    """Return the instrument identification string."""
    return query("*IDN?")


def system_version() -> str:
    """Return SCPI version."""
    return query("SYSTem:VERSion?")


def system_status() -> str:
    """Return the raw system status (a hex bit field on Siglent SPD supplies)."""
    return query("SYSTem:STATus?")


def decode_status(raw: str, family: str) -> dict:
    """Decode the ``SYSTem:STATus?`` bit field.

    Bit layout per Siglent's SPD programming guides (verify on hardware):

    - SPD1000X: bit 0 CV/CC, bit 4 output, bit 5 2-wire/4-wire, bit 6 timer
    - SPD3303X: bit 0/1 CH1/CH2 CV/CC, bit 4/5 CH1/CH2 output, bit 6/7 CH1/CH2 timer
    """
    result: dict = {"raw": raw}
    try:
        bits = int(raw, 16)
    except ValueError:
        return result

    def bit(n: int) -> bool:
        return bool(bits >> n & 1)

    if family == "SPD1000X":
        result["channels"] = {
            1: {"mode": "CC" if bit(0) else "CV", "output": bit(4), "timer": bit(6)}
        }
        result["sense"] = "4-wire" if bit(5) else "2-wire"
    elif family == "SPD3303X":
        result["channels"] = {
            ch: {
                "mode": "CC" if bit(ch - 1) else "CV",
                "output": bit(ch + 3),
                "timer": bit(ch + 5),
            }
            for ch in (1, 2)
        }
    return result


def status() -> dict:
    """Decoded system status for the connected model."""
    return decode_status(system_status(), get_model().family)


def check_error() -> str:
    """Query the SCPI error queue."""
    return query("SYSTem:ERRor?")


# --- Channel Selection ---


def select_channel(channel: int) -> None:
    """Select the active channel."""
    check_channel(channel)
    send(f"INSTrument CH{channel}")


def get_channel() -> str:
    """Query active channel."""
    return query("INSTrument?")


# --- Output Control ---


def set_output(channel: int, state: bool) -> None:
    """Enable or disable channel output (no set-point check; see output_on)."""
    check_channel(channel)
    send(f"OUTPut CH{channel},{'ON' if state else 'OFF'}")


def all_outputs_off() -> list[int]:
    """Switch every channel's output off. Returns the channels switched."""
    channels = list(range(1, get_model().channels + 1))
    for ch in channels:
        set_output(ch, False)
    return channels


def output_on(channel: int) -> dict:
    """Enable the output, but only if the PSU's current set points are within limits.

    The set points may have been changed on the front panel or by a preset recall,
    so they are read back from the PSU rather than trusted from our own tracking.
    """
    setpoints = read_setpoints(channel)
    if not setpoints["within_limits"]:
        raise SafetyError(
            f"Refusing to enable CH{channel}: {'; '.join(setpoints['violations'])}. "
            "Lower the set point first."
        )
    set_output(channel, True)
    return setpoints


def get_output_state(channel: int) -> bool | None:
    """Return whether the output is on, or None if the status can't be decoded."""
    check_channel(channel)
    channels = status().get("channels", {})
    return channels.get(channel, {}).get("output")


# --- Voltage ---


def set_voltage(channel: int, voltage: float) -> None:
    """Set channel voltage. Checked against safety limits."""
    check_channel(channel)
    _seed_setpoints(channel)
    check_voltage(channel, voltage)
    send(f"CH{channel}:VOLTage {voltage}")
    _last_voltage[channel] = voltage


def get_voltage_set(channel: int) -> str:
    """Query set voltage for channel."""
    check_channel(channel)
    return query(f"CH{channel}:VOLTage?")


def measure_voltage(channel: int) -> str:
    """Measure actual output voltage."""
    select_channel(channel)
    return query("MEASure:VOLTage?")


# --- Current ---


def set_current(channel: int, current: float) -> None:
    """Set channel current limit. Checked against safety limits."""
    check_channel(channel)
    _seed_setpoints(channel)
    check_current(channel, current)
    send(f"CH{channel}:CURRent {current}")
    _last_current[channel] = current


def get_current_set(channel: int) -> str:
    """Query set current limit for channel."""
    check_channel(channel)
    return query(f"CH{channel}:CURRent?")


def measure_current(channel: int) -> str:
    """Measure actual output current."""
    select_channel(channel)
    return query("MEASure:CURRent?")


# --- Power ---


def measure_power(channel: int) -> str:
    """Measure output power."""
    select_channel(channel)
    return query("MEASure:POWEr?")


# --- Combined Operations ---


def _channel_status(channel: int) -> dict:
    """Output state and CV/CC mode for a channel, if the status can be decoded."""
    return status().get("channels", {}).get(channel, {})


def get_channel_state(channel: int) -> dict:
    """Get complete channel state: set values, measured values, output and mode."""
    ch_status = _channel_status(channel)
    return {
        "channel": channel,
        "output": ch_status.get("output"),
        "mode": ch_status.get("mode"),
        "voltage_set": get_voltage_set(channel),
        "current_set": get_current_set(channel),
        "voltage_actual": measure_voltage(channel),
        "current_actual": measure_current(channel),
        "power": measure_power(channel),
    }


def measure_all(channel: int) -> dict:
    """Measure voltage, current and power, plus output state and CV/CC mode."""
    data = {
        "channel": channel,
        "voltage": measure_voltage(channel),
        "current": measure_current(channel),
        "power": measure_power(channel),
    }
    ch_status = _channel_status(channel)
    data["output"] = ch_status.get("output")
    data["mode"] = ch_status.get("mode")
    return data


# --- Save/Recall ---

PRESET_SLOTS = range(1, 6)


def _check_slot(slot: int) -> None:
    if slot not in PRESET_SLOTS:
        raise PSUError(f"Preset slot must be 1-5, got {slot}")


def save(slot: int) -> None:
    """Save current settings to memory slot."""
    _check_slot(slot)
    send(f"*SAV {slot}")


def recall(slot: int) -> dict:
    """Recall a preset safely.

    All outputs are turned off first, because a preset can hold set points above
    the safety limits. The recalled set points are then read back and checked;
    use output_on afterwards, which refuses to enable out-of-limit set points.
    """
    _check_slot(slot)
    channels = range(1, get_model().channels + 1)
    for ch in channels:
        set_output(ch, False)
    send(f"*RCL {slot}")
    return {"slot": slot, "outputs": "off", "channels": [read_setpoints(ch) for ch in channels]}


# --- Utility ---


def send_raw(command: str) -> str:
    """Send an arbitrary SCPI command. Queries return response, writes return empty."""
    if command.strip().endswith("?"):
        return query(command)
    send(command)
    # A raw write may have changed set points behind our back: re-read them next time.
    _last_voltage.clear()
    _last_current.clear()
    return ""
