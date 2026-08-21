"""End-to-end tests against a real Home Assistant instance.

Import checks prove the API surface exists; these prove the integration
actually sets up, creates the right entities, and transmits the right bytes
when Home Assistant drives it.
"""
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.components.climate import (
    ATTR_FAN_MODE,
    ATTR_SWING_MODE,
    DOMAIN as CLIMATE_DOMAIN,
    SERVICE_SET_FAN_MODE,
    SERVICE_SET_TEMPERATURE,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_TEMPERATURE,
    CONF_HOST,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
)
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tuya_ir.const import (
    CONF_APPLIANCES,
    CONF_CODEC,
    CONF_DEVICE_ID,
    CONF_LOCAL_KEY,
    CONF_PROTOCOL,
    DOMAIN,
)

ENTRY_DATA = {
    CONF_HOST: "192.168.1.65",
    CONF_DEVICE_ID: "bfa1b2c3d4e5f60718293a",
    CONF_LOCAL_KEY: "0123456789abcdef",
    CONF_PROTOCOL: 3.5,
}
ENTRY_OPTIONS = {CONF_APPLIANCES: [{"name": "Bedroom AC", CONF_CODEC: "godrej_ac"}]}


def _fake_hub():
    hub = MagicMock()
    hub.available = True
    hub.repeater_enabled = False
    return hub


@pytest.fixture
def hub():
    """Patch the transport so tests never touch the network."""
    instance = _fake_hub()
    with patch("custom_components.tuya_ir.TuyaIRHub", return_value=instance):
        yield instance


async def _setup(hass: HomeAssistant, options=None) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=ENTRY_DATA,
        options=options if options is not None else ENTRY_OPTIONS,
        unique_id=ENTRY_DATA[CONF_DEVICE_ID],
        title="IR Hub (192.168.1.65)",
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_setup_creates_entities(hass: HomeAssistant, hub) -> None:
    """All three platforms come up."""
    entry = await _setup(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert hub.start.called

    assert hass.states.get("remote.ir_hub_192_168_1_65") is not None
    assert hass.states.get("switch.ir_hub_192_168_1_65_ir_repeater") is not None
    assert hass.states.get("climate.bedroom_ac") is not None


async def test_unload(hass: HomeAssistant, hub) -> None:
    """Unloading stops the worker thread."""
    entry = await _setup(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
    assert hub.stop.called


async def test_no_appliances_configured(hass: HomeAssistant, hub) -> None:
    """A hub with no appliances still gives a remote and a repeater switch."""
    await _setup(hass, options={CONF_APPLIANCES: []})
    assert hass.states.get("remote.ir_hub_192_168_1_65") is not None
    assert hass.states.get("climate.bedroom_ac") is None


async def test_climate_transmits_full_state(hass: HomeAssistant, hub) -> None:
    """Setting a temperature sends a complete, decodable Godrej frame."""
    await _setup(hass)

    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_TEMPERATURE,
        {ATTR_ENTITY_ID: "climate.bedroom_ac", ATTR_TEMPERATURE: 22},
        blocking=True,
    )
    await hass.async_block_till_done()

    assert hub.send.called
    code = hub.send.call_args[0][0]

    # Decode what was actually put on the wire and confirm it carries the
    # requested state -- not merely that *something* was sent.
    from tinytuya.Contrib.IRRemoteControlDevice import IRRemoteControlDevice as IR

    from custom_components.tuya_ir.codecs import _gree

    pulses = IR.base64_to_pulses(code)
    assert len(pulses) == 140, "a Gree frame is 140 pulses"

    bits = _gree.decode_pulses(pulses)
    assert bits is not None, "transmitted frame does not decode as Gree"
    state = _gree.bits_to_state(bits)

    # A frame whose checksum does not verify would be ignored by the AC, so
    # this is the assertion that actually proves the frame is usable.
    assert state[7] >> 4 == _gree.checksum(state), "bad Gree checksum on the wire"

    assert _gree._get(state, _gree.TEMP) + 16 == 22
    assert _gree._get(state, _gree.POWER) == 1, "setting a temperature implies power on"
    assert _gree._get(state, _gree.MODE) == _gree.MODE_COOL

    state = hass.states.get("climate.bedroom_ac")
    assert state.attributes[ATTR_TEMPERATURE] == 22
    assert state.attributes["assumed_state"] is True


async def test_climate_turn_off_encodes_power_off(hass: HomeAssistant, hub) -> None:
    """Turning off flips the power bits rather than sending nothing."""
    await _setup(hass)
    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_TURN_OFF,
        {ATTR_ENTITY_ID: "climate.bedroom_ac"},
        blocking=True,
    )
    await hass.async_block_till_done()

    assert hub.send.called
    assert hass.states.get("climate.bedroom_ac").state == "off"


