"""Local control of a Tuya IR hub.

The hub is a one-way IR blaster: it accepts commands but reports no state, and
never answers status queries. Home Assistant is therefore the source of truth
for appliance state -- if someone uses the physical remote, HA will not know.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_send

from .const import (
    CONF_APPLIANCES,
    CONF_DEVICE_ID,
    CONF_LOCAL_KEY,
    CONF_PROTOCOL,
    DEFAULT_PROTOCOL,
    DOMAIN,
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
        on_availability=_on_availability,
        on_repeat=_on_repeat,
    )
    await hass.async_add_executor_job(hub.start)

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = TuyaIRRuntime(hub=hub, store=store)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))
    return True


async def _async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Appliances were added or removed -- rebuild the entities."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Tear down a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        runtime: TuyaIRRuntime = hass.data[DOMAIN].pop(entry.entry_id)
        await hass.async_add_executor_job(runtime.hub.stop)
        if not hass.data[DOMAIN]:
            hass.data.pop(DOMAIN)
    return unloaded
