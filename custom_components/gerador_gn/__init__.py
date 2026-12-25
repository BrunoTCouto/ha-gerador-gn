"""Integração da placa de partida de gerador GN Automação."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .card import async_setup_card
from .clients import create_client
from .const import DOMAIN
from .coordinator import GnConfigEntry, GnCoordinator, GnRuntimeData, GnScheduleCoordinator
from .services import async_setup_services

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.NUMBER, Platform.SENSOR]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Registra as ações e o cartão, que existem mesmo com a placa fora do ar."""
    async_setup_services(hass)
    await async_setup_card(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: GnConfigEntry) -> bool:
    """Conecta na placa e cria as entidades."""
    client = create_client(entry.data)
    coordinator = GnCoordinator(hass, entry, client)
    schedule = GnScheduleCoordinator(hass, entry, client) if client.full else None
    try:
        await coordinator.async_config_entry_first_refresh()
        if schedule:
            # sem agenda a integração continua útil: não trava a carga
            await schedule.async_refresh()
        entry.runtime_data = GnRuntimeData(client, coordinator, schedule)
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except BaseException:
        await client.close()
        raise
    return True


async def async_unload_entry(hass: HomeAssistant, entry: GnConfigEntry) -> bool:
    """Descarrega as entidades e solta a conexão."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.status.async_close()
    return unloaded