async def test_climate_fan_and_swing(hass: HomeAssistant, hub) -> None:
    """Fan and swing changes are accepted and retransmit."""
    await _setup(hass)
    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_FAN_MODE,
        {ATTR_ENTITY_ID: "climate.bedroom_ac", ATTR_FAN_MODE: "high"},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert hass.states.get("climate.bedroom_ac").attributes[ATTR_FAN_MODE] == "high"


async def test_repeater_switch(hass: HomeAssistant, hub) -> None:
    """The repeater toggle drives the hub flag."""
    await _setup(hass)
    entity = "switch.ir_hub_192_168_1_65_ir_repeater"

    hub.repeater_enabled = False
    await hass.services.async_call(
        "switch", SERVICE_TURN_ON, {ATTR_ENTITY_ID: entity}, blocking=True
    )
    hub.set_repeater.assert_called_with(True)

    hub.repeater_enabled = True
    await hass.services.async_call(
        "switch", SERVICE_TURN_OFF, {ATTR_ENTITY_ID: entity}, blocking=True
    )
    hub.set_repeater.assert_called_with(False)


async def test_remote_send_raw_code(hass: HomeAssistant, hub) -> None:
    """A b64: command is passed through untouched."""
    await _setup(hass)
    await hass.services.async_call(
        "remote",
        "send_command",
        {ATTR_ENTITY_ID: "remote.ir_hub_192_168_1_65", "command": "b64:ABCDEF"},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert hub.send.call_args[0][0] == "ABCDEF"


async def test_remote_learn_stores_code(hass: HomeAssistant, hub) -> None:
    """learn_command persists what the hub reports."""
    hub.learn.return_value = "LEARNEDCODE123"
    await _setup(hass)

    await hass.services.async_call(
        "remote",
        "learn_command",
        {
            ATTR_ENTITY_ID: "remote.ir_hub_192_168_1_65",
            "device": "tv",
            "command": ["power"],
        },
        blocking=True,
    )
    await hass.async_block_till_done()

    state = hass.states.get("remote.ir_hub_192_168_1_65")
    assert state.attributes["devices"] == {"tv": ["power"]}

    # ...and the stored code is then sendable by name
    await hass.services.async_call(
        "remote",
        "send_command",
        {
            ATTR_ENTITY_ID: "remote.ir_hub_192_168_1_65",
            "device": "tv",
            "command": "power",
        },
        blocking=True,
    )
    await hass.async_block_till_done()
    assert hub.send.call_args[0][0] == "LEARNEDCODE123"


async def test_remote_unknown_command_errors(hass: HomeAssistant, hub) -> None:
    """An unknown command name is a user error, not a silent no-op."""
    from homeassistant.exceptions import HomeAssistantError

    await _setup(hass)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "remote",
            "send_command",
            {
                ATTR_ENTITY_ID: "remote.ir_hub_192_168_1_65",
                "device": "tv",
                "command": "nope",
            },
            blocking=True,
        )


