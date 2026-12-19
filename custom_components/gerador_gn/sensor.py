"""Sensores da placa."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfElectricPotential, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import ERRORS, TIMERS
from .coordinator import GnConfigEntry, GnStatus
from .entity import GnEntity


@dataclass(frozen=True, kw_only=True)
class GnSensorDescription(SensorEntityDescription):
    value: Callable[[GnStatus], str | int | float]


SENSORS = [
    GnSensorDescription(
        key="bateria",
        device_class=SensorDeviceClass.VOLTAGE,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        state_class=SensorStateClass.MEASUREMENT,
        value=lambda s: s.battery,
    ),
    GnSensorDescription(
        key="horimetro",
        icon="mdi:timer-outline",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value=lambda s: s.hour_meter,
    ),
    GnSensorDescription(
        key="erro",
        icon="mdi:alert-circle-outline",
        device_class=SensorDeviceClass.ENUM,
        options=sorted(set(ERRORS.values()) | {"desconhecido"}),
        value=lambda s: s.error,
    ),
    GnSensorDescription(
        key="fase",
        icon="mdi:engine",
        device_class=SensorDeviceClass.ENUM,
        options=["espera", "partida", "aquecendo", "ligado", "retorno_rede", "resfriando",
                 "teste", "sem_rede_manual", "alarme"],
        value=lambda s: s.phase,
    ),
    GnSensorDescription(
        key="alimentacao",
        icon="mdi:transmission-tower",
        device_class=SensorDeviceClass.ENUM,
        options=["rede", "gerador", "sem_alimentacao"],
        value=lambda s: s.supply,
    ),
    GnSensorDescription(
        key="firmware",
        icon="mdi:chip",
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda s: s.firmware,
    ),
] + [
    GnSensorDescription(
        key=key,
        icon=icon,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda s, p=pos: s.timer(p),
    )
    for pos, key, _name, icon in TIMERS
]


async def async_setup_entry(
    hass: HomeAssistant, entry: GnConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(GnSensor(coordinator, d) for d in SENSORS)


class GnSensor(GnEntity, SensorEntity):
    entity_description: GnSensorDescription

    def __init__(self, coordinator, description: GnSensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self):
        return self.entity_description.value(self.coordinator.data)
