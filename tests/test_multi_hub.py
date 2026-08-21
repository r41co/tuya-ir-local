"""Two hubs side by side, and the v1 -> v2 migration that gets you there.

These are the claims most likely to break silently: a migration that quietly
drops an appliance, or a second hub that shares the first one's learned codes.
Both would look fine until someone actually had two hubs.
"""
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState, ConfigSubentry
from homeassistant.const import CONF_HOST, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tuya_ir.const import (
    CONF_APPLIANCES,
    CONF_CODEC,
    CONF_DEVICE_ID,
    CONF_LOCAL_KEY,
    CONF_NAMESPACE,
    CONF_PROTOCOL,
    DOMAIN,
    STORAGE_KEY,
    STORAGE_VERSION,
    SUBENTRY_APPLIANCE,
    SUBENTRY_REMOTE,
)

HUB_A = {
    CONF_HOST: "192.168.1.65",
    CONF_DEVICE_ID: "bfaaaaaaaaaaaaaaaaaaaa",
    CONF_LOCAL_KEY: "0123456789abcdef",
    CONF_PROTOCOL: 3.5,
}
HUB_B = {
    CONF_HOST: "192.168.1.66",
    CONF_DEVICE_ID: "bfbbbbbbbbbbbbbbbbbbbb",
    CONF_LOCAL_KEY: "fedcba9876543210",
    CONF_PROTOCOL: 3.5,
}


@pytest.fixture
def hubs():
    """One transport mock per hub, so their calls can be told apart."""
    made = []

    def _factory(**kwargs):
        instance = MagicMock()
        instance.available = True
        instance.repeater_enabled = False
        instance.host = kwargs.get("host")
        made.append(instance)
        return instance

    with patch("custom_components.tuya_ir.TuyaIRHub", side_effect=_factory):
        yield made


async def _add(hass, data, title, **kwargs) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, data=data, unique_id=data[CONF_DEVICE_ID], title=title, **kwargs
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _subs(entry, kind):
    return [s for s in entry.subentries.values() if s.subentry_type == kind]


# --------------------------------------------------------------- migration


async def test_migration_moves_appliances_and_remotes_to_subentries(
    hass: HomeAssistant, hubs, hass_storage
) -> None:
    """A v1 entry's appliances and learned code namespaces become devices."""
    entry_id = "0123456789abcdef0123456789abcdef"
    hass_storage[f"{STORAGE_KEY}_{entry_id}"] = {
        "version": STORAGE_VERSION,
        "data": {"devices": {"tv": {"power": "AAEC"}, "fan": {"speed": "AwQF"}}},
    }
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id=entry_id,
        data=HUB_A,
        options={CONF_APPLIANCES: [{CONF_NAME: "Bedroom AC", CONF_CODEC: "godrej_ac"}]},
        unique_id=HUB_A[CONF_DEVICE_ID],
        title="IR Hub",
        version=1,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.version == 2
    assert CONF_APPLIANCES not in entry.options, "the legacy key must be cleared"

    (appliance,) = _subs(entry, SUBENTRY_APPLIANCE)
    assert appliance.title == "Bedroom AC"
    assert appliance.data[CONF_CODEC] == "godrej_ac"

    remotes = {s.data[CONF_NAMESPACE] for s in _subs(entry, SUBENTRY_REMOTE)}
    assert remotes == {"tv", "fan"}

    # The codes themselves must survive untouched.
    store = hass.data[DOMAIN][entry.entry_id].store
    assert store.get("tv", "power") == "AAEC"


async def test_migration_preserves_entity_identity(
    hass: HomeAssistant, hubs, hass_storage
) -> None:
    """Entity ids and unique ids must survive, or history and automations break."""
    entry_id = "fedcba9876543210fedcba9876543210"
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "climate", DOMAIN, f"{entry_id}_bedroom_ac", suggested_object_id="bedroom_ac"
    )

    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id=entry_id,
        data=HUB_A,
        options={CONF_APPLIANCES: [{CONF_NAME: "Bedroom AC", CONF_CODEC: "godrej_ac"}]},
        unique_id=HUB_A[CONF_DEVICE_ID],
        title="IR Hub",
        version=1,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get("climate.bedroom_ac") is not None
    assert (
        registry.async_get_entity_id("climate", DOMAIN, f"{entry_id}_bedroom_ac")
        == "climate.bedroom_ac"
    )


async def test_migration_is_idempotent(hass: HomeAssistant, hubs) -> None:
    """Reloading a v2 entry must not duplicate its subentries."""
    entry = await _add(hass, HUB_A, "IR Hub", version=2)
    hass.config_entries.async_add_subentry(
        entry,
        ConfigSubentry(
            data={CONF_NAME: "AC", CONF_CODEC: "godrej_ac"},
            subentry_type=SUBENTRY_APPLIANCE,
            title="AC",
            unique_id="ac",
        ),
    )
    await hass.async_block_till_done()
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert len(_subs(entry, SUBENTRY_APPLIANCE)) == 1


# --------------------------------------------------------------- multi-hub


async def test_two_hubs_coexist(hass: HomeAssistant, hubs) -> None:
    """Each hub gets its own device, entities and transport."""
    a = await _add(hass, HUB_A, "Living room hub", version=2)
    b = await _add(hass, HUB_B, "Bedroom hub", version=2)

    assert a.state is ConfigEntryState.LOADED
    assert b.state is ConfigEntryState.LOADED
    assert len(hubs) == 2, "each entry must own a separate connection"

    registry = dr.async_get(hass)
    assert registry.async_get_device(identifiers={(DOMAIN, a.entry_id)}) is not None
    assert registry.async_get_device(identifiers={(DOMAIN, b.entry_id)}) is not None

    assert hass.states.get("remote.living_room_hub") is not None
    assert hass.states.get("remote.bedroom_hub") is not None


async def test_hubs_do_not_share_learned_codes(hass: HomeAssistant, hubs) -> None:
    """A code learned on one hub must not appear on the other."""
    a = await _add(hass, HUB_A, "Living room hub", version=2)
    b = await _add(hass, HUB_B, "Bedroom hub", version=2)

    store_a = hass.data[DOMAIN][a.entry_id].store
    store_b = hass.data[DOMAIN][b.entry_id].store
    await store_a.async_set("tv", "power", "AAEC")

    assert store_a.get("tv", "power") == "AAEC"
    assert store_b.get("tv", "power") is None


async def test_unloading_one_hub_leaves_the_other(hass: HomeAssistant, hubs) -> None:
    a = await _add(hass, HUB_A, "Living room hub", version=2)
    b = await _add(hass, HUB_B, "Bedroom hub", version=2)

    assert await hass.config_entries.async_unload(a.entry_id)
    await hass.async_block_till_done()

    assert a.state is ConfigEntryState.NOT_LOADED
    assert b.state is ConfigEntryState.LOADED
    assert b.entry_id in hass.data[DOMAIN]
    assert hass.states.get("remote.bedroom_hub") is not None
