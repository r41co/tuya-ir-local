"""The Gree codec: capability surface, frame correctness, and no regressions.

The Godrej AC turned out to be running the Gree protocol -- see `_gree.py` for
the evidence. These tests hold that conclusion in place: the frames this codec
emits must still be byte-identical to the ones the pre-Gree implementation
emitted, because those were verified against the physical remote.
"""
import pytest
from tinytuya.Contrib.IRRemoteControlDevice import IRRemoteControlDevice as IR

from custom_components.tuya_ir import codecs
from custom_components.tuya_ir.codecs import _gree
from custom_components.tuya_ir.codecs.gree_ac import (
    LEGACY_SWING_ALIASES,
    PRESET_BOOST,
    PRESET_NONE,
    PRESET_SLEEP,
)


def _decode(code: str) -> list[int]:
    """base64 -> pulses -> 67 bits -> the 8-byte Gree state."""
    bits = _gree.decode_pulses(IR.base64_to_pulses(code))
    assert bits is not None, "emitted code does not decode as a Gree frame"
    return _gree.bits_to_state(bits)


# The pre-Gree implementation read the fan field rotated by two. Testing against
# the unit settled it: commanding "high" made the fan audibly quieter. So these
# frames are still exactly right -- only the labels moved. Translating here
# rather than re-freezing the codes keeps them anchored to the original
# hardware-verified capture.
LEGACY_FAN_LABELS = {"medium": "auto", "high": "low", "auto": "medium", "low": "high"}

# Codes captured from the implementation that predates the Gree discovery, which
# was itself verified bit-for-bit against 70 frames from the physical remote.
# Any change to these is a change to what the AC receives.
GOLDEN_PRE_GREE = {
    (True, 24, "auto", "fixed"): (
        "kSPJEXgCrwZ4AkMCeAJDAngCrwZ4AkMCeAKvBngCQwJ4AkMCeAJDAngCQwJ4AkMCeAKvBngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCrwZ4Aq8GeAJDAngCQwJ4AkMCeAJDAngCQwJ4Aq8GeAJDAngCrwZ4AkMCeAJDAngCrwZ4AkMCeAINT3gCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4Aq8GeAJDAngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4Aq8GeAJDAngCrwZ4Aq8GeALkYg=="
    ),
    (True, 16, "low", "pattern 4"): (
        "kSPJEXgCrwZ4AkMCeAJDAngCrwZ4Aq8GeAKvBngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCrwZ4Aq8GeAJDAngCQwJ4AkMCeAJDAngCQwJ4Aq8GeAJDAngCrwZ4AkMCeAJDAngCrwZ4AkMCeAINT3gCQwJ4AkMCeAKvBngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4Aq8GeAJDAngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4Aq8GeAJDAngCrwZ4AkMCeALkYg=="
    ),
    (True, 30, "high", "pattern 9"): (
        "kSPJEXgCrwZ4AkMCeAJDAngCrwZ4Aq8GeAJDAngCrwZ4AkMCeAJDAngCrwZ4Aq8GeAKvBngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCrwZ4Aq8GeAJDAngCQwJ4AkMCeAJDAngCQwJ4Aq8GeAJDAngCrwZ4AkMCeAJDAngCrwZ4AkMCeAINT3gCrwZ4Aq8GeAJDAngCrwZ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4Aq8GeAJDAngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4Aq8GeAKvBngCQwJ4AkMCeALkYg=="
    ),
    (False, 22, "medium", "pattern 1"): (
        "kSPJEXgCrwZ4AkMCeAJDAngCQwJ4AkMCeAJDAngCrwZ4AkMCeAJDAngCrwZ4Aq8GeAJDAngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCrwZ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4Aq8GeAJDAngCrwZ4AkMCeAJDAngCrwZ4AkMCeAINT3gCrwZ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4Aq8GeAJDAngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4AkMCeAJDAngCQwJ4Aq8GeAKvBngCQwJ4AkMCeALkYg=="
    ),
}


@pytest.mark.parametrize(("key", "expected"), sorted(GOLDEN_PRE_GREE.items(), key=repr))
def test_matches_pre_gree_implementation(key, expected):
    """Rewriting on top of Gree must not have changed a single emitted byte."""
    power, temp, legacy_fan, legacy_swing = key
    codec = codecs.get("godrej_ac")
    assert (
        codec.encode(
            power=power,
            hvac_mode="cool" if power else "off",
            temp=temp,
            fan=LEGACY_FAN_LABELS[legacy_fan],
            swing=LEGACY_SWING_ALIASES[legacy_swing],
            preset=PRESET_NONE,
        )
        == expected
    )


def test_legacy_swing_names_still_resolve():
    """A state restored from before the rename must not silently change position."""
    codec = codecs.get("godrej_ac")
    for legacy, current in LEGACY_SWING_ALIASES.items():
        args = dict(power=True, hvac_mode="cool", temp=24, fan="auto", preset=PRESET_NONE)
        assert codec.encode(swing=legacy, **args) == codec.encode(swing=current, **args)


