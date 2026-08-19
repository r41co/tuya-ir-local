"""Config and options flow for the Tuya IR hub."""
from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_HOST, CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers import config_validation as cv

from . import codecs
from .const import (
    CONF_APPLIANCES,
    CONF_CODEC,
    CONF_COMMAND,
    CONF_DEVICE,
    CONF_DEVICE_ID,
    CONF_LOCAL_KEY,
    CONF_PROTOCOL,
    DEFAULT_LEARN_TIMEOUT,
    DEFAULT_PROTOCOL,
    CONF_TIMEOUT,
    DOMAIN,
    SUPPORTED_PROTOCOLS,
)
from .hub import TuyaIRHub

_LOGGER = logging.getLogger(__name__)

STEP_USER = vol.Schema(
    {
        vol.Required(CONF_HOST): str,
        vol.Required(CONF_DEVICE_ID): str,
        vol.Required(CONF_LOCAL_KEY): str,
        vol.Required(CONF_PROTOCOL, default=DEFAULT_PROTOCOL): vol.In(SUPPORTED_PROTOCOLS),
    }
)


class TuyaIRConfigFlow(ConfigFlow, domain=DOMAIN):
    """Initial setup."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            await self.async_set_unique_id(user_input[CONF_DEVICE_ID])
            self._abort_if_unique_id_configured()

            hub = TuyaIRHub(
                host=user_input[CONF_HOST],
                device_id=user_input[CONF_DEVICE_ID],
                local_key=user_input[CONF_LOCAL_KEY],
                protocol=user_input[CONF_PROTOCOL],
            )
            try:
                # Verifies the key by completing a session negotiation. A
                # status query cannot be used -- this hub never answers one.
                await self.hass.async_add_executor_job(hub.test_connection)
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Connection test failed: %s", err)
                errors["base"] = "cannot_connect"
            else:
                return self.async_create_entry(
                    title=f"IR Hub ({user_input[CONF_HOST]})",
                    data=user_input,
                    options={CONF_APPLIANCES: []},
                )

        return self.async_show_form(step_id="user", data_schema=STEP_USER, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return TuyaIROptionsFlow(config_entry)


class TuyaIROptionsFlow(OptionsFlow):
    """Add or remove appliances (climate entities) after setup."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        # Stored under a private name: assigning to self.config_entry is
        # deprecated in current Home Assistant.
        self._entry = config_entry

    def _appliances(self) -> list[dict[str, str]]:
        return list(self._entry.options.get(CONF_APPLIANCES, []))

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(
            step_id="init", menu_options=["add", "remove", "learn"]
        )

    async def async_step_learn(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Learn one IR code straight from the UI.

        Saves a trip through Developer Tools for the common case of teaching
        the hub a TV or fan remote. The learn itself runs in an executor, so
        the wait does not block the event loop.
        """
        runtime = self.hass.data.get(DOMAIN, {}).get(self._entry.entry_id)
        if runtime is None:
            return self.async_abort(reason="not_loaded")

        errors: dict[str, str] = {}
        if user_input is not None:
            device = user_input[CONF_DEVICE].strip().lower().replace(" ", "_")
            command = user_input[CONF_COMMAND].strip().lower().replace(" ", "_")
            timeout = user_input[CONF_TIMEOUT]
            try:
                code = await self.hass.async_add_executor_job(
                    runtime.hub.learn, timeout
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Learn failed: %s", err)
                errors["base"] = "learn_failed"
            else:
                if not code:
                    errors["base"] = "learn_timeout"
                else:
                    await runtime.store.async_set(device, command, code)
                    return self.async_abort(
                        reason="learn_success",
                        description_placeholders={
                            "device": device,
                            "command": command,
                            "length": str(len(code)),
                        },
                    )

        known = sorted(runtime.store.devices)
        return self.async_show_form(
            step_id="learn",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_DEVICE): str,
                    vol.Required(CONF_COMMAND): str,
                    vol.Required(CONF_TIMEOUT, default=DEFAULT_LEARN_TIMEOUT): vol.All(
                        vol.Coerce(int), vol.Range(min=5, max=120)
                    ),
                }
            ),
            errors=errors,
            description_placeholders={"known": ", ".join(known) or "none yet"},
        )

    async def async_step_add(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        available = codecs.available()
        if not available:
            return self.async_abort(reason="no_codecs")

        errors: dict[str, str] = {}
        if user_input is not None:
            appliances = self._appliances()
            if any(a[CONF_NAME] == user_input[CONF_NAME] for a in appliances):
                errors[CONF_NAME] = "duplicate_name"
            else:
                appliances.append(
                    {CONF_NAME: user_input[CONF_NAME], CONF_CODEC: user_input[CONF_CODEC]}
                )
                return self.async_create_entry(data={CONF_APPLIANCES: appliances})

        return self.async_show_form(
            step_id="add",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_NAME): str,
                    vol.Required(CONF_CODEC): vol.In(available),
                }
            ),
            errors=errors,
        )

    async def async_step_remove(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        appliances = self._appliances()
        if not appliances:
            return self.async_abort(reason="nothing_to_remove")

        if user_input is not None:
            keep = [a for a in appliances if a[CONF_NAME] not in user_input[CONF_APPLIANCES]]
            return self.async_create_entry(data={CONF_APPLIANCES: keep})

        return self.async_show_form(
            step_id="remove",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_APPLIANCES): cv.multi_select(
                        [a[CONF_NAME] for a in appliances]
                    )
                }
            ),
        )
