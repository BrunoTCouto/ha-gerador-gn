"""Sensores da placa."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfElectricPotential,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_CONSUMPTION, CONF_TANK, ERRORS, FULL_TIMERS, TIMERS, UNKNOWN_ERROR
from .coordinator import GnConfigEntry, GnCoordinator, GnScheduleCoordinator, GnScheduleData
from .entity import GnEntity
from .models import GnStatus, ScheduleKind

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class GnSensorDescription(SensorEntityDescription):
    """Sensor do status e de onde sai o valor."""

    value: Callable[[GnStatus], str | float | None]


@dataclass(frozen=True, kw_only=True)
class GnScheduleSensorDescription(SensorEntityDescription):
    """Sensor da agenda e de onde sai o valor."""

    value: Callable[[GnScheduleData], str | float | None]
    attributes: Callable[[GnScheduleData], dict[str, Any]] | None = None


def _timer_sensor(code: int, key: str) -> GnSensorDescription:
    return GnSensorDescription(
        key=key, entity_category=EntityCategory.DIAGNOSTIC, value=lambda s: s.timers.get(code)
    )


SENSORS = (
    GnSensorDescription(
        key="bateria",
        device_class=SensorDeviceClass.VOLTAGE,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        state_class=SensorStateClass.MEASUREMENT,
        value=lambda s: s.battery,
    ),
    GnSensorDescription(
        key="horimetro",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value=lambda s: s.hour_meter,
    ),
    GnSensorDescription(
        key="erro",
        device_class=SensorDeviceClass.ENUM,
        options=sorted({*ERRORS.values(), UNKNOWN_ERROR}),
        value=lambda s: s.error,
    ),
    GnSensorDescription(
        key="alimentacao",
        device_class=SensorDeviceClass.ENUM,
        options=["rede", "gerador", "sem_alimentacao"],
        value=lambda s: s.supply,
    ),
    GnSensorDescription(
        key="firmware", entity_category=EntityCategory.DIAGNOSTIC, value=lambda s: s.firmware
    ),
    *(_timer_sensor(timer.code, timer.key) for timer in TIMERS),
)

FULL_SENSORS = (
    GnSensorDescription(
        key="uso_desde_abastecimento",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        value=lambda s: s.minutes_since_refuel,
    ),
)


def _program_attributes(data: GnScheduleData) -> dict[str, Any]:
    if not (window := data.schedule.window):
        return {}
    return {
        "dias": data.schedule.days,
        "inicio": f"{window[0]:%H:%M}",
        "fim": f"{window[1]:%H:%M}",
    }


SCHEDULE_SENSORS = (
    GnScheduleSensorDescription(
        key="programacao",
        device_class=SensorDeviceClass.ENUM,
        options=[kind.value for kind in ScheduleKind],
        value=lambda d: d.schedule.kind.value,
        attributes=_program_attributes,
    ),
    GnScheduleSensorDescription(
        key="desvio_relogio",
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        value=lambda d: d.clock_drift,
    ),
)


def _fuel_sensor(options: Mapping[str, Any]) -> GnSensorDescription | None:
    """Estimativa do app: tempo ligado desde o último "tanque cheio" vezes o consumo."""
    tank, consumption = options.get(CONF_TANK), options.get(CONF_CONSUMPTION)
    if not tank or not consumption:
        return None

    def remaining(status: GnStatus) -> float | None:
        if status.minutes_since_refuel is None:
            return None
        used = status.minutes_since_refuel / 60 * consumption
        return max(0, round(100 - used / tank * 100))

    return GnSensorDescription(
        key="combustivel_estimado",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value=remaining,
    )


async def async_setup_entry(
    hass: HomeAssistant, entry: GnConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Cria os sensores."""
    descriptions = list(SENSORS)
    if entry.runtime_data.client.full:
        descriptions += FULL_SENSORS
        sent = entry.runtime_data.status.data.timers
        descriptions += [_timer_sensor(t.code, t.key) for t in FULL_TIMERS if t.code in sent]
        if fuel := _fuel_sensor(entry.options):
            descriptions.append(fuel)
    async_add_entities(GnSensor(entry, d) for d in descriptions)
    if schedule := entry.runtime_data.schedule:
        async_add_entities(GnScheduleSensor(entry, schedule, d) for d in SCHEDULE_SENSORS)


class GnSensor(GnEntity[GnCoordinator], SensorEntity):
    """Um valor do status."""

    entity_description: GnSensorDescription

    def __init__(self, entry: GnConfigEntry, description: GnSensorDescription) -> None:
        """Guarda a descrição."""
        super().__init__(entry, entry.runtime_data.status, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> str | float | None:
        """Valor da última leitura."""
        return self.entity_description.value(self.coordinator.data)


class GnScheduleSensor(GnEntity[GnScheduleCoordinator], SensorEntity):
    """Um valor da agenda."""

    entity_description: GnScheduleSensorDescription

    def __init__(
        self,
        entry: GnConfigEntry,
        coordinator: GnScheduleCoordinator,
        description: GnScheduleSensorDescription,
    ) -> None:
        """Guarda a descrição."""
        super().__init__(entry, coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> str | float | None:
        """Valor da última leitura."""
        return self.entity_description.value(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Dias e horários da programação ativa."""
        attributes = self.entity_description.attributes
        return attributes(self.coordinator.data) if attributes else None
