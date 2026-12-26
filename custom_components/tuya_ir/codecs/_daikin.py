"""Daikin air-conditioner IR protocol (the 280-bit "DAIKIN" variant).

Ported from IRremoteESP8266 (`ir_Daikin.cpp`, `IRDaikinESP`). This is the
protocol of the ARC433**, ARC443A5 and ARC466 (A12, A33) remotes. Daikin has
several other, incompatible protocols (DAIKIN2, 152, 216, ...) that this does
not cover.

Wire format -- 38 kHz, LSB-first:

    preamble  5 zero bits, mark, space(29428)
    section   header(3650/1623), bytes, mark, space(29428)     x 3 (8, 8, 19 bytes)

    bit mark 428us; space 428us = 0, 1280us = 1

The last byte of each section is the sum of the bytes before it. Fields used:

    byte 21  Power:1  OnTimer:1  OffTimer:1  const 1  Mode:3
    byte 22  Temperature in half degrees C
    byte 24  SwingV:4  Fan:4
    byte 25  SwingH:4
    byte 29  Powerful:1  ...:4  Quiet:1
    byte 32  ...:2  Econo:1

Clock, timers, comfort, sensor and mold-proof are left at their reset values.
"""
from __future__ import annotations

HDR_MARK, HDR_SPACE = 3650, 1623
BIT_MARK, ONE_SPACE, ZERO_SPACE = 428, 1280, 428
GAP_SPACE = ZERO_SPACE + 29000
PREAMBLE_BITS = 5

SECTION_LENGTHS = (8, 8, 19)
STATE_LEN = sum(SECTION_LENGTHS)

MODE_AUTO, MODE_DRY, MODE_COOL, MODE_HEAT, MODE_FAN = 0, 2, 3, 4, 6
HVAC_TO_MODE = {
    "auto": MODE_AUTO,
    "cool": MODE_COOL,
    "dry": MODE_DRY,
    "fan_only": MODE_FAN,
    "heat": MODE_HEAT,
}

# Wire values. The remote's levels 1..5 are sent as 3..7.
FAN = {"auto": 0xA, "quiet": 0xB, "low": 3, "medium": 5, "high": 7}
SWING_ON, SWING_OFF = 0xF, 0x0

TEMP_MIN_C, TEMP_MAX_C = 18, 30


def _reset_state() -> list[int]:
    state = [0] * STATE_LEN
    for start in (0, 8, 16):
        state[start : start + 3] = [0x11, 0xDA, 0x27]
    for index, value in {
        4: 0xC5, 12: 0x42, 21: 0x49, 22: 0x1E, 24: 0xB0,
        27: 0x06, 28: 0x60, 31: 0xC0,
    }.items():
        state[index] = value
    return state


def _sections(state: list[int]) -> list[list[int]]:
    out, start = [], 0
    for length in SECTION_LENGTHS:
        out.append(state[start : start + length])
        start += length
    return out


def build_state(
    *,
    power: bool = True,
    mode: int = MODE_COOL,
    temp: float = 24,
    fan: int = FAN["auto"],
    swing_v: bool = False,
    swing_h: bool = False,
    powerful: bool = False,
    econo: bool = False,
) -> list[int]:
    """Assemble the 35-byte state, checksums included."""
    state = _reset_state()
    state[21] = 0x08 | ((mode & 0b111) << 4) | int(power)
    state[22] = int(round(max(TEMP_MIN_C, min(TEMP_MAX_C, temp)))) * 2
    state[24] = ((fan & 0xF) << 4) | (SWING_ON if swing_v else SWING_OFF)
    state[25] = SWING_ON if swing_h else SWING_OFF
    state[29] = int(powerful)
    # Powerful and Econo are mutually exclusive on the remote.
    state[32] = 0x04 if econo and not powerful else 0x00

    end = 0
    for length in SECTION_LENGTHS:
        start, end = end, end + length
        state[end - 1] = sum(state[start : end - 1]) & 0xFF
    return state


def state_to_pulses(state: list[int]) -> list[int]:
    """Render the state into alternating mark/space durations (microseconds)."""
    pulses: list[int] = []
    for _ in range(PREAMBLE_BITS):
        pulses += [BIT_MARK, ZERO_SPACE]
    pulses += [BIT_MARK, GAP_SPACE]
    for section in _sections(state):
        pulses += [HDR_MARK, HDR_SPACE]
        for byte in section:
            for i in range(8):
                pulses += [BIT_MARK, ONE_SPACE if (byte >> i) & 1 else ZERO_SPACE]
        pulses += [BIT_MARK, GAP_SPACE]
    return pulses


def decode_pulses(pulses: list[int], tol: float = 0.30) -> list[int] | None:
    """Recover the 35-byte state from timings, or None if it isn't this protocol."""

    def near(value: int, want: int) -> bool:
        return abs(value - want) <= want * tol

    # Skip the preamble: data starts at the first header mark.
    start = next((i for i, p in enumerate(pulses) if near(p, HDR_MARK)), None)
    if start is None:
        return None
    i, state = start, []
    for length in SECTION_LENGTHS:
        if i + 2 + length * 16 > len(pulses):
            return None
        if not (near(pulses[i], HDR_MARK) and near(pulses[i + 1], HDR_SPACE)):
            return None
        i += 2
        for _ in range(length):
            byte = 0
            for bit in range(8):
                space = pulses[i + 1]
                if near(space, ONE_SPACE):
                    byte |= 1 << bit
                elif not near(space, ZERO_SPACE):
                    return None
                i += 2
            state.append(byte)
        i += 2  # section footer
    return state
