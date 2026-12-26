"""Daikin air conditioners. `_daikin.py` holds the protocol."""
from __future__ import annotations

from tinytuya.Contrib.IRRemoteControlDevice import IRRemoteControlDevice as IR

from . import ClimateCodec, register
from . import _daikin

PRESET_NONE = "none"
PRESET_BOOST = "boost"  # the remote's POWERFUL button
PRESET_ECO = "eco"      # ECONO


@register
class DaikinAC(ClimateCodec):
    """Daikin, 280-bit protocol (ARC433**, ARC443A5, ARC466 remotes)."""

    slug = "daikin_ac"
    name = "Daikin AC (ARC433/443/466)"

    min_temp = float(_daikin.TEMP_MIN_C)
    max_temp = float(_daikin.TEMP_MAX_C)
    temp_step = 1.0

    hvac_modes = ["off", "auto", "cool", "dry", "fan_only", "heat"]
    fan_modes = list(_daikin.FAN)
    swing_modes = ["off", "vertical", "horizontal", "both"]
    preset_modes = [PRESET_NONE, PRESET_BOOST, PRESET_ECO]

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
        state = _daikin.build_state(
            power=power,
            mode=_daikin.HVAC_TO_MODE.get(hvac_mode, _daikin.MODE_COOL),
            temp=temp,
            fan=_daikin.FAN.get(fan or "auto", _daikin.FAN["auto"]),
            swing_v=swing in ("vertical", "both"),
            swing_h=swing in ("horizontal", "both"),
            powerful=preset == PRESET_BOOST,
            econo=preset == PRESET_ECO,
        )
        return IR.pulses_to_base64(_daikin.state_to_pulses(state))
