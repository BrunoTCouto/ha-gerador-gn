"""Tempos programáveis. Criados desativados: ative só os que quiser editar."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import FULL_TIMERS, TIMERS, Timer
from .coordinator import GnConfigEntry, GnCoordinator
from .entity import GnEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant, entry: GnConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Cria os campos editáveis."""
    sent = entry.runtime_data.status.data.timers
    async_add_entities(
        GnTimerNumber(entry, timer) for timer in TIMERS + FULL_TIMERS if timer.code in sent
    )


class GnTimerNumber(GnEntity[GnCoordinator], NumberEntity):
    """Um tempo programável (GMxx)."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False
    _attr_mode = NumberMode.BOX
    _attr_native_step = 1

    def __init__(self, entry: GnConfigEntry, timer: Timer) -> None:
        """Guarda o código e a faixa."""
        super().__init__(entry, entry.runtime_data.status, f"{timer.key}_ajuste")
        self._code = timer.code
        self._attr_native_min_value = timer.minimum
        self._attr_native_max_value = timer.maximum

    @property
    def native_value(self) -> int | None:
        """Valor da última leitura."""
        return self.coordinator.data.timers.get(self._code)

    async def async_set_native_value(self, value: float) -> None:
        """Grava na placa."""
        await self.coordinator.async_write_timer(self._code, int(value))
