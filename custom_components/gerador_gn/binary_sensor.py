"""Sensores binários da placa."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import GnConfigEntry, GnStatus
from .entity import GnEntity


@dataclass(frozen=True, kw_only=True)
class GnBinaryDescription(BinarySensorEntityDescription):
    value: Callable[[GnStatus], bool]


BINARIES = [
    GnBinaryDescription(
        key="ligado", device_class=BinarySensorDeviceClass.RUNNING, value=lambda s: s.running
    ),
    GnBinaryDescription(
        key="rede_externa", device_class=BinarySensorDeviceClass.POWER, value=lambda s: s.grid
    ),
    GnBinaryDescription(
        key="carga_na_rede", icon="mdi:transmission-tower", value=lambda s: s.load_on_grid
    ),
    GnBinaryDescription(key="resfriamento", icon="mdi:snowflake", value=lambda s: s.cooling),
    GnBinaryDescription(key="modo_automatico", icon="mdi:autorenew", value=lambda s: s.automatic),
    GnBinaryDescription(
        key="falha",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value=lambda s: s.error_code != 0,
    ),
]


async def async_setup_entry(
    hass: HomeAssistant, entry: GnConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(GnBinary(coordinator, d) for d in BINARIES)


class GnBinary(GnEntity, BinarySensorEntity):
    entity_description: GnBinaryDescription

    def __init__(self, coordinator, description: GnBinaryDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool:
        return self.entity_description.value(self.coordinator.data)
