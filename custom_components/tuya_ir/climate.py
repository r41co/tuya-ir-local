"""Climate entities driven by appliance codecs.

One entity per appliance configured in the options flow. The codec supplies the
capability ranges and turns a desired state into an IR frame, so supporting a
new appliance is purely a matter of adding a codec module -- nothing here
changes.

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
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_NAME, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import slugify

from . import TuyaIRRuntime, codecs
from .const import CONF_APPLIANCES, CONF_CODEC, DOMAIN
from .entity import TuyaIREntity
from .hub import TuyaIRError

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    runtime: TuyaIRRuntime = hass.data[DOMAIN][entry.entry_id]

    entities = []
    for appliance in entry.options.get(CONF_APPLIANCES, []):
        try:
            codec = codecs.get(appliance[CONF_CODEC])
        except KeyError:
            _LOGGER.error(
                "Appliance %s references unknown codec %s -- skipping",
                appliance.get(CONF_NAME),
                appliance.get(CONF_CODEC),
            )
            continue
        entities.append(TuyaIRClimate(entry, runtime, appliance[CONF_NAME], codec))

    async_add_entities(entities)


class TuyaIRClimate(TuyaIREntity, ClimateEntity, RestoreEntity):
    """An IR-controlled appliance."""

    _attr_assumed_state = True  # IR is one-way; HA holds the state
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.COOL]
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.FAN_MODE
        | ClimateEntityFeature.SWING_MODE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )

    def __init__(
        self,
        entry: ConfigEntry,
        runtime: TuyaIRRuntime,
        name: str,
        codec: codecs.ClimateCodec,
    ) -> None:
        super().__init__(entry, runtime)
        self._codec = codec
        self._attr_name = None  # primary entity of its own device
        self._attr_unique_id = f"{entry.entry_id}_{slugify(name)}"

        self._attr_min_temp = codec.min_temp
        self._attr_max_temp = codec.max_temp
        self._attr_target_temperature_step = codec.temp_step
        self._attr_fan_modes = list(codec.fan_modes)
        self._attr_swing_modes = list(codec.swing_modes)

        self._attr_hvac_mode = HVACMode.OFF
        self._attr_target_temperature = 24.0
        self._attr_fan_mode = codec.fan_modes[0] if codec.fan_modes else None
        self._attr_swing_mode = codec.swing_modes[0] if codec.swing_modes else None

        # Each appliance is its own device, hanging off the hub.
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry.entry_id}_{slugify(name)}")},
            name=name,
            manufacturer=codec.name,
            model=codec.name,
            via_device=(DOMAIN, entry.entry_id),
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is None:
            return
        if last.state in (HVACMode.OFF, HVACMode.COOL):
            self._attr_hvac_mode = HVACMode(last.state)
        if (temp := last.attributes.get(ATTR_TEMPERATURE)) is not None:
            self._attr_target_temperature = float(temp)
        if (fan := last.attributes.get("fan_mode")) in (self._attr_fan_modes or []):
            self._attr_fan_mode = fan
        if (swing := last.attributes.get("swing_mode")) in (self._attr_swing_modes or []):
            self._attr_swing_mode = swing

    async def _async_transmit(self) -> None:
        """Encode the current state and send it."""
        code = self._codec.encode(
            power=self._attr_hvac_mode != HVACMode.OFF,
            temp=self._attr_target_temperature,
            fan=self._attr_fan_mode,
            swing=self._attr_swing_mode,
        )
        try:
            await self.hass.async_add_executor_job(self._hub.send, code)
        except TuyaIRError as err:
            raise HomeAssistantError(f"Failed to send IR command: {err}") from err
        self.async_write_ha_state()

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        self._attr_hvac_mode = hvac_mode
        await self._async_transmit()

    async def async_set_temperature(self, **kwargs: Any) -> None:
        if (temp := kwargs.get(ATTR_TEMPERATURE)) is None:
            return
        self._attr_target_temperature = float(temp)
        # Setting a temperature on an off unit implies turning it on.
        if self._attr_hvac_mode == HVACMode.OFF:
            self._attr_hvac_mode = HVACMode.COOL
        await self._async_transmit()

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        self._attr_fan_mode = fan_mode
        await self._async_transmit()

    async def async_set_swing_mode(self, swing_mode: str) -> None:
        self._attr_swing_mode = swing_mode
        await self._async_transmit()

    async def async_turn_on(self) -> None:
        await self.async_set_hvac_mode(HVACMode.COOL)

    async def async_turn_off(self) -> None:
        await self.async_set_hvac_mode(HVACMode.OFF)
