#!/usr/bin/env python3
"""Godrej/Gree AC frame synthesis -> Tuya IR hub base64.

Thin wrapper over the integration's protocol module so there is exactly one
implementation of the frame format. `custom_components/tuya_ir/codecs/_gree.py`
imports nothing from Home Assistant, which is what makes this possible.

The protocol is Gree (the "Godrej" name is the badge on the box). Because
frames are synthesized rather than learned, every state is available on demand:
an AC remote is stateful -- each press transmits the whole state as one burst,
so there is no "temperature up" code, only a distinct code per combination.
"""
import os
import sys

from tinytuya.Contrib.IRRemoteControlDevice import IRRemoteControlDevice as IR

sys.path.insert(
    0,
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                 "custom_components", "tuya_ir", "codecs"),
)

import _gree  # noqa: E402

TEMP_MIN, TEMP_MAX = _gree.TEMP_MIN_C, _gree.TEMP_MAX_C
SWING_NAMES = _gree.SWING_NAMES
MODES = ["cool", "dry", "fan_only", "auto", "heat"]

# The fan values read off this remote's captured frames. They are rotated by
# two from Gree's canonical ordering; see the note in codecs/gree_ac.py.
FAN = {"medium": 0, "med": 0, "high": 1, "auto": 2, "low": 3}


def build_state(power=True, mode="cool", temp=24, fan="auto",
                swing="last position", turbo=False, sleep=False):
    if fan not in FAN:
        raise ValueError(f"fan must be one of {sorted(set(FAN))}, got {fan!r}")
    if swing not in SWING_NAMES:
        raise ValueError(f"swing must be one of {SWING_NAMES}, got {swing!r}")
    if mode not in _gree.HVAC_TO_MODE:
        raise ValueError(f"mode must be one of {sorted(_gree.HVAC_TO_MODE)}, got {mode!r}")
    return _gree.build_state(
        power=power, mode=_gree.HVAC_TO_MODE[mode], temp=temp,
        fan=FAN[fan], swing=swing, turbo=turbo, sleep=sleep,
    )


def describe(state):
    return _gree.describe(state, fan_values=FAN)


def decode(code_or_pulses):
    """base64 or pulse list -> the 8-byte Gree state, or None if it isn't Gree."""
    pulses = (IR.base64_to_pulses(code_or_pulses)
              if isinstance(code_or_pulses, str) else code_or_pulses)
    bits = _gree.decode_pulses(pulses)
    return _gree.bits_to_state(bits) if bits else None


def encode(power=True, mode="cool", temp=24, fan="auto",
           swing="last position", turbo=False, sleep=False):
    """Return the Tuya-hub base64 code for the requested AC state."""
    state = build_state(power, mode, temp, fan, swing, turbo, sleep)
    return IR.pulses_to_base64(_gree.bits_to_pulses(_gree.state_to_bits(state)))
