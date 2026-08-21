"""Remote entity: send, learn and delete IR codes."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.components.remote import (
    ATTR_COMMAND,
    ATTR_DELAY_SECS,
    ATTR_DEVICE,
    ATTR_NUM_REPEATS,
    DEFAULT_DELAY_SECS,
    RemoteEntity,
    RemoteEntityFeature,
)
from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import CONF_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import slugify

from homeassistant.helpers.dispatcher import async_dispatcher_connect

from . import TuyaIRRuntime, signal_codes_updated
from .const import CONF_NAMESPACE, DEFAULT_LEARN_TIMEOUT, DOMAIN, SUBENTRY_REMOTE
from .entity import TuyaIREntity
from .hub import TuyaIRError

_LOGGER = logging.getLogger(__name__)

# A command may name a stored code, or carry a raw payload inline.
RAW_PREFIX = "b64:"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    runtime: TuyaIRRuntime = hass.data[DOMAIN][entry.entry_id]

    # The hub's own remote: raw sends, and the `device:` convention for stored
    # codes. Kept exactly as it was so existing automations do not break.
    async_add_entities([TuyaIRRemote(entry, runtime)])

    hub_device_id = dr.async_get(hass).async_get_device(
        identifiers={(DOMAIN, entry.entry_id)}
    ).id
    for subentry_id, subentry in entry.subentries.items():
        if subentry.subentry_type != SUBENTRY_REMOTE:
            continue
        async_add_entities(
            [TuyaIRLearnedRemote(entry, runtime, subentry, hub_device_id)],
            config_subentry_id=subentry_id,
        )


class TuyaIRRemote(TuyaIREntity, RemoteEntity, RestoreEntity):
    """The hub itself, as a learning remote."""

    _attr_name = None  # primary entity -> takes the device name
    _attr_assumed_state = True  # the hub reports no state of its own
    _attr_supported_features = (
        RemoteEntityFeature.LEARN_COMMAND | RemoteEntityFeature.DELETE_COMMAND
    )

    def __init__(self, entry: ConfigEntry, runtime: TuyaIRRuntime) -> None:
        super().__init__(entry, runtime)
        self._attr_unique_id = f"{entry.entry_id}_remote"
        self._attr_is_on = True

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) is not None:
            self._attr_is_on = last.state != "off"
        # Refresh whenever the code library changes, whoever changed it.
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_codes_updated(self._entry.entry_id),
                self._handle_codes_updated,
            )
        )

    @callback
    def _handle_codes_updated(self) -> None:
        self.async_write_ha_state()

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable sending. The hub has no power state; this is a local guard."""
        self._attr_is_on = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Ignore send requests until turned back on."""
        self._attr_is_on = False
        self.async_write_ha_state()

    def _resolve(self, command: str, device: str | None) -> str:
        """Turn a command into a base64 payload."""
        if command.startswith(RAW_PREFIX):
            return command[len(RAW_PREFIX) :]
        if not device:
            raise ServiceValidationError(
                f"Command {command!r} is a stored name, so 'device' is required "
                f"(or pass a raw code as '{RAW_PREFIX}<code>')"
            )
        code = self._runtime.store.get(device, command)
        if code is None:
            known = self._runtime.store.commands(device)
            raise ServiceValidationError(
                f"No command {command!r} stored for device {device!r}. "
                f"Known: {known or 'none'}"
            )
        return code

    async def async_send_command(self, command: Iterable[str], **kwargs: Any) -> None:
        if not self._attr_is_on:
            raise HomeAssistantError(f"{self.entity_id} is turned off")

        device: str | None = kwargs.get(ATTR_DEVICE)
        repeats: int = kwargs.get(ATTR_NUM_REPEATS) or 1
        delay: float = kwargs.get(ATTR_DELAY_SECS)
        if delay is None:
            delay = DEFAULT_DELAY_SECS

        codes = [self._resolve(c, device) for c in command]
        for index, code in enumerate(codes):
            try:
                await self.hass.async_add_executor_job(
                    self._hub.send, code, repeats, delay
                )
            except TuyaIRError as err:
                raise HomeAssistantError(f"Failed to send IR command: {err}") from err
            if index + 1 < len(codes):
                await asyncio.sleep(delay)

    async def async_learn_command(self, **kwargs: Any) -> None:
        device: str | None = kwargs.get(ATTR_DEVICE)
        commands: list[str] | None = kwargs.get(ATTR_COMMAND)
        timeout: int = kwargs.get("timeout") or DEFAULT_LEARN_TIMEOUT

        if not device or not commands:
            raise ServiceValidationError(
                "learn_command needs both 'device' and 'command'"
            )

        for name in commands:
            _LOGGER.info("Learning %s/%s -- press the button on the remote", device, name)
            persistent_notification.async_create(
                self.hass,
                f"Point the remote at the IR hub and press the button for "
                f"**{device} / {name}** within {timeout}s.",
                title="Tuya IR: learning",
                notification_id=f"{DOMAIN}_learn",
            )
            try:
                code = await self.hass.async_add_executor_job(self._hub.learn, timeout)
            except TuyaIRError as err:
                raise HomeAssistantError(f"Learning failed: {err}") from err
            finally:
                persistent_notification.async_dismiss(self.hass, f"{DOMAIN}_learn")

            if not code:
                raise HomeAssistantError(
                    f"No IR code received for {device}/{name} within {timeout}s"
                )
            await self._runtime.store.async_set(device, name, code)
            _LOGGER.info("Learned %s/%s (%d chars)", device, name, len(code))

        # Refresh the exposed code library; without this the 'devices'
        # attribute keeps reporting the pre-learn contents.
        self.async_write_ha_state()

    async def async_delete_command(self, **kwargs: Any) -> None:
        device: str | None = kwargs.get(ATTR_DEVICE)
        commands: list[str] | None = kwargs.get(ATTR_COMMAND)
        if not device or not commands:
            raise ServiceValidationError(
                "delete_command needs both 'device' and 'command'"
            )
        await self._runtime.store.async_delete(device, commands)
        self.async_write_ha_state()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose the code library so it is discoverable from the UI."""
        return {
            "devices": {
                name: sorted(codes) for name, codes in self._runtime.store.devices.items()
            }
        }


class TuyaIRLearnedRemote(TuyaIRRemote):
    """One learned remote, as its own device.

    Identical to the hub remote except that `device:` defaults to this
    remote's own namespace, so `remote.send_command` on `remote.tv` just needs
    `command: power`.
    """

    def __init__(
        self,
        entry: ConfigEntry,
        runtime: TuyaIRRuntime,
        subentry: ConfigSubentry,
        hub_device_id: str,
    ) -> None:
        super().__init__(entry, runtime)
        name = subentry.data[CONF_NAME]
        self._namespace = subentry.data[CONF_NAMESPACE]
        self._attr_unique_id = f"{entry.entry_id}_remote_{slugify(self._namespace)}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._attr_unique_id)},
            name=name,
            manufacturer="IR remote",
            model="Learned codes",
            via_device_id=hub_device_id,
        )

    def _resolve(self, command: str, device: str | None) -> str:
        return super()._resolve(command, device or self._namespace)

    async def async_learn_command(self, **kwargs: Any) -> None:
        kwargs.setdefault(ATTR_DEVICE, self._namespace)
        await super().async_learn_command(**kwargs)

    async def async_delete_command(self, **kwargs: Any) -> None:
        kwargs.setdefault(ATTR_DEVICE, self._namespace)
        await super().async_delete_command(**kwargs)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Only this remote's own commands, not the whole hub's library."""
        return {"commands": self._runtime.store.commands(self._namespace)}
