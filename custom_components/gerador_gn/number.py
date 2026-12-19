"""Tempos programáveis (GM01 a GM09). Criados desativados: ative cada um quando quiser editar."""
from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import GnError
from .const import TIMERS
from .coordinator import GnConfigEntry
from .entity import GnEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: GnConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(GnTimer(coordinator, pos, key, icon) for pos, key, _n, icon in TIMERS)


class GnTimer(GnEntity, NumberEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 1
    _attr_native_max_value = 250
    _attr_native_step = 1

    def __init__(self, coordinator, pos: int, key: str, icon: str) -> None:
        super().__init__(coordinator, f"{key}_ajuste")
        self._pos = pos
        self._attr_icon = icon

    @property
    def native_value(self) -> int:
        return self.coordinator.data.timer(self._pos)

    async def async_set_native_value(self, value: float) -> None:
        try:
            await self.coordinator.client.write_timer(self._pos, int(value))
        except GnError as err:
            raise HomeAssistantError(f"Não gravou na placa: {err}") from err
        await self.coordinator.async_request_refresh()
