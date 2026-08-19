"""IR repeater switch."""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import TuyaIRRuntime
from .const import DOMAIN
from .entity import TuyaIREntity


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    runtime: TuyaIRRuntime = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([TuyaIRRepeaterSwitch(entry, runtime)])


class TuyaIRRepeaterSwitch(TuyaIREntity, SwitchEntity, RestoreEntity):
    """Hold the hub in learning mode and re-transmit whatever it hears.

    Caveats worth knowing, all inherent to the hardware:

      * It is store-and-forward, not a live pass-through. The hub captures a
        whole frame, reports it, and only then can we send it back out, so
        expect a few hundred milliseconds of delay.
      * The hub cannot listen and transmit at once, so bursts of rapid presses
        may lose frames.
      * While enabled, the hub is parked in study mode. Sending a command
        briefly interrupts listening.
    """

    _attr_translation_key = "ir_repeater"
    _attr_icon = "mdi:remote"

    def __init__(self, entry: ConfigEntry, runtime: TuyaIRRuntime) -> None:
        super().__init__(entry, runtime)
        self._attr_unique_id = f"{entry.entry_id}_repeater"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        # Restore across restarts so the toggle survives a reboot.
        if (last := await self.async_get_last_state()) is not None and last.state == "on":
            self._hub.set_repeater(True)

    @property
    def is_on(self) -> bool:
        return self._hub.repeater_enabled

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._hub.set_repeater(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._hub.set_repeater(False)
        self.async_write_ha_state()
