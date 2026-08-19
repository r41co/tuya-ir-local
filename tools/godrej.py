#!/usr/bin/env python3
"""Godrej AC frame synthesis -> Tuya IR hub base64.

Ported from the ESPHome component in github.com/milindmadhukar/universal-ir,
where the protocol was reverse-engineered and verified bit-for-bit against 70
captured frames. Because we can SYNTHESIZE any frame, there is no need to learn
codes one by one -- every (power, temp, fan, swing) combination is generated on
demand and handed to the hub as base64.

Protocol: LG-extended, 38 kHz, 67 data bits (LSB-first) in two blocks.
  header(9105/4553) -> block0[bits 0..34] -> gap(632/20237)
                    -> block1[bits 35..66] -> footer(632/25316)
  bit mark 632us; space 579us = 0, 1711us = 1.

Field map (data-bit index):
  power : bits 3 & 22        1=on, 0=off
  fan   : bits 4-5           Low=3, Med=0, High=1, Auto=2
  temp  : bits 8-11          value = degC - 16
  swing : bits 6,35,36,37,38 (10 captured patterns)
  cksum : bits 63-66         = (nibble0 + temp_nibble + 12) & 0xF
"""
from tinytuya.Contrib.IRRemoteControlDevice import IRRemoteControlDevice as IR

TEMP_MIN, TEMP_MAX = 16, 30

# Constant baseline frame (cool, on). Variable fields are overwritten below.
TEMPLATE = [
    1, 0, 0, 1, 1, 0, 0, 0, 0, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 0,
    0, 0, 0, 0, 1, 0, 1, 0, 0, 1, 0, 0, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
    1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 0, 0,
]

# {bit6, bit35, bit36, bit37, bit38}
SWING = [
    (1, 1, 0, 0, 0), (0, 0, 0, 0, 0), (0, 0, 1, 0, 0), (0, 1, 1, 0, 0),
    (0, 0, 0, 1, 0), (0, 1, 0, 1, 0), (0, 0, 1, 1, 0), (1, 1, 1, 1, 0),
    (1, 1, 0, 0, 1), (1, 1, 1, 0, 1),
]

FAN = {"med": 0, "medium": 0, "high": 1, "auto": 2, "low": 3}

HDR_MARK, HDR_SPACE = 9105, 4553
BIT_MARK, ONE_SPACE, ZERO_SPACE = 632, 1711, 579
GAP_SPACE, FOOTER_SPACE = 20237, 25316


def build_bits(power=True, temp=24, fan="auto", swing=1):
    if fan not in FAN:
        raise ValueError(f"fan must be one of {sorted(set(FAN))}, got {fan!r}")
    if not 0 <= swing < len(SWING):
        raise ValueError(f"swing must be 0..{len(SWING)-1}, got {swing}")

    b = list(TEMPLATE)

    p = 1 if power else 0
    b[3] = p
    b[22] = p

    temp = max(TEMP_MIN, min(TEMP_MAX, int(round(temp))))
    tf = temp - 16
    for i in range(4):
        b[8 + i] = (tf >> i) & 1

    f = FAN[fan]
    b[4] = f & 1
    b[5] = (f >> 1) & 1

    sw = SWING[swing]
    b[6], b[35], b[36], b[37], b[38] = sw

    # checksum over nibble0 and the temperature nibble
    n0 = b[0] + 2 * b[1] + 4 * b[2] + 8 * b[3]
    tn = b[8] + 2 * b[9] + 4 * b[10] + 8 * b[11]
    chk = (n0 + tn + 12) & 0xF
    for i in range(4):
        b[63 + i] = (chk >> i) & 1

    return b


def bits_to_pulses(b):
    """Render 67 data bits into alternating mark/space durations (us)."""
    p = [HDR_MARK, HDR_SPACE]
    for i in range(35):                      # block0
        p += [BIT_MARK, ONE_SPACE if b[i] else ZERO_SPACE]
    p += [BIT_MARK, GAP_SPACE]               # inter-block gap
    for i in range(35, 67):                  # block1
        p += [BIT_MARK, ONE_SPACE if b[i] else ZERO_SPACE]
    p += [BIT_MARK, FOOTER_SPACE]            # footer
    return p


def decode_bits(pulses, tol=0.30):
    """Inverse of bits_to_pulses -- used to verify a synthesized or learned frame."""
    def near(v, want):
        return abs(v - want) <= want * tol

    if len(pulses) < 140 or not (near(pulses[0], HDR_MARK) and near(pulses[1], HDR_SPACE)):
        return None
    bits, i = [], 2
    while i + 1 < len(pulses) and len(bits) < 67:
        space = pulses[i + 1]
        if near(space, GAP_SPACE) or near(space, FOOTER_SPACE):
            i += 2
            continue
        if near(space, ONE_SPACE):
            bits.append(1)
        elif near(space, ZERO_SPACE):
            bits.append(0)
        else:
            return None
        i += 2
    return bits if len(bits) == 67 else None


def describe(b):
    """Human-readable summary of a decoded 67-bit frame."""
    temp = (b[8] | b[9] << 1 | b[10] << 2 | b[11] << 3) + 16
    fan = b[4] | b[5] << 1
    fan_name = next((k for k, v in (("med", 0), ("high", 1), ("auto", 2), ("low", 3)) if v == fan), fan)
    sw = (b[6], b[35], b[36], b[37], b[38])
    swing = SWING.index(sw) if sw in SWING else f"unknown{sw}"
    return (f"power={'on' if b[3] else 'off'} temp={temp}C fan={fan_name} "
            f"swing={swing}")


def encode(power=True, temp=24, fan="auto", swing=1):
    """Return the Tuya-hub base64 code for the requested AC state."""
    return IR.pulses_to_base64(bits_to_pulses(build_bits(power, temp, fan, swing)))
