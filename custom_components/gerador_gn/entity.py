"""Base das entidades."""
from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import GnCoordinator


class GnEntity(CoordinatorEntity[GnCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: GnCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.unique_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.unique_id)},
            name="Gerador",
            manufacturer="GN Automação",
            model="Placa de partida GN02",
            sw_version=coordinator.data.firmware if coordinator.data else None,
        )
