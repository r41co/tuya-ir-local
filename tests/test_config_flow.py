"""Config, reconfigure and subentry flow tests."""
from unittest.mock import MagicMock, patch

import pytest
from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tuya_ir.const import (
    CONF_CODEC,
    CONF_COMMAND,
    CONF_DEVICE_ID,
    CONF_LOCAL_KEY,
    CONF_NAMESPACE,
    CONF_PROTOCOL,
    CONF_TIMEOUT,
    DOMAIN,
    SUBENTRY_APPLIANCE,
    SUBENTRY_REMOTE,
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


async def _loaded_entry(hass: HomeAssistant, **kwargs) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=USER_INPUT,
        unique_id=USER_INPUT[CONF_DEVICE_ID],
        title="IR Hub",
        version=2,
        **kwargs,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _subentries(entry, kind):
    return [s for s in entry.subentries.values() if s.subentry_type == kind]


# --------------------------------------------------------------- config flow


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


async def test_reconfigure_updates_credentials(hass: HomeAssistant, patched_hub) -> None:
    """A rotated local key is fixed in place, not by re-adding the hub."""
    entry = await _loaded_entry(hass)
    result = await entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_LOCAL_KEY: "fedcba9876543210"}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_LOCAL_KEY] == "fedcba9876543210"


async def test_reconfigure_rejects_a_different_hub(hass: HomeAssistant, patched_hub) -> None:
    """Pasting another hub's ID must not silently rebind this entry's devices."""
    entry = await _loaded_entry(hass)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_DEVICE_ID: "bf00000000000000000000"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_hub"


# ------------------------------------------------------------ subentry flows


async def _add_subentry(hass, entry, kind, user_input):
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, kind), context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], user_input
    )
    await hass.async_block_till_done()
    return result


async def test_add_appliance_subentry(hass: HomeAssistant, patched_hub) -> None:
    """An appliance becomes a subentry, a device and a climate entity."""
    entry = await _loaded_entry(hass)
    result = await _add_subentry(
        hass, entry, SUBENTRY_APPLIANCE, {CONF_NAME: "Bedroom AC", CONF_CODEC: "godrej_ac"}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    (sub,) = _subentries(entry, SUBENTRY_APPLIANCE)
    assert sub.title == "Bedroom AC"
    assert sub.data[CONF_CODEC] == "godrej_ac"
    assert hass.states.get("climate.bedroom_ac") is not None


async def test_appliance_rejects_duplicate_name(hass: HomeAssistant, patched_hub) -> None:
    entry = await _loaded_entry(hass)
    await _add_subentry(
        hass, entry, SUBENTRY_APPLIANCE, {CONF_NAME: "Bedroom AC", CONF_CODEC: "godrej_ac"}
    )
    result = await _add_subentry(
        hass, entry, SUBENTRY_APPLIANCE, {CONF_NAME: "Bedroom AC", CONF_CODEC: "godrej_ac"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_NAME: "duplicate_name"}


async def test_reconfigure_appliance_swaps_codec(hass: HomeAssistant, patched_hub) -> None:
    entry = await _loaded_entry(hass)
    await _add_subentry(
        hass, entry, SUBENTRY_APPLIANCE, {CONF_NAME: "Bedroom AC", CONF_CODEC: "godrej_ac"}
    )
    (sub,) = _subentries(entry, SUBENTRY_APPLIANCE)

    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_APPLIANCE),
        context={"source": "reconfigure", "subentry_id": sub.subentry_id},
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_NAME: "Bedroom AC", CONF_CODEC: "gree_ac"}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    (sub,) = _subentries(entry, SUBENTRY_APPLIANCE)
    assert sub.data[CONF_CODEC] == "gree_ac"
    # The Gree codec is unrestricted, so heat appears where it did not before.
    assert "heat" in hass.states.get("climate.bedroom_ac").attributes["hvac_modes"]


async def test_removing_an_appliance_removes_its_entity(hass: HomeAssistant, patched_hub) -> None:
    entry = await _loaded_entry(hass)
    await _add_subentry(
        hass, entry, SUBENTRY_APPLIANCE, {CONF_NAME: "Bedroom AC", CONF_CODEC: "godrej_ac"}
    )
    (sub,) = _subentries(entry, SUBENTRY_APPLIANCE)

    hass.config_entries.async_remove_subentry(entry, sub.subentry_id)
    await hass.async_block_till_done()

    assert not _subentries(entry, SUBENTRY_APPLIANCE)
    assert hass.states.get("climate.bedroom_ac") is None


