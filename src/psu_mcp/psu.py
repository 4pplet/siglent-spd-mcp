"""TCP SCPI client for programmable power supplies.

Tested with Siglent SPD1168X. Should work with most SCPI PSUs
(Rigol DP800, Keysight E36xx, etc.) that use the standard command set.
"""

import contextlib
import os
import socket
import time

# Module-level cached connection
_sock: socket.socket | None = None

# Default safety limits (can be overridden via env vars)
DEFAULT_MAX_VOLTAGE = 32.0
DEFAULT_MAX_CURRENT = 5.0
DEFAULT_MAX_STEP_VOLTAGE = 10.0  # Max single-step change
DEFAULT_MAX_STEP_CURRENT = 3.0

# Track last-set values for step-change safety
_last_voltage: dict[int, float] = {}
_last_current: dict[int, float] = {}


def get_ip() -> str:
    ip = os.environ.get("PSU_IP")
    if not ip:
        raise RuntimeError("PSU_IP environment variable is not set")
    return ip


def get_port() -> int:
    return int(os.environ.get("PSU_PORT", "5025"))


def get_max_voltage() -> float:
    return float(os.environ.get("PSU_MAX_VOLTAGE", str(DEFAULT_MAX_VOLTAGE)))


def get_max_current() -> float:
    return float(os.environ.get("PSU_MAX_CURRENT", str(DEFAULT_MAX_CURRENT)))


def get_max_step_voltage() -> float:
    return float(os.environ.get("PSU_MAX_STEP_VOLTAGE", str(DEFAULT_MAX_STEP_VOLTAGE)))


def get_max_step_current() -> float:
    return float(os.environ.get("PSU_MAX_STEP_CURRENT", str(DEFAULT_MAX_STEP_CURRENT)))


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


# --- Safety Layer ---


class SafetyError(Exception):
    """Raised when a command would violate safety limits."""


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


# --- Identification ---


def idn() -> str:
    """Return the instrument identification string."""
    return query("*IDN?")


def system_version() -> str:
    """Return SCPI version."""
    return query("SYSTem:VERSion?")


def system_status() -> str:
    """Return system status."""
    return query("SYSTem:STATus?")


def check_error() -> str:
    """Query the SCPI error queue."""
    return query("SYSTem:ERRor?")


# --- Channel Selection ---


def select_channel(channel: int) -> None:
    """Select active channel (1 or 2)."""
    send(f"INSTrument CH{channel}")


def get_channel() -> str:
    """Query active channel."""
    return query("INSTrument?")


# --- Output Control ---


def set_output(channel: int, state: bool) -> None:
    """Enable or disable channel output."""
    send(f"OUTPut CH{channel},{'ON' if state else 'OFF'}")


def get_output(channel: int) -> str:
    """Query channel output state."""
    # Query via system status — not all PSUs have OUTPut? per channel
    return query("SYSTem:STATus?")


# --- Voltage ---


def set_voltage(channel: int, voltage: float) -> None:
    """Set channel voltage. Checked against safety limits."""
    check_voltage(channel, voltage)
    send(f"CH{channel}:VOLTage {voltage}")
    _last_voltage[channel] = voltage


def get_voltage_set(channel: int) -> str:
    """Query set voltage for channel."""
    return query(f"CH{channel}:VOLTage?")


def measure_voltage(channel: int) -> str:
    """Measure actual output voltage."""
    select_channel(channel)
    return query("MEASure:VOLTage?")


# --- Current ---


def set_current(channel: int, current: float) -> None:
    """Set channel current limit. Checked against safety limits."""
    check_current(channel, current)
    send(f"CH{channel}:CURRent {current}")
    _last_current[channel] = current


def get_current_set(channel: int) -> str:
    """Query set current limit for channel."""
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


def get_channel_state(channel: int) -> dict:
    """Get complete channel state: set values + measured values."""
    return {
        "channel": channel,
        "voltage_set": get_voltage_set(channel),
        "current_set": get_current_set(channel),
        "voltage_actual": measure_voltage(channel),
        "current_actual": measure_current(channel),
        "power": measure_power(channel),
    }


def measure_all(channel: int) -> dict:
    """Measure voltage, current, and power for a channel."""
    return {
        "channel": channel,
        "voltage": measure_voltage(channel),
        "current": measure_current(channel),
        "power": measure_power(channel),
    }


# --- Save/Recall ---


def save(slot: int) -> None:
    """Save current settings to memory slot."""
    send(f"*SAV {slot}")


def recall(slot: int) -> None:
    """Recall settings from memory slot."""
    send(f"*RCL {slot}")


# --- Utility ---


def send_raw(command: str) -> str:
    """Send an arbitrary SCPI command. Queries return response, writes return empty."""
    if command.strip().endswith("?"):
        return query(command)
    send(command)
    return ""
