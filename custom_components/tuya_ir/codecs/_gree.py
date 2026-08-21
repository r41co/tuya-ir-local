"""Gree air-conditioner IR protocol.

The frame Godrej ACs transmit is the **Gree** protocol. That was not obvious --
it was originally reverse-engineered from scratch as an unnamed "LG-extended"
format -- but it is verifiable, not a resemblance:

    block footer bits[32:35]          = 0b010  == kGreeBlockFooter
    baseline state                    = 19 0E 60 50 06 20 00 30
    byte3 high nibble                 = 0b0101 == Gree's constant
    byte5 high bits                   = 0b100  == Gree's constant
    the ten "unmapped" swing patterns = the kGreeSwingV constants, in order
    power mirrored at bits 3 and 22   = Gree YAW1F, where ModelA tracks power
    Kelvinator block checksum         = 1200/1200 exact vs the previous codec

That last one also explains the previously unexplained `+12` in the old
checksum: it is the sum of the nibbles that never varied while only cool mode
was reachable --
`(byte2 & 0xF) + (byte3 & 0xF) + (byte4 >> 4) + (byte5 >> 4) + (byte6 >> 4) + 10`
= `0 + 0 + 0 + 2 + 0 + 10`. A curve fit that holds right up until you set a
timer or a horizontal swing, which is why the real checksum is computed here.

Wire format -- 38 kHz, 67 data bits (LSB-first) in two blocks:

    header(9105/4553) -> bits 0..31 + footer 0b010 -> gap(632/20237)
                      -> bits 32..63               -> footer(632/25316)
    bit mark 632us; space 579us = 0, 1711us = 1     ->  140 pulses

State layout (8 bytes, LSB-first within each byte):

    byte 0  Mode:3  Power:1  Fan:2  SwingAuto:1  Sleep:1
    byte 1  Temp:4  TimerHalfHr:1  TimerTensHr:2  TimerEnabled:1
    byte 2  TimerHours:4  Turbo:1  Light:1  ModelA:1  Xfan:1
    byte 3  ...:2  TempExtraDegreeF:1  UseFahrenheit:1  const 0b0101:4
    byte 4  SwingV:4  SwingH:3  ...:1
    byte 5  ...:5  const:3
    byte 6  (unused)
    byte 7  ...:4  Checksum:4

Only the fields confirmed against real captures are exposed. Timer, horizontal
swing, I-Feel and Fahrenheit are left at their baseline values: their bit
positions are known from Gree, but nothing here has been tested against
hardware, and a wrong guess in the checksum's input nibbles corrupts the whole
frame.
"""
from __future__ import annotations

# --- timings (microseconds) ------------------------------------------------
HDR_MARK, HDR_SPACE = 9105, 4553
BIT_MARK, ONE_SPACE, ZERO_SPACE = 632, 1711, 579
GAP_SPACE, FOOTER_SPACE = 20237, 25316
CARRIER_HZ = 38000

BLOCK_FOOTER = (0, 1, 0)  # kGreeBlockFooter, 0b010 LSB-first
STATE_LEN = 8

# --- field offsets, as (byte, bit, width) ----------------------------------
MODE = (0, 0, 3)
POWER = (0, 3, 1)
FAN = (0, 4, 2)
SWING_AUTO = (0, 6, 1)
SLEEP = (0, 7, 1)
TEMP = (1, 0, 4)
TURBO = (2, 4, 1)
LIGHT = (2, 5, 1)
MODEL_A = (2, 6, 1)
XFAN = (2, 7, 1)
SWING_V = (4, 0, 4)

# Baseline frame: cool, on, display lit, YAW1F. Everything variable is
# overwritten; everything else is a Gree constant we must not disturb.
BASELINE = (0x19, 0x0E, 0x60, 0x50, 0x06, 0x20, 0x00, 0x30)

# --- field values ----------------------------------------------------------
MODE_AUTO, MODE_COOL, MODE_DRY, MODE_FAN, MODE_HEAT, MODE_ECONO = range(6)

# Home Assistant HVACMode string -> Gree mode value.
HVAC_TO_MODE = {
    "auto": MODE_AUTO,
    "cool": MODE_COOL,
    "dry": MODE_DRY,        # the remote calls this HUMID
    "fan_only": MODE_FAN,   # the remote calls this BLOW
    "heat": MODE_HEAT,
}

# Gree's own fan values.
GREE_FAN = {"auto": 0, "low": 1, "medium": 2, "high": 3}

# The ten kGreeSwingV constants. `auto` here is Gree's SwingAuto bit, which is
# set for the sweeping positions and clear for the fixed ones.
SWING_MODES: list[tuple[str, int, int]] = [
    # (name,          SwingV, SwingAuto)
    ("last position", 0b0000, 0),
    ("auto", 0b0001, 1),
    ("up", 0b0010, 0),
    ("middle up", 0b0011, 0),
    ("middle", 0b0100, 0),
    ("middle down", 0b0101, 0),
    ("down", 0b0110, 0),
    ("down auto", 0b0111, 1),
    ("middle auto", 0b1001, 1),
    ("up auto", 0b1011, 1),
]
SWING_NAMES = [name for name, _, _ in SWING_MODES]
_SWING_BY_NAME = {name: (v, a) for name, v, a in SWING_MODES}