async def test_add_remote_subentry_then_learn(hass: HomeAssistant, patched_hub) -> None:
    """A learned remote gets its own device, entity and namespace."""
    entry = await _loaded_entry(hass)
    result = await _add_subentry(hass, entry, SUBENTRY_REMOTE, {CONF_NAME: "TV"})
    assert result["type"] is FlowResultType.CREATE_ENTRY

    (sub,) = _subentries(entry, SUBENTRY_REMOTE)
    assert sub.data[CONF_NAMESPACE] == "tv"
    assert hass.states.get("remote.tv") is not None

    patched_hub.learn.return_value = "AAECAwQFBgcICQoLDA0ODw=="
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_REMOTE),
        context={"source": "reconfigure", "subentry_id": sub.subentry_id},
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_COMMAND: "Volume Up", CONF_TIMEOUT: 15}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "learn_success"
    runtime = hass.data[DOMAIN][entry.entry_id]
    assert runtime.store.get("tv", "volume_up") == "AAECAwQFBgcICQoLDA0ODw=="
    # The remote's own entity lists only its own buttons.
    assert hass.states.get("remote.tv").attributes["commands"] == ["volume_up"]


async def test_learn_timeout_surfaces_as_an_error(hass: HomeAssistant, patched_hub) -> None:
    entry = await _loaded_entry(hass)
    await _add_subentry(hass, entry, SUBENTRY_REMOTE, {CONF_NAME: "TV"})
    (sub,) = _subentries(entry, SUBENTRY_REMOTE)

    patched_hub.learn.return_value = None
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_REMOTE),
        context={"source": "reconfigure", "subentry_id": sub.subentry_id},
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_COMMAND: "power", CONF_TIMEOUT: 5}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "learn_timeout"}


async def test_deleting_a_remote_device_drops_its_codes(hass: HomeAssistant, patched_hub) -> None:
    """Otherwise the store grows forever and a same-named remote resurrects them."""
    from homeassistant.helpers import device_registry as dr

    from custom_components.tuya_ir import async_remove_config_entry_device

    entry = await _loaded_entry(hass)
    await _add_subentry(hass, entry, SUBENTRY_REMOTE, {CONF_NAME: "TV"})
    (sub,) = _subentries(entry, SUBENTRY_REMOTE)
    runtime = hass.data[DOMAIN][entry.entry_id]
    await runtime.store.async_set("tv", "power", "AAEC")

    device = dr.async_get(hass).async_get_device(
        identifiers={(DOMAIN, f"{entry.entry_id}_remote_tv")}
    )
    assert device is not None
    assert await async_remove_config_entry_device(hass, entry, device)
    await hass.async_block_till_done()

    assert "tv" not in runtime.store.devices
    assert not _subentries(entry, SUBENTRY_REMOTE)


async def test_the_hub_device_cannot_be_deleted(hass: HomeAssistant, patched_hub) -> None:
    """Deleting it from the device page would strand every appliance behind it."""
    from homeassistant.helpers import device_registry as dr

    from custom_components.tuya_ir import async_remove_config_entry_device

    entry = await _loaded_entry(hass)
    hub_device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, entry.entry_id)})
    assert hub_device is not None
    assert not await async_remove_config_entry_device(hass, entry, hub_device)


async def test_child_devices_hang_off_the_hub(hass: HomeAssistant, patched_hub) -> None:
    """Appliances and remotes must be parented, or they clutter the device list."""
    from homeassistant.helpers import device_registry as dr

    entry = await _loaded_entry(hass)
    await _add_subentry(
        hass, entry, SUBENTRY_APPLIANCE, {CONF_NAME: "Bedroom AC", CONF_CODEC: "godrej_ac"}
    )
    reg = dr.async_get(hass)
    hub = reg.async_get_device(identifiers={(DOMAIN, entry.entry_id)})
    ac = reg.async_get_device(identifiers={(DOMAIN, f"{entry.entry_id}_bedroom_ac")})
    assert ac.via_device_id == hub.id
