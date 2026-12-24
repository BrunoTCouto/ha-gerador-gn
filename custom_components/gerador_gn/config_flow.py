"""Configuração pela interface."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

import probatio as vol
from homeassistant.config_entries import (
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OperationNotAllowed,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .clients import create_client
from .const import (
    CONF_CONSUMPTION,
    CONF_CONTROL,
    CONF_MODE,
    CONF_TANK,
    DEFAULT_PASSWORD,
    DEFAULT_PORT,
    DOMAIN,
    MODE_ESP,
    MODE_HTTP,
)
from .coordinator import GnConfigEntry
from .models import GnAuthError, GnError

# a senha vai crua na URL do pedido: separador ou espaço ali viraria outro comando
_PASSWORD = re.compile(r"[A-Za-z0-9]{8}")
_HOST = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?")

_PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
_CONNECTION: dict[Any, Any] = {
    vol.Required(CONF_HOST): TextSelector(),
    vol.Required(CONF_PORT, default=DEFAULT_PORT): vol.All(
        vol.Coerce(int), vol.Range(min=1, max=65535)
    ),
}
_MODE: dict[Any, Any] = {
    vol.Required(CONF_MODE, default=MODE_HTTP): SelectSelector(
        SelectSelectorConfig(
            options=[MODE_HTTP, MODE_ESP],
            translation_key=CONF_MODE,
            mode=SelectSelectorMode.LIST,
        )
    ),
}
USER_SCHEMA = vol.Schema(
    {
        **_CONNECTION,
        vol.Required(CONF_PASSWORD, default=DEFAULT_PASSWORD): _PASSWORD_SELECTOR,
        **_MODE,
    }
)
RECONFIGURE_SCHEMA = vol.Schema(
    {**_CONNECTION, vol.Optional(CONF_PASSWORD): _PASSWORD_SELECTOR, **_MODE}
)
REAUTH_SCHEMA = vol.Schema({vol.Required(CONF_PASSWORD): _PASSWORD_SELECTOR})


def _positive(maximum: float, unit: str) -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(
            min=0, max=maximum, step=0.1, mode=NumberSelectorMode.BOX, unit_of_measurement=unit
        )
    )


OPTIONS_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_CONTROL, default=False): BooleanSelector(),
        vol.Optional(CONF_TANK): _positive(10000, "L"),
        vol.Optional(CONF_CONSUMPTION): _positive(1000, "L/h"),
    }
)


def _validate(data: dict[str, Any]) -> dict[str, str]:
    errors = {}
    data[CONF_HOST] = data[CONF_HOST].strip()
    if not _HOST.fullmatch(data[CONF_HOST]):
        errors[CONF_HOST] = "invalid_host"
    if not _PASSWORD.fullmatch(data[CONF_PASSWORD]):
        errors[CONF_PASSWORD] = "invalid_password"
    return errors


async def _try_connection(data: Mapping[str, Any]) -> dict[str, str]:
    client = create_client(data)
    try:
        await client.status()
    except GnAuthError:
        return {"base": "invalid_auth"}
    except GnError:
        return {"base": "cannot_connect"}
    finally:
        await client.close()
    return {}


class GnConfigFlow(ConfigFlow, domain=DOMAIN):
    """Cadastro, troca de dados e senha recusada."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: GnConfigEntry) -> GnOptionsFlow:
        """Tela de opções."""
        return GnOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Cadastra a placa."""
        errors: dict[str, str] = {}
        if user_input is not None and not (errors := _validate(user_input)):
            address = {key: user_input[key] for key in (CONF_HOST, CONF_PORT)}
            self._async_abort_entries_match(address)
            await self.async_set_unique_id(f"{address[CONF_HOST]}:{address[CONF_PORT]}")
            self._abort_if_unique_id_configured()
            if not (errors := await _try_connection(user_input)):
                return self.async_create_entry(title="Gerador", data=user_input)
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Troca IP, porta, senha ou modo sem perder as entidades."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {**entry.data, **user_input}
            if not (errors := await self._async_test_replacing(entry, data)):
                return self.async_update_reload_and_abort(entry, data=data)
        shown = {k: v for k, v in (user_input or entry.data).items() if k != CONF_PASSWORD}
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(RECONFIGURE_SCHEMA, shown),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """A placa recusou a senha."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pede a senha nova."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {**entry.data, **user_input}
            if not (errors := await self._async_test_replacing(entry, data)):
                return self.async_update_reload_and_abort(entry, data=data)
        return self.async_show_form(
            step_id="reauth_confirm", data_schema=REAUTH_SCHEMA, errors=errors
        )

    async def _async_test_replacing(
        self, entry: GnConfigEntry, data: dict[str, Any]
    ) -> dict[str, str]:
        """Testa com a entrada descarregada: dois clientes ao mesmo tempo confundem a placa."""
        if errors := _validate(data):
            return errors
        address = (data[CONF_HOST], data[CONF_PORT])
        if any(
            (other.data[CONF_HOST], other.data[CONF_PORT]) == address
            for other in self._async_current_entries(include_ignore=False)
            if other.entry_id != entry.entry_id
        ):
            return {"base": "address_in_use"}
        errors = {"base": "cannot_connect"}
        try:
            async with entry.setup_lock:  # uma carga em andamento não pode ser descarregada
                pass
            await self.hass.config_entries.async_unload(entry.entry_id)
            errors = await _try_connection(data)
        except OperationNotAllowed:
            errors = {"base": "entry_busy"}
        finally:
            # não usa reload: ele fecharia a própria tela da senha
            if errors and entry.state is ConfigEntryState.NOT_LOADED:
                self.hass.async_create_task(self.hass.config_entries.async_setup(entry.entry_id))
        return errors


class GnOptionsFlow(OptionsFlowWithReload):
    """Libera o controle remoto e informa o tanque."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Única tela."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                OPTIONS_SCHEMA, self.config_entry.options
            ),
        )
