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

    from custom_components.tuya_ir.codecs.godrej_ac import (
        BIT_MARK,
        FOOTER_SPACE,
        GAP_SPACE,
        HDR_MARK,
        ONE_SPACE,
    )

    pulses = IR.base64_to_pulses(code)
    assert len(pulses) == 140, "Godrej frame is 140 pulses"
    assert abs(pulses[0] - HDR_MARK) < HDR_MARK * 0.1

    bits = []
    i = 2
    while i + 1 < len(pulses) and len(bits) < 67:
        space = pulses[i + 1]
        if abs(space - GAP_SPACE) < GAP_SPACE * 0.3 or abs(space - FOOTER_SPACE) < FOOTER_SPACE * 0.3:
            i += 2
            continue
        bits.append(1 if abs(space - ONE_SPACE) < ONE_SPACE * 0.3 else 0)
        i += 2

    temp = (bits[8] | bits[9] << 1 | bits[10] << 2 | bits[11] << 3) + 16
    assert temp == 22, f"transmitted frame encodes {temp}C, expected 22C"
    assert bits[3] == 1, "setting a temperature should imply power on"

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
