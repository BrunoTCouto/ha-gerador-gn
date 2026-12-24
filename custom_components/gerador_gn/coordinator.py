"""Leitura periódica da placa e envio dos comandos, com as travas do app."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Coroutine
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import GnClient
from .const import CONF_CONTROL, DOMAIN, SCAN_INTERVAL, SCHEDULE_INTERVAL, SCHEDULE_RETRY
from .models import (
    Command,
    GnAuthError,
    GnError,
    GnFormatError,
    GnSchedule,
    GnStatus,
    GnUnconfirmedError,
    ScheduleKind,
)

_LOGGER = logging.getLogger(__name__)

AUTOMATIC_ATTEMPTS = 8
AUTOMATIC_RESERVED = 3  # tentativas finais, que nunca tiram a placa do automático
AUTOMATIC_DELAY = 2
SCHEDULE_RETRIES = 5


@dataclass
class GnRuntimeData:
    """O que a entrada mantém enquanto está carregada."""

    client: GnClient
    status: GnCoordinator
    schedule: GnScheduleCoordinator | None


type GnConfigEntry = ConfigEntry[GnRuntimeData]


def _blocked(key: str) -> ServiceValidationError:
    return ServiceValidationError(translation_domain=DOMAIN, translation_key=key)


def _log_abandoned(task: asyncio.Task[None]) -> None:
    """Quem pediu já foi embora: o erro só tem o log para aparecer."""
    if not task.cancelled() and (err := task.exception()):
        _LOGGER.error("Comando ao gerador terminou com erro: %s", err)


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
    # vale também sem rede: apagar a casa pede dois passos, passar a carga e desligar. Por isso
    # LOAD_TO_GRID não exige rede presente (o app também não): senão não daria para desligar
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
        self._sending: asyncio.Task[None] | None = None

    async def _async_update_data(self) -> GnStatus:
        try:
            return await self._async_read()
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

    async def _async_read(self) -> GnStatus:
        """Lê o status e confirma na hora qualquer mudança que dispare alerta.

        O protocolo não tem verificação: um bit trocado em "rede externa" ou no código de erro
        seria um alerta crítico falso.
        """
        try:
            status = await self.client.status()
        except GnFormatError:
            status = await self.client.status()
        if self.data and status.signals != self.data.signals:
            with suppress(GnError):  # sem a confirmação vale a primeira: na dúvida, avisa
                return await self.client.status()
        return status

    @property
    def control_enabled(self) -> bool:
        """O dono liberou os comandos nas opções."""
        return self.client.full and self.config_entry.options.get(CONF_CONTROL, False)

    @asynccontextmanager
    async def _exclusive(self) -> AsyncIterator[None]:
        """Um comando por vez: o segundo toque é recusado, não vai para a fila."""
        # quem pediu pode ter sido cancelado com o envio no ar: a vez só é livre com a resposta
        if self._busy.locked() or (self._sending and not self._sending.done()):
            raise _blocked("busy")
        async with self._busy:
            try:
                yield
            except GnUnconfirmedError as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="unconfirmed"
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

    async def _async_send(self, request: Coroutine[Any, Any, None]) -> None:
        """Manda um pedido; enquanto ele estiver no ar, outro comando é recusado."""
        self._sending = self.hass.async_create_task(request, f"{DOMAIN} envio")
        await self._async_finish(self._sending)

    async def _async_finish(self, task: asyncio.Task[None]) -> None:
        """Leva a operação até o fim mesmo que quem pediu seja cancelado, ou o HA pare, no meio.

        Uma automação reiniciada não pode deixar a placa em manual no meio da volta ao automático.
        """

        async def wait_before_stop(_event: Event) -> None:
            await asyncio.wait({task})

        remove = self.hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, wait_before_stop)
        task.add_done_callback(lambda _task: remove())
        try:
            await asyncio.wait({task})  # cancelar a espera não cancela a task
        except asyncio.CancelledError:
            task.add_done_callback(_log_abandoned)
            raise
        task.result()

    async def async_close(self) -> None:
        """Espera o comando em andamento e encerra o cliente."""
        async with self._busy:
            await self.client.close()

    async def async_command(self, command: Command) -> None:
        """Confere as travas numa leitura feita agora e manda o comando."""
        self._require_control()
        async with self._exclusive():
            if reason := blocked_reason(command, await self.client.status()):
                raise _blocked(reason)
            # daqui para trás dá para cancelar; um pedido já enviado vai até a resposta
            await self._async_send(self.client.command(command))

    async def async_return_to_automatic(self) -> None:
        """Volta ao automático; do modo remoto, a placa exige passar pelo manual antes."""
        self._require_control()
        await self._async_finish(
            self.hass.async_create_task(self._async_return_to_automatic(), f"{DOMAIN} automático")
        )

    async def _async_return_to_automatic(self) -> None:
        """Insiste até confirmar: parado em manual, o gerador não parte na falta de energia."""
        async with self._exclusive():
            sent = manual_seen = settled = False
            for attempt in range(AUTOMATIC_ATTEMPTS):
                try:
                    status = await self.client.status()
                    if not status.automatic:
                        settled, manual_seen, sent = False, True, True
                        await self.client.command(Command.AUTOMATIC)
                    elif not status.remote:
                        # se MODOMANUAL saiu e o manual ainda não apareceu, a placa pode estar a
                        # caminho dele: só acredita em duas leituras seguidas
                        if not sent or manual_seen or settled:
                            return
                        settled = True
                    else:
                        settled = False
                        unsafe = status.running or status.cooling or not status.load_on_grid
                        if unsafe and not sent:
                            raise _blocked("stop_before_automatic")
                        last_calls = attempt >= AUTOMATIC_ATTEMPTS - AUTOMATIC_RESERVED
                        if not (unsafe or manual_seen or last_calls):
                            sent = True
                            await self.client.command(Command.MANUAL)
                except GnError as err:
                    if not sent:
                        raise
                    _LOGGER.warning("Volta ao automático, tentativa %s: %s", attempt + 1, err)
                await asyncio.sleep(AUTOMATIC_DELAY)
            with suppress(GnError):
                status = await self.client.status()
                if status.automatic and not status.remote:
                    return
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="automatic_not_confirmed"
            )

    async def async_write_timer(self, code: int, value: int) -> None:
        """Grava um tempo programável."""
        async with self._exclusive():
            await self._async_send(self.client.write_timer(code, value))

    async def async_write_clock(self) -> None:
        """Acerta o relógio da placa pelo do Home Assistant."""
        self._require_control()
        async with self._exclusive():
            await self._async_send(self.client.write_clock(dt_util.now()))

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
            await self._async_send(self.client.write_schedule(wanted))
            try:
                confirmed = (await self.client.schedule()).same_program(wanted)
            except GnError:
                confirmed = False
            if not confirmed:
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
        self._failures = 0

    async def _async_update_data(self) -> GnScheduleData:
        try:
            schedule = await self.client.schedule()
        except GnError as err:
            self._failures += 1
            retry = self._failures <= SCHEDULE_RETRIES  # firmware sem agenda não responde nunca
            self.update_interval = SCHEDULE_RETRY if retry else SCHEDULE_INTERVAL
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="communication",
                translation_placeholders={"error": str(err)},
            ) from err
        self._failures = 0
        self.update_interval = SCHEDULE_INTERVAL
        drift = None
        if schedule.board_time:
            # a placa só tem minutos: compara com o minuto atual
            now = dt_util.now().replace(second=0, microsecond=0, tzinfo=None)
            drift = round((schedule.board_time - now).total_seconds() / 60)
        return GnScheduleData(schedule, drift)
