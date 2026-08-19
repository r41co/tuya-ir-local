"""Appliance codec registry.

A codec turns a desired appliance state into the base64 pulse blob the IR hub
transmits. Adding support for a new appliance means dropping one module in this
package -- it is discovered and registered automatically at import, shows up in
the config flow's dropdown, and needs no changes anywhere else.

To add one:

    from . import ClimateCodec, register

    @register
    class MyAC(ClimateCodec):
        slug = "my_ac"
        name = "My Brand AC"
        fan_modes = ["auto", "low", "high"]

        def encode(self, *, power, temp, fan, swing):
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
    fan_modes: list[str] = []
    swing_modes: list[str] = []

    def encode(self, *, power: bool, temp: float, fan: str, swing: str) -> str:
        """Return the base64 IR code for this appliance state."""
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
