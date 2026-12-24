"""Leitura periódica da placa e envio dos comandos, com as travas do app."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import time

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import GnClient
from .const import CONF_CONTROL, DOMAIN, SCAN_INTERVAL, SCHEDULE_INTERVAL
from .models import (
    Command,
    GnAuthError,
    GnError,
    GnNoReplyError,
    GnSchedule,
    GnStatus,
    ScheduleKind,
)

_LOGGER = logging.getLogger(__name__)

AUTOMATIC_ATTEMPTS = 5
AUTOMATIC_DELAY = 2


@dataclass
class GnRuntimeData:
    """O que a entrada mantém enquanto está carregada."""

    client: GnClient
    status: GnCoordinator
    schedule: GnScheduleCoordinator | None


type GnConfigEntry = ConfigEntry[GnRuntimeData]


def _blocked(key: str) -> ServiceValidationError:
    return ServiceValidationError(translation_domain=DOMAIN, translation_key=key)


def blocked_reason(command: Command, status: GnStatus) -> str | None:
    """Travas do app: devolve a chave da mensagem quando o comando não pode sair agora."""
    needs_automatic = {
        Command.START,
        Command.STOP,
        Command.LOAD_TO_GRID,
        Command.LOAD_TO_GENERATOR,
    }
    if command in needs_automatic and not status.automatic:
        return "needs_automatic"
    if command in {Command.START, Command.STOP} and status.cooling:
        return "cooling"
    if command is Command.START and status.running:
        return "already_running"
    if command in {Command.STOP, Command.LOAD_TO_GENERATOR} and not status.running:
        return "not_running"
    if command is Command.STOP and not status.load_on_grid:
        return "load_on_generator"
    if command is Command.CLEAR_FAULT and status.error_code == 0:
        return "no_fault"
    return None


class GnCoordinator(DataUpdateCoordinator[GnStatus]):
    """Lê o status a cada 10 s e manda os comandos, um por vez."""

    config_entry: GnConfigEntry

    def __init__(self, hass: HomeAssistant, entry: GnConfigEntry, client: GnClient) -> None:
        """Prepara a leitura periódica."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=SCAN_INTERVAL,
            always_update=False,
        )
        self.client = client
        self._busy = asyncio.Lock()

    async def _async_update_data(self) -> GnStatus:
        try:
            return await self.client.status()
        except GnAuthError as err:
            # não usa ConfigEntryAuthFailed: ela para a leitura, e o monitoramento de um
            # gerador não pode ficar parado esperando alguém ver o aviso
            self.config_entry.async_start_reauth(self.hass)
            raise UpdateFailed(translation_domain=DOMAIN, translation_key="auth") from err
        except GnError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="communication",
                translation_placeholders={"error": str(err)},
            ) from err

    @property
    def control_enabled(self) -> bool:
        """O dono liberou os comandos nas opções."""
        return self.client.full and self.config_entry.options.get(CONF_CONTROL, False)

    @asynccontextmanager
    async def _exclusive(self) -> AsyncIterator[None]:
        """Um comando por vez: o segundo toque é recusado, não vai para a fila."""
        if self._busy.locked():
            raise _blocked("busy")
        async with self._busy:
            try:
                yield
            except GnNoReplyError as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="no_reply"
                ) from err
            except GnError as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="communication",
                    translation_placeholders={"error": str(err)},
                ) from err
            finally:
                await self.async_request_refresh()

    def _require_control(self) -> None:
        if not self.control_enabled:
            raise _blocked("control_disabled")

    async def async_command(self, command: Command) -> None:
        """Confere as travas numa leitura feita agora e manda o comando."""
        self._require_control()
        async with self._exclusive():
            if reason := blocked_reason(command, await self.client.status()):
                raise _blocked(reason)
            await self.client.command(command)

    async def async_return_to_automatic(self) -> None:
        """Volta ao automático; do modo remoto, a placa exige passar pelo manual antes."""
        self._require_control()
        async with self._exclusive():
            status = await self.client.status()
            if status.remote:
                if status.running or status.cooling or not status.load_on_grid:
                    raise _blocked("stop_before_automatic")
                await self.client.command(Command.MANUAL)
            elif status.automatic:
                return
            await self._async_leave_manual()

    async def _async_leave_manual(self) -> None:
        """Insiste: parado em manual, o gerador não parte na falta de energia."""
        for attempt in range(1, AUTOMATIC_ATTEMPTS + 1):
            await asyncio.sleep(AUTOMATIC_DELAY)
            try:
                status = await self.client.status()
                if status.automatic and not status.remote:
                    return
                await self.client.command(Command.AUTOMATIC)
            except GnError as err:
                _LOGGER.warning("Tentativa %s de voltar ao automático falhou: %s", attempt, err)
        final: GnStatus | None = None
        try:
            await asyncio.sleep(AUTOMATIC_DELAY)
            final = await self.client.status()
        except GnError as err:
            _LOGGER.warning("Não deu para conferir o modo da placa: %s", err)
        if final is None or not final.automatic or final.remote:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="automatic_not_confirmed"
            )

    async def async_write_timer(self, code: int, value: int) -> None:
        """Grava um tempo programável."""
        async with self._exclusive():
            await self.client.write_timer(code, value)

    async def async_write_clock(self) -> None:
        """Acerta o relógio da placa pelo do Home Assistant."""
        self._require_control()
        async with self._exclusive():
            await self.client.write_clock(dt_util.now())

    async def async_write_program(
        self, kind: ScheduleKind, days: list[str], start: time | None, end: time | None
    ) -> None:
        """Troca a programação e lê de volta para confirmar."""
        self._require_control()
        async with self._exclusive():
            current = await self.client.schedule()
            try:
                wanted = current.with_program(kind, days, start, end)
            except ValueError as err:
                raise _blocked("invalid_program") from err
            await self.client.write_schedule(wanted)
            if not (await self.client.schedule()).same_program(wanted):
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="program_not_confirmed"
                )


@dataclass(frozen=True)
class GnScheduleData:
    """Agenda e quanto o relógio da placa está adiantado, em minutos."""

    schedule: GnSchedule
    clock_drift: int | None


class GnScheduleCoordinator(DataUpdateCoordinator[GnScheduleData]):
    """Lê a agenda, que quase não muda, a cada 30 min."""

    config_entry: GnConfigEntry

    def __init__(self, hass: HomeAssistant, entry: GnConfigEntry, client: GnClient) -> None:
        """Prepara a leitura periódica."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_agenda",
            update_interval=SCHEDULE_INTERVAL,
            always_update=False,
        )
        self.client = client

    async def _async_update_data(self) -> GnScheduleData:
        try:
            schedule = await self.client.schedule()
        except GnError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="communication",
                translation_placeholders={"error": str(err)},
            ) from err
        drift = None
        if schedule.board_time:
            # a placa só tem minutos: compara com o minuto atual
            now = dt_util.now().replace(second=0, microsecond=0, tzinfo=None)
            drift = round((schedule.board_time - now).total_seconds() / 60)
        return GnScheduleData(schedule, drift)
