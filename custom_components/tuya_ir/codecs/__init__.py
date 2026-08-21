"""Appliance codec registry.

A codec turns a desired appliance state into the base64 pulse blob the IR hub
transmits. Adding support for a new appliance means dropping one module in this
package -- it is discovered and registered automatically at import, shows up in
the config flow's dropdown, and needs no changes anywhere else.

Codecs deliberately do NOT import Home Assistant. Capabilities are declared as
plain strings (matching Home Assistant's `HVACMode` values where they overlap)
so a codec can be exercised from a script or a test without a running HA.

To add one:

    from . import ClimateCodec, register

    @register
    class MyAC(ClimateCodec):
        slug = "my_ac"
        name = "My Brand AC"
        hvac_modes = ["off", "cool", "heat"]
        fan_modes = ["auto", "low", "high"]

        def encode(self, *, power, hvac_mode, temp, fan, swing, preset):
            return "<base64 pulses>"
"""
from __future__ import annotations

import importlib
import logging
import pkgutil

_LOGGER = logging.getLogger(__name__)

_REGISTRY: dict[str, type["ClimateCodec"]] = {}


class ClimateCodec:
    """Base class for a climate-style appliance protocol."""

    slug: str = ""
    name: str = ""

    min_temp: float = 16.0
    max_temp: float = 30.0
    temp_step: float = 1.0

    # Strings matching homeassistant.components.climate.HVACMode values.
    hvac_modes: list[str] = ["off", "cool"]
    fan_modes: list[str] = []
    swing_modes: list[str] = []
    preset_modes: list[str] = []

    def encode(
        self,
        *,
        power: bool,
        hvac_mode: str,
        temp: float,
        fan: str | None,
        swing: str | None,
        preset: str | None,
    ) -> str:
        """Return the base64 IR code for this appliance state.

        `power` is False when the unit should be off; `hvac_mode` then carries
        the mode it would return to, because most protocols transmit power and
        mode as separate fields in the same frame.
        """
        raise NotImplementedError


def register(cls: type[ClimateCodec]) -> type[ClimateCodec]:
    """Class decorator that adds a codec to the registry."""
    if not cls.slug:
        raise ValueError(f"{cls.__name__} must define a slug")
    _REGISTRY[cls.slug] = cls
    return cls


def _discover() -> None:
    """Import every sibling module so its @register decorators run."""
    for mod in pkgutil.iter_modules(__path__):
        if mod.name.startswith("_"):
            continue
        try:
            importlib.import_module(f"{__name__}.{mod.name}")
        except Exception:  # noqa: BLE001 - a broken codec must not kill the rest
            _LOGGER.exception("Failed to load codec module %s", mod.name)


def available() -> dict[str, str]:
    """Map of slug -> human name, for the config flow selector."""
    return {slug: cls.name or slug for slug, cls in sorted(_REGISTRY.items())}


def get(slug: str) -> ClimateCodec:
    """Instantiate a codec by slug."""
    if slug not in _REGISTRY:
        raise KeyError(f"Unknown codec {slug!r}; known: {sorted(_REGISTRY)}")
    return _REGISTRY[slug]()


_discover()
