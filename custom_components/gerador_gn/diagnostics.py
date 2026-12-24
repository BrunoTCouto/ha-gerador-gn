"""Diagnóstico para anexar em issue, sem senha nem endereço."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST, CONF_PASSWORD
from homeassistant.core import HomeAssistant

from .coordinator import GnConfigEntry

TO_REDACT = {CONF_HOST, CONF_PASSWORD}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: GnConfigEntry
) -> dict[str, Any]:
    """Configuração e a última resposta da placa, campo a campo."""
    runtime = entry.runtime_data
    schedule = runtime.schedule.data if runtime.schedule else None
    return {
        "data": async_redact_data(dict(entry.data), TO_REDACT),
        "options": dict(entry.options),
        "status": list(runtime.status.data.raw),
        "schedule": list(schedule.schedule.raw) if schedule else None,
        "clock_drift": schedule.clock_drift if schedule else None,
    }
