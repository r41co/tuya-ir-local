"""Shared base for Tuya IR entities."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from . import TuyaIRRuntime, signal_availability
from .const import DOMAIN


class TuyaIREntity(Entity):
    """Base entity: device grouping plus push-based availability.

    Availability is driven by the hub's worker thread rather than polled --
    the hub reports nothing on its own, so the connection state is the only
    signal there is.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry, runtime: TuyaIRRuntime) -> None:
        self._entry = entry
        self._runtime = runtime
        self._hub = runtime.hub
        # The hub's own device. Child devices (appliances, learned remotes)
        # point at it with `via_device_id`; it is registered during setup so
        # that id always exists by the time an entity is added.
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Tuya",
            model="Smart IR Hub",
            configuration_url=f"http://{entry.data.get('host', '')}",
        )

    @property
    def available(self) -> bool:
        return self._hub.available

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_availability(self._entry.entry_id),
                self._handle_availability,
            )
        )

    @callback
    def _handle_availability(self, _available: bool) -> None:
        self.async_write_ha_state()
