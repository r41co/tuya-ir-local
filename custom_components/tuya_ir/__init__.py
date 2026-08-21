"""Local control of a Tuya IR hub.

The hub is a one-way IR blaster: it accepts commands but reports no state, and
never answers status queries. Home Assistant is therefore the source of truth
for appliance state -- if someone uses the physical remote, HA will not know.

One config entry per hub; the appliances and learned remotes behind it are
config subentries, so each is a device you can name, reconfigure and remove on
its own.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import CONF_HOST, CONF_NAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util import slugify

from .const import (
    CONF_APPLIANCES,
    CONF_CODEC,
    CONF_CONTROL_TYPE,
    CONF_DEVICE_ID,
    CONF_LOCAL_KEY,
    CONF_NAMESPACE,
    CONF_PROTOCOL,
    DEFAULT_CONTROL_TYPE,
    DEFAULT_PROTOCOL,
    DOMAIN,
    SUBENTRY_APPLIANCE,
    SUBENTRY_REMOTE,
)
from .hub import TuyaIRHub
from .store import CodeStore

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.REMOTE, Platform.SWITCH, Platform.CLIMATE]

EVENT_CODE_REPEATED = f"{DOMAIN}_code_repeated"


def signal_availability(entry_id: str) -> str:
    return f"{DOMAIN}_availability_{entry_id}"


def signal_codes_updated(entry_id: str) -> str:
    return f"{DOMAIN}_codes_updated_{entry_id}"


@dataclass
class TuyaIRRuntime:
    """Shared objects for one config entry."""

    hub: TuyaIRHub
    store: CodeStore


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """v1 -> v2: appliances and learned remotes become config subentries.

    Entity unique ids and device identifiers are deliberately left alone, so
    entity ids and recorder history survive the move -- only the ownership
    changes, from a list in `options` to a subentry per device.
    """
    if entry.version > 2:
        return False  # downgrade; let Home Assistant refuse to load it
    if entry.version == 2:
        return True

    _LOGGER.debug("Migrating %s from version %s to 2", entry.title, entry.version)
    subentries: list[ConfigSubentry] = []

    for appliance in entry.options.get(CONF_APPLIANCES, []):
        name = appliance[CONF_NAME]
        subentries.append(
            ConfigSubentry(
                data={CONF_NAME: name, CONF_CODEC: appliance[CONF_CODEC]},
                subentry_type=SUBENTRY_APPLIANCE,
                title=name,
                unique_id=slugify(name),
            )
        )

    # Learned codes were only ever namespaced by a bare string; give each
    # namespace a device so it can be seen and removed like anything else.
    store = CodeStore(hass, entry.entry_id)
    await store.async_load()
    for namespace in sorted(store.devices):
        subentries.append(
            ConfigSubentry(
                data={CONF_NAME: namespace, CONF_NAMESPACE: namespace},
                subentry_type=SUBENTRY_REMOTE,
                title=namespace,
                unique_id=namespace,
            )
        )

    hass.config_entries.async_update_entry(
        entry,
        options={k: v for k, v in entry.options.items() if k != CONF_APPLIANCES},
        version=2,
    )
    for subentry in subentries:
        hass.config_entries.async_add_subentry(entry, subentry)

    _LOGGER.info(
        "Migrated %s to version 2: %d appliance(s), %d learned remote(s)",
        entry.title,
        sum(s.subentry_type == SUBENTRY_APPLIANCE for s in subentries),
        sum(s.subentry_type == SUBENTRY_REMOTE for s in subentries),
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up a hub from a config entry."""
    store = CodeStore(hass, entry.entry_id)
    await store.async_load()

    signal = signal_availability(entry.entry_id)

    def _on_availability(value: bool) -> None:
        # Called from the hub's worker thread -- hop to the event loop.
        hass.loop.call_soon_threadsafe(async_dispatcher_send, hass, signal, value)

    def _on_repeat(code: str) -> None:
        hass.loop.call_soon_threadsafe(
            hass.bus.async_fire, EVENT_CODE_REPEATED, {"entry_id": entry.entry_id, "code": code}
        )

    hub = TuyaIRHub(
        host=entry.data[CONF_HOST],
        device_id=entry.data[CONF_DEVICE_ID],
        local_key=entry.data[CONF_LOCAL_KEY],
        protocol=entry.data.get(CONF_PROTOCOL, DEFAULT_PROTOCOL),
        control_type=entry.data.get(CONF_CONTROL_TYPE, DEFAULT_CONTROL_TYPE),
        on_availability=_on_availability,
        on_repeat=_on_repeat,
    )
    await hass.async_add_executor_job(hub.start)

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = TuyaIRRuntime(hub=hub, store=store)

    # Register the hub itself up front: child devices reference it by id, and
    # `via_device_id` raises if the target is not in the registry yet.
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.title,
        manufacturer="Tuya",
        model="Smart IR Hub",
        configuration_url=f"http://{entry.data[CONF_HOST]}",
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))
    return True


async def _async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """A subentry was added, renamed or removed -- rebuild the entities."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: ConfigEntry, device: dr.DeviceEntry
) -> bool:
    """Allow deleting a child device from the UI, and clean up after it.

    Deleting a learned remote drops its stored codes: without that the store
    grows forever while the device vanishes from the UI, and re-adding a remote
    of the same name silently resurrects codes the user thought were gone.

    The hub's own device is refused -- removing the hub means removing the
    config entry, and letting someone delete it from the device page would strand
    every appliance behind it.
    """
    if (DOMAIN, entry.entry_id) in device.identifiers:
        return False

    subentry_id = device.config_subentry_id
    if subentry_id is None or subentry_id not in entry.subentries:
        return True  # an orphan from an older version; let it go

    subentry = entry.subentries[subentry_id]
    if subentry.subentry_type == SUBENTRY_REMOTE:
        runtime: TuyaIRRuntime | None = hass.data.get(DOMAIN, {}).get(entry.entry_id)
        namespace = subentry.data.get(CONF_NAMESPACE)
        if runtime is not None and namespace:
            await runtime.store.async_remove_device(namespace)

    hass.config_entries.async_remove_subentry(entry, subentry_id)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Tear down a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        runtime: TuyaIRRuntime = hass.data[DOMAIN].pop(entry.entry_id)
        await hass.async_add_executor_job(runtime.hub.stop)
        if not hass.data[DOMAIN]:
            hass.data.pop(DOMAIN)
    return unloaded
