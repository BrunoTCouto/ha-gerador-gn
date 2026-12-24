"""Botões de comando. Só existem se o controle remoto for liberado nas opções.

São botões, e não um interruptor, de propósito: interruptor entra em "desligar tudo", em grupo
e na voz, e aqui um toque errado dá partida num motor.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.const import EntityCategory, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import GnConfigEntry, GnCoordinator
from .entity import GnEntity
from .models import Command

# sem fila: o Home Assistant seguraria o segundo toque e daria a partida mais tarde. Quem
# recusa comando simultâneo é o coordenador
PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class GnButtonDescription(ButtonEntityDescription):
    """Botão e o que ele faz."""

    press: Callable[[GnCoordinator], Awaitable[None]]


def _command(command: Command) -> Callable[[GnCoordinator], Awaitable[None]]:
    return lambda coordinator: coordinator.async_command(command)


BUTTONS = (
    GnButtonDescription(key="ligar", press=_command(Command.START)),
    GnButtonDescription(key="desligar", press=_command(Command.STOP)),
    GnButtonDescription(key="passar_carga_para_rede", press=_command(Command.LOAD_TO_GRID)),
    GnButtonDescription(key="passar_carga_para_gerador", press=_command(Command.LOAD_TO_GENERATOR)),
    GnButtonDescription(key="voltar_ao_automatico", press=lambda c: c.async_return_to_automatic()),
    GnButtonDescription(key="mudar_para_manual", press=_command(Command.MANUAL)),
    GnButtonDescription(key="limpar_falha", press=_command(Command.CLEAR_FAULT)),
    GnButtonDescription(key="tanque_cheio", press=_command(Command.REFUELED)),
    GnButtonDescription(
        key="acertar_relogio",
        entity_category=EntityCategory.CONFIG,
        press=lambda c: c.async_write_clock(),
    ),
    GnButtonDescription(
        key="zerar_horimetro",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,  # não tem volta
        press=_command(Command.RESET_HOURS),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: GnConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Cria os botões, se o controle estiver liberado."""
    if entry.runtime_data.status.control_enabled:
        async_add_entities(GnButton(entry, d) for d in BUTTONS)
        return
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.domain == Platform.BUTTON:
            registry.async_remove(entity.entity_id)


class GnButton(GnEntity[GnCoordinator], ButtonEntity):
    """Um comando da placa."""

    entity_description: GnButtonDescription

    def __init__(self, entry: GnConfigEntry, description: GnButtonDescription) -> None:
        """Guarda a descrição."""
        super().__init__(entry, entry.runtime_data.status, description.key)
        self.entity_description = description

    async def async_press(self) -> None:
        """Manda o comando."""
        await self.entity_description.press(self.coordinator)
        if self.entity_description.key == "acertar_relogio":
            schedule = self.coordinator.config_entry.runtime_data.schedule
            if schedule:
                await schedule.async_request_refresh()
