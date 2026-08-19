"""Godrej AC — LG-extended IR protocol.

Ported from the ESPHome component in github.com/milindmadhukar/universal-ir,
where the protocol was reverse-engineered and verified bit-for-bit against 70
captured frames.

Because frames are synthesized rather than learned, every state is available
immediately -- important here because an AC remote is stateful: each press
transmits the whole state (power + temp + fan + swing) as one burst, so there
is no "temperature up" code, only a distinct code per combination.

Frame: 38 kHz, 67 data bits (LSB-first) in two blocks.
    header(9105/4553) -> block0[bits 0..34] -> gap(632/20237)
                      -> block1[bits 35..66] -> footer(632/25316)
    bit mark 632us; space 579us = 0, 1711us = 1   ->  140 pulses

Field map (data-bit index):
    power : bits 3 & 22        1 = on
    fan   : bits 4-5           Low=3, Med=0, High=1, Auto=2
    temp  : bits 8-11          degC - 16
    swing : bits 6,35,36,37,38 10 captured patterns
    cksum : bits 63-66         (nibble0 + temp_nibble + 12) & 0xF
"""
from __future__ import annotations

from tinytuya.Contrib.IRRemoteControlDevice import IRRemoteControlDevice as IR

from . import ClimateCodec, register

# Constant baseline frame (cool, on). Variable fields are overwritten per call.
TEMPLATE = [
    1, 0, 0, 1, 1, 0, 0, 0, 0, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 0,
    0, 0, 0, 0, 1, 0, 1, 0, 0, 1, 0, 0, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
    1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 0, 0,
]

# {bit6, bit35, bit36, bit37, bit38}
SWING_PATTERNS = [
    (1, 1, 0, 0, 0), (0, 0, 0, 0, 0), (0, 0, 1, 0, 0), (0, 1, 1, 0, 0),
    (0, 0, 0, 1, 0), (0, 1, 0, 1, 0), (0, 0, 1, 1, 0), (1, 1, 1, 1, 0),
    (1, 1, 0, 0, 1), (1, 1, 1, 0, 1),
]

# Pattern 1 is the all-zero (fixed) one. The other nine are captured angles
# whose exact physical meaning was never mapped, so they are exposed by index
# rather than given invented names.
_SWING_ORDER = [1, 0, 2, 3, 4, 5, 6, 7, 8, 9]
SWING_MODES = ["fixed"] + [f"pattern {i}" for i in range(1, 10)]
_SWING_BY_MODE = dict(zip(SWING_MODES, _SWING_ORDER))

FAN_VALUES = {"medium": 0, "high": 1, "auto": 2, "low": 3}

HDR_MARK, HDR_SPACE = 9105, 4553
BIT_MARK, ONE_SPACE, ZERO_SPACE = 632, 1711, 579
GAP_SPACE, FOOTER_SPACE = 20237, 25316


def build_bits(power: bool, temp: float, fan: str, swing_index: int) -> list[int]:
    """Assemble the 67 data bits for one appliance state."""
    b = list(TEMPLATE)

    p = 1 if power else 0
    b[3] = p
    b[22] = p

    t = max(16, min(30, int(round(temp)))) - 16
    for i in range(4):
        b[8 + i] = (t >> i) & 1

    f = FAN_VALUES.get(fan, 2)
    b[4] = f & 1
    b[5] = (f >> 1) & 1

    b[6], b[35], b[36], b[37], b[38] = SWING_PATTERNS[swing_index]

    # Checksum covers nibble0 and the temperature nibble.
    n0 = b[0] + 2 * b[1] + 4 * b[2] + 8 * b[3]
    tn = b[8] + 2 * b[9] + 4 * b[10] + 8 * b[11]
    chk = (n0 + tn + 12) & 0xF
    for i in range(4):
        b[63 + i] = (chk >> i) & 1

    return b


def bits_to_pulses(b: list[int]) -> list[int]:
    """Render data bits into alternating mark/space durations (microseconds)."""
    p = [HDR_MARK, HDR_SPACE]
    for i in range(35):
        p += [BIT_MARK, ONE_SPACE if b[i] else ZERO_SPACE]
    p += [BIT_MARK, GAP_SPACE]
    for i in range(35, 67):
        p += [BIT_MARK, ONE_SPACE if b[i] else ZERO_SPACE]
    p += [BIT_MARK, FOOTER_SPACE]
    return p


@register
class GodrejAC(ClimateCodec):
    """Godrej air conditioner."""

    slug = "godrej_ac"
    name = "Godrej AC"

    min_temp = 16.0
    max_temp = 30.0
    temp_step = 1.0
    fan_modes = ["auto", "low", "medium", "high"]
    swing_modes = SWING_MODES

    def encode(self, *, power: bool, temp: float, fan: str, swing: str) -> str:
        idx = _SWING_BY_MODE.get(swing, 1)
        return IR.pulses_to_base64(bits_to_pulses(build_bits(power, temp, fan, idx)))