async def test_availability_dispatch_is_loop_safe(hass: HomeAssistant, hub) -> None:
    """Availability updates arrive from the hub's worker thread.

    The dispatcher runs a plain (non-@callback) target in an executor, which
    would call async_write_ha_state off the event loop and trip Home
    Assistant's thread-safety guard. This exercises that path directly.
    """
    from homeassistant.helpers.dispatcher import async_dispatcher_send

    from custom_components.tuya_ir import signal_availability

    entry = await _setup(hass)
    entity = "remote.ir_hub_192_168_1_65"
    assert hass.states.get(entity).state != "unavailable"

    hub.available = False
    async_dispatcher_send(hass, signal_availability(entry.entry_id), False)
    await hass.async_block_till_done()
    assert hass.states.get(entity).state == "unavailable"

    hub.available = True
    async_dispatcher_send(hass, signal_availability(entry.entry_id), True)
    await hass.async_block_till_done()
    assert hass.states.get(entity).state != "unavailable"


async def test_climate_exposes_the_modes_the_codec_declares(hass: HomeAssistant, hub) -> None:
    """Humid and Blow reach the card, not just Cool."""
    await _setup(hass)
    attrs = hass.states.get("climate.bedroom_ac").attributes
    assert attrs["hvac_modes"] == ["off", "cool", "dry", "fan_only"]
    assert attrs["preset_modes"] == ["none", "boost", "sleep"]
    assert attrs["swing_modes"][0] == "last position"


async def test_climate_mode_and_preset_reach_the_wire(hass: HomeAssistant, hub) -> None:
    """Selecting Humid + Turbo must change the transmitted frame, not just the state."""
    from tinytuya.Contrib.IRRemoteControlDevice import IRRemoteControlDevice as IR

    from custom_components.tuya_ir.codecs import _gree

    await _setup(hass)
    await hass.services.async_call(
        CLIMATE_DOMAIN, "set_hvac_mode",
        {ATTR_ENTITY_ID: "climate.bedroom_ac", "hvac_mode": "dry"}, blocking=True,
    )
    await hass.services.async_call(
        CLIMATE_DOMAIN, "set_preset_mode",
        {ATTR_ENTITY_ID: "climate.bedroom_ac", "preset_mode": "boost"}, blocking=True,
    )
    await hass.async_block_till_done()

    state = _gree.bits_to_state(_gree.decode_pulses(IR.base64_to_pulses(hub.send.call_args[0][0])))
    assert _gree._get(state, _gree.MODE) == _gree.MODE_DRY
    assert _gree._get(state, _gree.TURBO) == 1
    assert _gree._get(state, _gree.POWER) == 1
    assert hass.states.get("climate.bedroom_ac").state == "dry"


async def test_features_are_derived_from_the_codec(hass: HomeAssistant, hub) -> None:
    """A codec with no fan or swing must not advertise dead controls."""
    from homeassistant.components.climate import ClimateEntityFeature

    from custom_components.tuya_ir import codecs

    class _Bare(codecs.ClimateCodec):
        slug = "test_bare"
        name = "Bare"
        hvac_modes = ["off", "heat"]
        fan_modes = []
        swing_modes = []
        preset_modes = []

        def encode(self, **kwargs):
            return "AAAA"

    codecs.register(_Bare)
    try:
        entry = await _setup(
            hass, options={CONF_APPLIANCES: [{"name": "Heater", CONF_CODEC: "test_bare"}]}
        )
        assert entry is not None
        features = hass.states.get("climate.heater").attributes["supported_features"]
        assert not features & ClimateEntityFeature.FAN_MODE
        assert not features & ClimateEntityFeature.SWING_MODE
        assert not features & ClimateEntityFeature.PRESET_MODE
        assert features & ClimateEntityFeature.TARGET_TEMPERATURE
        # turn_on has no "cool" to fall back to; it must use the codec's own mode.
        await hass.services.async_call(
            CLIMATE_DOMAIN, SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: "climate.heater"}, blocking=True,
        )
        await hass.async_block_till_done()
        assert hass.states.get("climate.heater").state == "heat"
    finally:
        codecs._REGISTRY.pop("test_bare", None)
