"""Config, reconfigure and subentry flows for the Tuya IR hub.

Structure:

    config entry              one IR hub                 (device: the hub)
      subentry "appliance"    one air conditioner        (device + climate.*)
      subentry "remote"       one learned remote         (device + remote.*)

Subentries rather than an options list, because an appliance behind a hub is a
*thing you own*, not a setting: it deserves its own device page, its own name,
and its own remove button. Add the integration once per hub; hubs are keyed by
device id so the same one cannot be added twice.
"""
from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_HOST, CONF_NAME
from homeassistant.core import callback

from . import codecs
from .const import (
    CONF_CODEC,
    CONF_COMMAND,
    CONF_DEVICE_ID,
    CONF_LOCAL_KEY,
    CONF_NAMESPACE,
    CONF_PROTOCOL,
    CONF_TIMEOUT,
    DEFAULT_LEARN_TIMEOUT,
    DEFAULT_PROTOCOL,
    DOMAIN,
    SUBENTRY_APPLIANCE,
    SUBENTRY_REMOTE,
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


def _slug(value: str) -> str:
    """Normalise a user-typed name the way the code store expects it."""
    return value.strip().lower().replace(" ", "_")


class TuyaIRConfigFlow(ConfigFlow, domain=DOMAIN):
    """Initial setup and reconfiguration of one hub."""

    VERSION = 2

    async def _async_test(self, user_input: dict[str, Any]) -> bool:
        """True if host/id/key/protocol can complete a session negotiation."""
        hub = TuyaIRHub(
            host=user_input[CONF_HOST],
            device_id=user_input[CONF_DEVICE_ID],
            local_key=user_input[CONF_LOCAL_KEY],
            protocol=user_input[CONF_PROTOCOL],
        )
        try:
            # Verifies the key by completing a session negotiation. A status
            # query cannot be used -- this hub never answers one.
            await self.hass.async_add_executor_job(hub.test_connection)
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Connection test failed: %s", err)
            return False
        return True

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            await self.async_set_unique_id(user_input[CONF_DEVICE_ID])
            self._abort_if_unique_id_configured()

            if await self._async_test(user_input):
                return self.async_create_entry(
                    title=f"IR Hub ({user_input[CONF_HOST]})", data=user_input
                )
            errors["base"] = "cannot_connect"

        return self.async_show_form(step_id="user", data_schema=STEP_USER, errors=errors)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the address or local key without losing the devices behind it.

        The local key rotates every time the hub is re-paired in the Tuya app,
        which otherwise looks exactly like the device having died.
        """
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            await self.async_set_unique_id(user_input[CONF_DEVICE_ID])
            self._abort_if_unique_id_mismatch(reason="wrong_hub")
            if await self._async_test(user_input):
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates=user_input,
                    title=f"IR Hub ({user_input[CONF_HOST]})",
                )
            errors["base"] = "cannot_connect"

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(STEP_USER, entry.data),
            errors=errors,
        )

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        return {
            SUBENTRY_APPLIANCE: ApplianceSubentryFlow,
            SUBENTRY_REMOTE: RemoteSubentryFlow,
        }


class ApplianceSubentryFlow(ConfigSubentryFlow):
    """Add or reconfigure one codec-driven appliance (an AC)."""

    def _schema(self) -> vol.Schema:
        return vol.Schema(
            {
                vol.Required(CONF_NAME): str,
                vol.Required(CONF_CODEC): vol.In(codecs.available()),
            }
        )

    def _taken(self, exclude: str | None = None) -> set[str]:
        entry = self._get_entry()
        return {
            sub.title
            for sub in entry.subentries.values()
            if sub.subentry_type == SUBENTRY_APPLIANCE and sub.subentry_id != exclude
        }

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        if not codecs.available():
            return self.async_abort(reason="no_codecs")

        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input[CONF_NAME] in self._taken():
                errors[CONF_NAME] = "duplicate_name"
            else:
                return self.async_create_entry(
                    title=user_input[CONF_NAME],
                    data={
                        CONF_NAME: user_input[CONF_NAME],
                        CONF_CODEC: user_input[CONF_CODEC],
                    },
                    unique_id=_slug(user_input[CONF_NAME]),
                )

        return self.async_show_form(step_id="user", data_schema=self._schema(), errors=errors)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        subentry = self._get_reconfigure_subentry()
        errors: dict[str, str] = {}

        if user_input is not None:
            if user_input[CONF_NAME] in self._taken(exclude=subentry.subentry_id):
                errors[CONF_NAME] = "duplicate_name"
            else:
                return self.async_update_and_abort(
                    self._get_entry(),
                    subentry,
                    title=user_input[CONF_NAME],
                    data={
                        CONF_NAME: user_input[CONF_NAME],
                        CONF_CODEC: user_input[CONF_CODEC],
                    },
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(self._schema(), subentry.data),
            errors=errors,
        )


class RemoteSubentryFlow(ConfigSubentryFlow):
    """Create a learned remote, then teach it buttons one at a time."""

    _namespace: str

    def _runtime(self):
        return self.hass.data.get(DOMAIN, {}).get(self._get_entry().entry_id)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            namespace = _slug(user_input[CONF_NAME])
            taken = {
                sub.data.get(CONF_NAMESPACE)
                for sub in self._get_entry().subentries.values()
                if sub.subentry_type == SUBENTRY_REMOTE
            }
            if namespace in taken:
                errors[CONF_NAME] = "duplicate_name"
            else:
                self._namespace = namespace
                return self.async_create_entry(
                    title=user_input[CONF_NAME],
                    data={CONF_NAME: user_input[CONF_NAME], CONF_NAMESPACE: namespace},
                    unique_id=namespace,
                )

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required(CONF_NAME): str}),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """The remote's own page: teach it another button."""
        runtime = self._runtime()
        if runtime is None:
            return self.async_abort(reason="not_loaded")

        subentry = self._get_reconfigure_subentry()
        namespace = subentry.data[CONF_NAMESPACE]
        errors: dict[str, str] = {}

        if user_input is not None:
            command = _slug(user_input[CONF_COMMAND])
            try:
                code = await self.hass.async_add_executor_job(
                    runtime.hub.learn, user_input[CONF_TIMEOUT]
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Learn failed: %s", err)
                errors["base"] = "learn_failed"
            else:
                if not code:
                    errors["base"] = "learn_timeout"
                else:
                    await runtime.store.async_set(namespace, command, code)
                    return self.async_abort(
                        reason="learn_success",
                        description_placeholders={
                            "device": namespace,
                            "command": command,
                            "length": str(len(code)),
                        },
                    )

        known = runtime.store.commands(namespace)
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_COMMAND): str,
                    vol.Required(CONF_TIMEOUT, default=DEFAULT_LEARN_TIMEOUT): vol.All(
                        vol.Coerce(int), vol.Range(min=5, max=120)
                    ),
                }
            ),
            errors=errors,
            description_placeholders={"known": ", ".join(known) or "none yet"},
        )