TEMP_MIN_C, TEMP_MAX_C = 16, 30  # Gree's field spans 16..31; 30 matches the remote

CHECKSUM_START = 10  # kKelvinatorChecksumStart


def _set(state: list[int], field: tuple[int, int, int], value: int) -> None:
    byte, shift, width = field
    mask = ((1 << width) - 1) << shift
    state[byte] = (state[byte] & ~mask) | ((value << shift) & mask)


def _get(state: list[int], field: tuple[int, int, int]) -> int:
    byte, shift, width = field
    return (state[byte] >> shift) & ((1 << width) - 1)


def checksum(state: list[int]) -> int:
    """Kelvinator block checksum: low nibbles of bytes 0-3, high of 4-6, +10."""
    return (
        CHECKSUM_START
        + sum(state[i] & 0xF for i in range(4))
        + sum(state[i] >> 4 for i in range(4, 7))
    ) & 0xF


def build_state(
    *,
    power: bool = True,
    mode: int = MODE_COOL,
    temp: float = 24,
    fan: int = 0,
    swing: str = "last position",
    turbo: bool = False,
    light: bool = True,
    sleep: bool = False,
    xfan: bool = False,
) -> list[int]:
    """Assemble the 8-byte Gree state for one appliance state."""
    state = list(BASELINE)

    on = 1 if power else 0
    _set(state, POWER, on)
    # YAW1F mirrors power into ModelA. This is what put "power" at bits 3 and
    # 22 in the original reverse engineering.
    _set(state, MODEL_A, on)

    _set(state, MODE, mode & 0b111)
    _set(state, TEMP, max(TEMP_MIN_C, min(TEMP_MAX_C, int(round(temp)))) - 16)
    _set(state, FAN, fan & 0b11)

    swing_v, swing_auto = _SWING_BY_NAME.get(swing, _SWING_BY_NAME["last position"])
    _set(state, SWING_V, swing_v)
    _set(state, SWING_AUTO, swing_auto)

    _set(state, TURBO, int(turbo))
    _set(state, LIGHT, int(light))
    _set(state, SLEEP, int(sleep))
    _set(state, XFAN, int(xfan))

    state[7] = (state[7] & 0x0F) | (checksum(state) << 4)
    return state


def state_to_bits(state: list[int]) -> list[int]:
    """8 state bytes -> the 67 data bits on the wire (LSB-first, footer spliced in)."""
    bits: list[int] = []
    for byte in state:
        bits.extend((byte >> i) & 1 for i in range(8))
    return bits[:32] + list(BLOCK_FOOTER) + bits[32:]


def bits_to_state(bits: list[int]) -> list[int]:
    """Inverse of state_to_bits: drop the block footer and repack to bytes."""
    data = bits[:32] + bits[35:]
    return [
        sum(b << i for i, b in enumerate(data[n * 8 : n * 8 + 8]))
        for n in range(STATE_LEN)
    ]


def bits_to_pulses(bits: list[int]) -> list[int]:
    """Render data bits into alternating mark/space durations (microseconds)."""
    pulses = [HDR_MARK, HDR_SPACE]
    for i in range(35):
        pulses += [BIT_MARK, ONE_SPACE if bits[i] else ZERO_SPACE]
    pulses += [BIT_MARK, GAP_SPACE]
    for i in range(35, 67):
        pulses += [BIT_MARK, ONE_SPACE if bits[i] else ZERO_SPACE]
    pulses += [BIT_MARK, FOOTER_SPACE]
    return pulses


def decode_pulses(pulses: list[int], tol: float = 0.30) -> list[int] | None:
    """Recover the 67 data bits from captured timings, or None if it isn't Gree."""

    def near(value: int, want: int) -> bool:
        return abs(value - want) <= want * tol

    if len(pulses) < 140 or not (near(pulses[0], HDR_MARK) and near(pulses[1], HDR_SPACE)):
        return None
    bits: list[int] = []
    i = 2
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


def describe(state: list[int], fan_values: dict[str, int] | None = None) -> str:
    """Human-readable summary of a decoded state, for tools and logs.

    `fan_values` is the codec's own label->value map. It matters because not
    every unit agrees with Gree's canonical fan ordering, and printing the
    wrong speed while debugging a fan bug is worse than printing a raw number.
    """
    mode_names = ["auto", "cool", "dry", "fan_only", "heat", "econo"]
    mode = _get(state, MODE)
    swing_v, swing_auto = _get(state, SWING_V), _get(state, SWING_AUTO)
    swing = next(
        (n for n, v, a in SWING_MODES if v == swing_v and a == swing_auto),
        f"unknown(v={swing_v},auto={swing_auto})",
    )
    fan_names = {v: k for k, v in (fan_values or GREE_FAN).items()}
    flags = [
        name
        for name, field in (("turbo", TURBO), ("xfan", XFAN), ("sleep", SLEEP), ("light", LIGHT))
        if _get(state, field)
    ]
    return (
        f"power={'on' if _get(state, POWER) else 'off'} "
        f"mode={mode_names[mode] if mode < len(mode_names) else mode} "
        f"temp={_get(state, TEMP) + 16}C "
        f"fan={fan_names.get(_get(state, FAN), _get(state, FAN))} "
        f"swing={swing}"
        + (f" [{', '.join(flags)}]" if flags else "")
    )
