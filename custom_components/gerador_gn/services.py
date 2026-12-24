"""Ação que grava a programação da placa."""

from __future__ import annotations

import probatio as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN
from .coordinator import GnConfigEntry
from .models import DAYS, ScheduleKind

SERVICE_SET_PROGRAM = "definir_programacao"
ATTR_KIND = "tipo"
ATTR_DAYS = "dias"
ATTR_START = "inicio"
ATTR_END = "fim"

SET_PROGRAM_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Required(ATTR_KIND): vol.Coerce(ScheduleKind),
        vol.Optional(ATTR_DAYS, default=list): vol.All(cv.ensure_list, [vol.In(DAYS)]),
        vol.Optional(ATTR_START): cv.time,
        vol.Optional(ATTR_END): cv.time,
    }
)


async def _async_set_program(call: ServiceCall) -> None:
    entry: GnConfigEntry | None = call.hass.config_entries.async_get_entry(
        call.data[ATTR_CONFIG_ENTRY_ID]
    )
    if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="entry_not_loaded")
    runtime = entry.runtime_data
    try:
        await runtime.status.async_write_program(
            call.data[ATTR_KIND],
            call.data[ATTR_DAYS],
            call.data.get(ATTR_START),
            call.data.get(ATTR_END),
        )
    finally:
        if runtime.schedule:
            await runtime.schedule.async_request_refresh()


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Registra as ações da integração."""
    hass.services.async_register(
        DOMAIN, SERVICE_SET_PROGRAM, _async_set_program, schema=SET_PROGRAM_SCHEMA
    )
