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

from .coordinator import GnConfigEntry, GnCoordinator
from .entity import GnEntity
from .models import GnStatus

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class GnBinaryDescription(BinarySensorEntityDescription):
    """Sensor binário e de onde sai o valor."""

    value: Callable[[GnStatus], bool | None]
    full_only: bool = False


BINARIES = (
    GnBinaryDescription(
        key="ligado", device_class=BinarySensorDeviceClass.RUNNING, value=lambda s: s.running
    ),
    GnBinaryDescription(
        key="rede_externa", device_class=BinarySensorDeviceClass.POWER, value=lambda s: s.grid
    ),
    GnBinaryDescription(key="carga_na_rede", value=lambda s: s.load_on_grid),
    GnBinaryDescription(key="resfriamento", value=lambda s: s.cooling),
    GnBinaryDescription(key="modo_automatico", value=lambda s: s.automatic),
    GnBinaryDescription(key="modo_remoto", value=lambda s: s.remote, full_only=True),
    GnBinaryDescription(
        key="falha",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value=lambda s: s.error_code != 0,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: GnConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Cria os sensores binários."""
    full = entry.runtime_data.client.full
    async_add_entities(GnBinary(entry, d) for d in BINARIES if full or not d.full_only)


class GnBinary(GnEntity[GnCoordinator], BinarySensorEntity):
    """Um sinal do status."""

    entity_description: GnBinaryDescription

    def __init__(self, entry: GnConfigEntry, description: GnBinaryDescription) -> None:
        """Guarda a descrição."""
        super().__init__(entry, entry.runtime_data.status, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        """Valor da última leitura."""
        return self.entity_description.value(self.coordinator.data)
