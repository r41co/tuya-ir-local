"""Config and options flow tests."""
from unittest.mock import MagicMock, patch

import pytest
from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tuya_ir.const import (
    CONF_APPLIANCES,
    CONF_CODEC,
    CONF_DEVICE_ID,
    CONF_LOCAL_KEY,
    CONF_PROTOCOL,
    DOMAIN,
)

USER_INPUT = {
    CONF_HOST: "192.168.1.65",
    CONF_DEVICE_ID: "bfa1b2c3d4e5f60718293a",
    CONF_LOCAL_KEY: "0123456789abcdef",
    CONF_PROTOCOL: 3.5,
}


@pytest.fixture
def patched_hub():
    """Patch the transport in both the flow and the setup path."""
    instance = MagicMock()
    instance.available = True
    instance.repeater_enabled = False
    with (
        patch("custom_components.tuya_ir.config_flow.TuyaIRHub", return_value=instance),
        patch("custom_components.tuya_ir.TuyaIRHub", return_value=instance),
    ):
        yield instance


async def test_user_flow_success(hass: HomeAssistant, patched_hub) -> None:
    """Happy path creates an entry and validates by session negotiation."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == USER_INPUT
    assert result["options"] == {CONF_APPLIANCES: []}
    # Validation must use the session negotiation, not a status query.
    assert patched_hub.test_connection.called


async def test_user_flow_cannot_connect(hass: HomeAssistant) -> None:
    """A failed negotiation surfaces as a form error, not a crash."""
    hub = MagicMock()
    hub.test_connection.side_effect = Exception("bad key")
    with patch("custom_components.tuya_ir.config_flow.TuyaIRHub", return_value=hub):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], USER_INPUT
        )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


async def test_duplicate_hub_aborts(hass: HomeAssistant, patched_hub) -> None:
    """The same device ID cannot be added twice."""
    MockConfigEntry(
        domain=DOMAIN, data=USER_INPUT, unique_id=USER_INPUT[CONF_DEVICE_ID]
    ).add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_options_add_and_remove_appliance(hass: HomeAssistant, patched_hub) -> None:
    """Appliances can be added and removed after setup."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=USER_INPUT,
        options={CONF_APPLIANCES: []},
        unique_id=USER_INPUT[CONF_DEVICE_ID],
        title="IR Hub",
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    # add
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "add"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_NAME: "Bedroom AC", CONF_CODEC: "godrej_ac"}
    )
    await hass.async_block_till_done()
    assert result["data"][CONF_APPLIANCES] == [
        {CONF_NAME: "Bedroom AC", CONF_CODEC: "godrej_ac"}
    ]
    assert hass.states.get("climate.bedroom_ac") is not None

    # remove
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "remove"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_APPLIANCES: ["Bedroom AC"]}
    )
    await hass.async_block_till_done()
    assert result["data"][CONF_APPLIANCES] == []


async def test_options_rejects_duplicate_name(hass: HomeAssistant, patched_hub) -> None:
    """Two appliances cannot share a name."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=USER_INPUT,
        options={CONF_APPLIANCES: [{CONF_NAME: "Bedroom AC", CONF_CODEC: "godrej_ac"}]},
        unique_id=USER_INPUT[CONF_DEVICE_ID],
        title="IR Hub",
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "add"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_NAME: "Bedroom AC", CONF_CODEC: "godrej_ac"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_NAME: "duplicate_name"}


async def test_options_learn_success(hass: HomeAssistant, patched_hub) -> None:
    """Learning from the UI stores the code and reports success."""
    patched_hub.learn.return_value = "LEARNEDCODE1234"
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=USER_INPUT,
        options={CONF_APPLIANCES: []},
        unique_id=USER_INPUT[CONF_DEVICE_ID],
        title="IR Hub",
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "learn"}
    )
    assert result["type"] is FlowResultType.FORM

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"device": "TV", "command": "Volume Up", "timeout": 15},
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "learn_success"
    # Names are normalised so they are usable in YAML without quoting.
    assert result["description_placeholders"]["device"] == "tv"
    assert result["description_placeholders"]["command"] == "volume_up"

    state = hass.states.get("remote.ir_hub")
    assert state.attributes["devices"] == {"tv": ["volume_up"]}


async def test_options_learn_timeout(hass: HomeAssistant, patched_hub) -> None:
    """A press that never comes is a form error, not a stored empty code."""
    patched_hub.learn.return_value = None
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=USER_INPUT,
        options={CONF_APPLIANCES: []},
        unique_id=USER_INPUT[CONF_DEVICE_ID],
        title="IR Hub",
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "learn"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"device": "tv", "command": "power", "timeout": 5}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "learn_timeout"}
