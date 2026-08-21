"""Climate entities driven by appliance codecs.

One entity per appliance subentry under a hub. The codec supplies the
capability ranges and turns a desired state into an IR frame, so supporting a
new appliance is purely a matter of adding a codec module -- nothing here
changes. In particular this module declares no modes, fan speeds or features of
its own: every one of them is read off the codec, so a codec with no swing does
not advertise a swing control.

Because IR is one-way and the hub reports nothing, these entities are
optimistic: Home Assistant holds the state, and every change transmits the
FULL state (an AC remote sends power+mode+temp+fan in a single burst, so there
is no such thing as an incremental command).
"""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.climate import (
    ATTR_TEMPERATURE,
    ClimateEntity,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import CONF_NAME, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import slugify

from . import TuyaIRRuntime, codecs
from .const import CONF_CODEC, DOMAIN, SUBENTRY_APPLIANCE
from .entity import TuyaIREntity
from .hub import TuyaIRError

_LOGGER = logging.getLogger(__name__)

DEFAULT_TEMPERATURE = 24.0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    runtime: TuyaIRRuntime = hass.data[DOMAIN][entry.entry_id]
    hub_device_id = dr.async_get(hass).async_get_device(
        identifiers={(DOMAIN, entry.entry_id)}
    ).id

    for subentry_id, subentry in entry.subentries.items():
        if subentry.subentry_type != SUBENTRY_APPLIANCE:
            continue
        try:
            codec = codecs.get(subentry.data[CONF_CODEC])
        except KeyError:
            _LOGGER.error(
                "Appliance %s references unknown codec %s -- skipping",
                subentry.title,
                subentry.data.get(CONF_CODEC),
            )
            continue
        # Entities must be added against their subentry, otherwise the device
        # they create is parented to the hub entry and the subentry's own
        # remove button leaves it orphaned.
        async_add_entities(
            [TuyaIRClimate(entry, runtime, subentry, codec, hub_device_id)],
            config_subentry_id=subentry_id,
        )


class TuyaIRClimate(TuyaIREntity, ClimateEntity, RestoreEntity):
    """An IR-controlled appliance."""

    _attr_assumed_state = True  # IR is one-way; HA holds the state
    _attr_temperature_unit = UnitOfTemperature.CELSIUS

    def __init__(
        self,
        entry: ConfigEntry,
        runtime: TuyaIRRuntime,
        subentry: ConfigSubentry,
        codec: codecs.ClimateCodec,
        hub_device_id: str,
    ) -> None:
        super().__init__(entry, runtime)
        name = subentry.data[CONF_NAME]
        self._codec = codec
        self._attr_name = None  # primary entity of its own device
        self._attr_unique_id = f"{entry.entry_id}_{slugify(name)}"

        self._attr_min_temp = codec.min_temp
        self._attr_max_temp = codec.max_temp
        self._attr_target_temperature_step = codec.temp_step
        self._attr_hvac_modes = [HVACMode(mode) for mode in codec.hvac_modes]
        self._attr_fan_modes = list(codec.fan_modes)
        self._attr_swing_modes = list(codec.swing_modes)
        self._attr_preset_modes = list(codec.preset_modes)

        # Advertise only what the codec can actually do. Claiming SWING_MODE
        # with an empty swing list puts a dead control on the thermostat card.
        features = ClimateEntityFeature.TURN_ON | ClimateEntityFeature.TURN_OFF
        if codec.max_temp > codec.min_temp:
            features |= ClimateEntityFeature.TARGET_TEMPERATURE
        if codec.fan_modes:
            features |= ClimateEntityFeature.FAN_MODE
        if codec.swing_modes:
            features |= ClimateEntityFeature.SWING_MODE
        if codec.preset_modes:
            features |= ClimateEntityFeature.PRESET_MODE
        self._attr_supported_features = features

        self._attr_hvac_mode = HVACMode.OFF
        self._attr_target_temperature = DEFAULT_TEMPERATURE
        self._attr_fan_mode = codec.fan_modes[0] if codec.fan_modes else None
        self._attr_swing_mode = codec.swing_modes[0] if codec.swing_modes else None
        self._attr_preset_mode = codec.preset_modes[0] if codec.preset_modes else None

        # The mode to return to when switched on, and the mode sent alongside a
        # power-off frame: an AC frame always carries one.
        self._last_active_mode = self._first_active_mode()

        # Each appliance is its own device, hanging off the hub.
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry.entry_id}_{slugify(name)}")},
            name=name,
            manufacturer=codec.name,
            model=codec.name,
            via_device_id=hub_device_id,
        )

    def _first_active_mode(self) -> HVACMode:
        """The codec's first non-off mode, or COOL if it only declares OFF."""
        return next(
            (m for m in self._attr_hvac_modes if m != HVACMode.OFF), HVACMode.COOL
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is None:
            return
        if last.state in self._attr_hvac_modes:
            self._attr_hvac_mode = HVACMode(last.state)
            if self._attr_hvac_mode != HVACMode.OFF:
                self._last_active_mode = self._attr_hvac_mode
        if (temp := last.attributes.get(ATTR_TEMPERATURE)) is not None:
            self._attr_target_temperature = float(temp)
        if (fan := last.attributes.get("fan_mode")) in (self._attr_fan_modes or []):
            self._attr_fan_mode = fan
        if (swing := last.attributes.get("swing_mode")) in (self._attr_swing_modes or []):
            self._attr_swing_mode = swing
        if (preset := last.attributes.get("preset_mode")) in (self._attr_preset_modes or []):
            self._attr_preset_mode = preset

    async def _async_transmit(self) -> None:
        """Encode the current state and send it."""
        powered = self._attr_hvac_mode != HVACMode.OFF
        code = self._codec.encode(
            power=powered,
            hvac_mode=self._attr_hvac_mode if powered else self._last_active_mode,
            temp=self._attr_target_temperature,
            fan=self._attr_fan_mode,
            swing=self._attr_swing_mode,
            preset=self._attr_preset_mode,
        )
        try:
            await self.hass.async_add_executor_job(self._hub.send, code)
        except TuyaIRError as err:
            raise HomeAssistantError(f"Failed to send IR command: {err}") from err
        self.async_write_ha_state()

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        self._attr_hvac_mode = hvac_mode
        if hvac_mode != HVACMode.OFF:
            self._last_active_mode = hvac_mode
        await self._async_transmit()

    async def async_set_temperature(self, **kwargs: Any) -> None:
        if (temp := kwargs.get(ATTR_TEMPERATURE)) is None:
            return
        self._attr_target_temperature = float(temp)
        # Setting a temperature on an off unit implies turning it on.
        if self._attr_hvac_mode == HVACMode.OFF:
            self._attr_hvac_mode = self._last_active_mode
        await self._async_transmit()

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        self._attr_fan_mode = fan_mode
        await self._async_transmit()

    async def async_set_swing_mode(self, swing_mode: str) -> None:
        self._attr_swing_mode = swing_mode
        await self._async_transmit()

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        self._attr_preset_mode = preset_mode
        await self._async_transmit()

    async def async_turn_on(self) -> None:
        await self.async_set_hvac_mode(self._last_active_mode)

    async def async_turn_off(self) -> None:
        await self.async_set_hvac_mode(HVACMode.OFF)
