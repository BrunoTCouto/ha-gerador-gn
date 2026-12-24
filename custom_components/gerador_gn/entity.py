"""Base das entidades."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity, DataUpdateCoordinator

from .const import DOMAIN
from .coordinator import GnConfigEntry


class GnEntity[CoordinatorT: DataUpdateCoordinator[Any]](CoordinatorEntity[CoordinatorT]):
    """Entidade do dispositivo Gerador; nome e ícone vêm das traduções e do icons.json."""

    _attr_has_entity_name = True

    def __init__(self, entry: GnConfigEntry, coordinator: CoordinatorT, key: str) -> None:
        """Liga a entidade ao dispositivo."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.unique_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, str(entry.unique_id))},
            name="Gerador",
            manufacturer="GN Automação",
            model="Placa de partida GN02",
            sw_version=entry.runtime_data.status.data.firmware,
        )