def test_fan_labels_use_gree_ordering():
    """Confirmed by ear against the unit: "high" must be the loud one."""
    codec = codecs.get("godrej_ac")
    assert codec.fan_values == {"auto": 0, "low": 1, "medium": 2, "high": 3}
    for label, expected in codec.fan_values.items():
        code = codec.encode(power=True, hvac_mode="cool", temp=24, fan=label,
                            swing="last position", preset=PRESET_NONE)
        assert _gree._get(_decode(code), _gree.FAN) == expected


def test_registry_exposes_both_gree_codecs():
    available = codecs.available()
    assert available["godrej_ac"] == "Godrej AC"
    assert "gree_ac" in available


@pytest.mark.parametrize(
    ("hvac_mode", "expected"),
    [
        ("cool", _gree.MODE_COOL),
        ("dry", _gree.MODE_DRY),        # the remote's HUMID
        ("fan_only", _gree.MODE_FAN),   # the remote's BLOW
    ],
)
def test_modes_reach_the_wire(hvac_mode, expected):
    """The whole point of the Gree rebase: mode is no longer hard-locked to cool."""
    code = codecs.get("godrej_ac").encode(
        power=True, hvac_mode=hvac_mode, temp=24, fan="auto",
        swing="last position", preset=PRESET_NONE,
    )
    assert _gree._get(_decode(code), _gree.MODE) == expected


@pytest.mark.parametrize(
    ("preset", "field", "expected"),
    [
        (PRESET_BOOST, _gree.TURBO, 1),
        (PRESET_SLEEP, _gree.SLEEP, 1),
        (PRESET_NONE, _gree.TURBO, 0),
        (PRESET_NONE, _gree.SLEEP, 0),
    ],
)
def test_presets_reach_the_wire(preset, field, expected):
    code = codecs.get("godrej_ac").encode(
        power=True, hvac_mode="cool", temp=24, fan="auto",
        swing="last position", preset=preset,
    )
    assert _gree._get(_decode(code), field) == expected


def test_power_off_still_carries_a_mode():
    """An AC frame always names a mode; off must not encode mode 0 by accident."""
    code = codecs.get("godrej_ac").encode(
        power=False, hvac_mode="cool", temp=24, fan="auto",
        swing="last position", preset=PRESET_NONE,
    )
    state = _decode(code)
    assert _gree._get(state, _gree.POWER) == 0
    assert _gree._get(state, _gree.MODEL_A) == 0  # YAW1F mirrors power here
    assert _gree._get(state, _gree.MODE) == _gree.MODE_COOL


def test_checksum_holds_across_the_whole_state_space():
    """Every reachable state must produce a frame the AC will not reject."""
    codec = codecs.get("godrej_ac")
    checked = 0
    for hvac_mode in codec.hvac_modes:
        if hvac_mode == "off":
            continue
        for temp in range(int(codec.min_temp), int(codec.max_temp) + 1):
            for fan in codec.fan_modes:
                for swing in codec.swing_modes:
                    for preset in codec.preset_modes:
                        state = _decode(
                            codec.encode(power=True, hvac_mode=hvac_mode, temp=temp,
                                         fan=fan, swing=swing, preset=preset)
                        )
                        assert state[7] >> 4 == _gree.checksum(state)
                        checked += 1
    assert checked == 3 * 15 * 4 * 10 * 3


def test_swing_names_are_the_gree_positions():
    """The ten patterns were never arbitrary -- they are Gree's SwingV values."""
    codec = codecs.get("godrej_ac")
    assert codec.swing_modes == [
        "last position", "auto", "up", "middle up", "middle",
        "middle down", "down", "down auto", "middle auto", "up auto",
    ]
    for name, swing_v, swing_auto in _gree.SWING_MODES:
        state = _decode(
            codec.encode(power=True, hvac_mode="cool", temp=24, fan="auto",
                         swing=name, preset=PRESET_NONE)
        )
        assert _gree._get(state, _gree.SWING_V) == swing_v
        assert _gree._get(state, _gree.SWING_AUTO) == swing_auto


def test_godrej_hides_modes_the_unit_does_not_have():
    """The protocol carries heat and auto; this unit does not, so neither do we."""
    assert codecs.get("godrej_ac").hvac_modes == ["off", "cool", "dry", "fan_only"]
    assert "heat" in codecs.get("gree_ac").hvac_modes


def test_state_and_pulse_round_trips():
    state = _gree.build_state(power=True, mode=_gree.MODE_DRY, temp=27,
                              fan=1, swing="middle", turbo=True)
    bits = _gree.state_to_bits(state)
    assert len(bits) == 67
    assert _gree.bits_to_state(bits) == state
    pulses = _gree.bits_to_pulses(bits)
    assert len(pulses) == 140
    assert _gree.decode_pulses(pulses) == bits


def test_decode_rejects_a_foreign_frame():
    assert _gree.decode_pulses([560, 560] * 70) is None
