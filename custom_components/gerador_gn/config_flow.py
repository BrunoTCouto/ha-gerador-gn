"""Configuração pela interface."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT

from homeassistant.helpers.selector import SelectSelector, SelectSelectorConfig, SelectSelectorMode

from .api import CLIENTS, GnAuthError, GnError
from .const import CONF_MODE, DEFAULT_PORT, DOMAIN, MODE_ESP, MODE_HTTP

SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): str,
        vol.Required(CONF_PORT, default=DEFAULT_PORT): int,
        vol.Required(CONF_PASSWORD, default="00000000"): str,
        vol.Required(CONF_MODE, default=MODE_HTTP): SelectSelector(
            SelectSelectorConfig(
                options=[MODE_HTTP, MODE_ESP],
                translation_key=CONF_MODE,
                mode=SelectSelectorMode.LIST,
            )
        ),
    }
)


class GnConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if len(user_input[CONF_PASSWORD]) != 8:
                errors[CONF_PASSWORD] = "password_length"
            else:
                await self.async_set_unique_id(f"{user_input[CONF_HOST]}:{user_input[CONF_PORT]}")
                self._abort_if_unique_id_configured()
                client = CLIENTS[user_input[CONF_MODE]](
                    user_input[CONF_HOST], user_input[CONF_PORT], user_input[CONF_PASSWORD]
                )
                try:
                    await client.status()
                except GnAuthError:
                    errors["base"] = "invalid_auth"
                except GnError:
                    errors["base"] = "cannot_connect"
                finally:
                    await client.close()
                if not errors:
                    return self.async_create_entry(title="Gerador", data=user_input)
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Troca IP, senha ou modo sem perder as entidades.

        Não testa ao vivo: a integração já está conectada ao conversor, e dois clientes ao
        mesmo tempo confundem a placa. Se os dados estiverem errados, a entrada fica em
        "tentando de novo" e o log mostra o motivo.
        """
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            if len(user_input[CONF_PASSWORD]) != 8:
                errors[CONF_PASSWORD] = "password_length"
            else:
                return self.async_update_reload_and_abort(entry, data_updates=user_input)
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(SCHEMA, user_input or entry.data),
            errors=errors,
        )
