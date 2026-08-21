"""Gree air conditioners, and the brands that OEM the protocol (incl. Godrej).

`_gree.py` holds the protocol; this module is the thin Home Assistant-facing
layer that declares capabilities and registers the codecs.

Two are registered:

* ``gree_ac``   -- generic Gree, using Gree's own fan values.
* ``godrej_ac`` -- the slug existing config entries already reference. Same
  protocol, restricted to the modes this remote actually has, and keeping the
  fan values that were read off real captured frames (see FAN_VALUES below).
"""
from __future__ import annotations

from tinytuya.Contrib.IRRemoteControlDevice import IRRemoteControlDevice as IR

from . import ClimateCodec, register
from . import _gree
from ._gree import HVAC_TO_MODE, SWING_NAMES

# Preset names are Home Assistant's standard ones so the frontend translates
# them: "boost" is what HA calls the thing this remote's TURBO button does.
PRESET_NONE = "none"
PRESET_BOOST = "boost"
PRESET_SLEEP = "sleep"

# Before this was recognised as Gree, the ten swing positions were exposed by
# index because their meaning was unknown. Home Assistant restores swing_mode
# from the recorder as a plain string, so an upgraded install would come back
# with a name that no longer exists. Translate instead of dropping it.
LEGACY_SWING_ALIASES = {
    "fixed": "last position",
    "pattern 1": "auto",
    "pattern 2": "up",
    "pattern 3": "middle up",
    "pattern 4": "middle",
    "pattern 5": "middle down",
    "pattern 6": "down",
    "pattern 7": "down auto",
    "pattern 8": "middle auto",
    "pattern 9": "up auto",
}


class _GreeBase(ClimateCodec):
    """Shared Gree behaviour. Not registered on its own."""

    min_temp = float(_gree.TEMP_MIN_C)
    max_temp = float(_gree.TEMP_MAX_C)
    temp_step = 1.0

    hvac_modes = ["off", "auto", "cool", "dry", "fan_only", "heat"]
    fan_modes = ["auto", "low", "medium", "high"]
    swing_modes = SWING_NAMES
    preset_modes = [PRESET_NONE, PRESET_BOOST, PRESET_SLEEP]

    #: fan label -> the 2-bit value in the frame.
    fan_values = _gree.GREE_FAN

    def encode(
        self,
        *,
        power: bool,
        hvac_mode: str,
        temp: float,
        fan: str | None,
        swing: str | None,
        preset: str | None,
    ) -> str:
        state = _gree.build_state(
            power=power,
            # An AC frame always carries a mode, even when powering off, so an
            # "off" hvac_mode falls back to cool rather than being encoded.
            mode=HVAC_TO_MODE.get(hvac_mode, _gree.MODE_COOL),
            temp=temp,
            fan=self.fan_values.get(fan or "auto", self.fan_values["auto"]),
            swing=LEGACY_SWING_ALIASES.get(swing, swing) or SWING_NAMES[0],
            turbo=preset == PRESET_BOOST,
            sleep=preset == PRESET_SLEEP,
        )
        return IR.pulses_to_base64(_gree.bits_to_pulses(_gree.state_to_bits(state)))


@register
class GreeAC(_GreeBase):
    """Generic Gree air conditioner."""

    slug = "gree_ac"
    name = "Gree AC (and compatible)"


@register
class GodrejAC(_GreeBase):
    """Godrej air conditioner -- Gree protocol, YAW1F variant.

    Two deliberate departures from generic Gree:

    **Modes.** Restricted to what this remote has: Cool, Humid (Gree's `dry`)
    and Blow (Gree's `fan_only`). The protocol carries heat and auto, but the
    unit does not, and offering a button that does nothing is worse than not
    offering it.

    **Fan values.** Gree's canonical values are ``auto 0, low 1, medium 2,
    high 3``; the values below are rotated by two (``old = gree ^ 0b10``). They
    are kept because they came from labelled captures of this actual remote,
    whereas the Gree ordering is what the protocol *usually* means. Every other
    field agrees with Gree exactly, so this is a value-to-label question, not a
    structural one -- but it is unverified either way and worth one test against
    the real unit before it is changed.
    """

    slug = "godrej_ac"
    name = "Godrej AC"

    hvac_modes = ["off", "cool", "dry", "fan_only"]
    fan_values = {"medium": 0, "high": 1, "auto": 2, "low": 3}
