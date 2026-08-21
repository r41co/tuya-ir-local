"""Persistent storage for learned IR codes."""
from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store

from .const import STORAGE_KEY, STORAGE_VERSION


class CodeStore:
    """Learned codes, namespaced by device.

    Shape: {"devices": {"tv": {"power": "<base64>", ...}, ...}}

    The device namespace mirrors Home Assistant's own `remote` convention
    (`device` + `command`), so a code learned here is addressable the same way
    as any other remote platform.
    """

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._hass = hass
        self._entry_id = entry_id
        self._store: Store = Store(hass, STORAGE_VERSION, f"{STORAGE_KEY}_{entry_id}")
        self._data: dict[str, dict[str, str]] = {}

    async def async_load(self) -> None:
        raw = await self._store.async_load() or {}
        self._data = raw.get("devices", {})

    async def _async_save(self) -> None:
        await self._store.async_save({"devices": self._data})
        # Tell entities the code library changed; without this the remote's
        # exposed command list goes stale after a learn or delete.
        from . import signal_codes_updated  # local import avoids a cycle

        async_dispatcher_send(self._hass, signal_codes_updated(self._entry_id))

    @property
    def devices(self) -> dict[str, dict[str, str]]:
        return self._data

    def get(self, device: str, command: str) -> str | None:
        return self._data.get(device, {}).get(command)

    def commands(self, device: str) -> list[str]:
        return sorted(self._data.get(device, {}))

    async def async_set(self, device: str, command: str, code: str) -> None:
        self._data.setdefault(device, {})[command] = code
        await self._async_save()

    async def async_remove_device(self, device: str) -> None:
        """Drop a whole namespace, e.g. when its remote device is deleted."""
        if self._data.pop(device, None) is not None:
            await self._async_save()

    async def async_rename_device(self, old: str, new: str) -> None:
        """Move a namespace, keeping its codes, e.g. when a remote is renamed."""
        if old == new or old not in self._data:
            return
        self._data[new] = {**self._data.pop(old), **self._data.get(new, {})}
        await self._async_save()

    async def async_delete(self, device: str, commands: list[str]) -> None:
        bucket = self._data.get(device)
        if not bucket:
            return
        for command in commands:
            bucket.pop(command, None)
        if not bucket:
            self._data.pop(device, None)
        await self._async_save()
