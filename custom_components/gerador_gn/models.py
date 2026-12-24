"""Formato dos dados da placa: leitura do status e da agenda, montagem dos pedidos.

Nada aqui faz rede. Campo fora do formato é erro, nunca vira zero: um zero inventado em
"rede externa" seria lido como falta de energia.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, time
from enum import StrEnum

from .const import ERRORS, FULL_TIMERS, TIMERS, UNKNOWN_ERROR


class GnError(Exception):
    """Falha de comunicação com a placa."""


class GnAuthError(GnError):
    """A placa recusou a senha (ERRS&)."""


class GnNoReplyError(GnError):
    """O pedido saiu, mas a resposta não veio: não dá para saber se a placa executou."""


class Command(StrEnum):
    """Comandos sem valor. CARGADESL (casa sem rede e sem gerador) fica de fora de propósito."""

    START = "LIGARGERA"
    STOP = "DESLIGARGERA"
    LOAD_TO_GRID = "CARGAREDE"
    LOAD_TO_GENERATOR = "CARGAGERADOR"
    AUTOMATIC = "MODOAUTOMA"
    MANUAL = "MODOMANUAL"
    CLEAR_FAULT = "RESETFAL"
    REFUELED = "RESETTAN"
    RESET_HOURS = "ZERARCH"


def _fields(text: str, marker: str, count: int) -> tuple[str, ...]:
    """Separa a resposta em campos; o campo 0 é o próprio marcador."""
    start = text.find(marker)
    if start < 0:
        raise GnError(f"resposta sem {marker}")
    parts = text[start:].strip().split("*")
    # todo campo termina em "*": sem ele, o último chegou cortado
    fields = tuple(part.strip() for part in parts[:-1])
    if len(fields) < count:
        raise GnError(f"{marker} incompleto: {len(fields)} de {count} campos")
    return fields


def _number(fields: tuple[str, ...], index: int) -> int:
    value = fields[index]
    if not (value.isascii() and value.isdigit()):
        raise GnError(f"campo {index} inválido: {value[:12]!r}")
    return int(value)


def _flag(fields: tuple[str, ...], index: int) -> bool:
    value = _number(fields, index)
    if value > 1:
        raise GnError(f"campo {index} deveria ser 0 ou 1: {value}")
    return value == 1


@dataclass(frozen=True)
class GnStatus:
    """Uma leitura do status."""

    raw: tuple[str, ...]
    timers: dict[int, int]
    battery: float
    error_code: int
    hour_meter: int
    load_on_grid: bool
    running: bool
    grid: bool
    cooling: bool
    automatic: bool
    firmware: str
    # só no status completo
    remote: bool | None = None
    minutes_since_refuel: int | None = None

    @classmethod
    def parse(cls, text: str) -> GnStatus:
        """Lê STATUSPAGO& (completo) ou STATUS& (básico)."""
        full = "STATUSPAGO&" in text
        fields = _fields(text, "STATUSPAGO&", 26) if full else _fields(text, "STATUS&", 22)
        # o básico tem dois campos a mais antes da bateria
        base = 10 if full else 12
        timers = {timer.code: _number(fields, timer.code) for timer in TIMERS}
        if full:
            timers |= {10: _number(fields, 22), 11: _number(fields, 24), 12: _number(fields, 25)}
        return cls(
            raw=fields,
            timers=timers,
            battery=_number(fields, base) / 10,
            error_code=_number(fields, base + 1),
            hour_meter=_number(fields, base + 2),
            load_on_grid=_flag(fields, base + 3),
            running=_flag(fields, base + 4),
            grid=_flag(fields, base + 5),
            cooling=_flag(fields, base + 6),
            automatic=_flag(fields, base + 8),
            firmware=fields[base + 9],
            remote=_flag(fields, 21) if full else None,
            minutes_since_refuel=_number(fields, 20) * 10 if full else None,
        )

    @property
    def error(self) -> str:
        """Nome do erro, nos textos do app."""
        return ERRORS.get(self.error_code, UNKNOWN_ERROR)

    @property
    def supply(self) -> str:
        """Quem alimenta a casa."""
        if self.load_on_grid and self.grid:
            return "rede"
        if not self.load_on_grid and self.running and not self.cooling:
            return "gerador"
        return "sem_alimentacao"


DAYS = {"dom": 2, "seg": 4, "ter": 8, "qua": 16, "qui": 32, "sex": 64, "sab": 128}
_ENABLED = 1


class ScheduleKind(StrEnum):
    """A placa aceita uma programação por vez."""

    NONE = "nenhuma"
    RUN = "partida"  # liga no início e desliga no fim ("horário de ponta" no app)
    BLOCK = "bloqueio"  # entre início e fim o gerador não parte, nem na falta de energia


def _clock(fields: tuple[str, ...], index: int) -> time:
    try:
        return time(_number(fields, index), _number(fields, index + 1))
    except ValueError as err:
        raise GnError(f"horário inválido na agenda: {err}") from err


@dataclass(frozen=True)
class GnSchedule:
    """Agenda da placa e o relógio que ela segue."""

    raw: tuple[str, ...]
    run_mask: int
    block_mask: int
    block_start: time
    run_start: time
    block_end: time
    run_end: time
    board_time: datetime | None

    @classmethod
    def parse(cls, text: str) -> GnSchedule:
        """Lê CONFIGPAGO&."""
        fields = _fields(text, "CONFIGPAGO&", 17)
        masks = _number(fields, 1), _number(fields, 2)
        if max(masks) > 255:
            raise GnError(f"dias inválidos na agenda: {masks}")
        try:
            day, month, year = (_number(fields, i) for i in (11, 12, 13))
            board_time = datetime(2000 + year, month, day, _number(fields, 15), _number(fields, 16))  # noqa: DTZ001
        except ValueError:  # relógio nunca acertado
            board_time = None
        return cls(
            raw=fields,
            run_mask=masks[0],
            block_mask=masks[1],
            block_start=_clock(fields, 3),
            run_start=_clock(fields, 5),
            block_end=_clock(fields, 7),
            run_end=_clock(fields, 9),
            board_time=board_time,
        )

    @property
    def kind(self) -> ScheduleKind:
        """Qual das duas programações está ativa."""
        if self.run_mask & _ENABLED:
            return ScheduleKind.RUN
        if self.block_mask & _ENABLED:
            return ScheduleKind.BLOCK
        return ScheduleKind.NONE

    @property
    def days(self) -> list[str]:
        """Dias da programação ativa."""
        mask = {ScheduleKind.RUN: self.run_mask, ScheduleKind.BLOCK: self.block_mask}.get(
            self.kind, 0
        )
        return [day for day, bit in DAYS.items() if mask & bit]

    @property
    def window(self) -> tuple[time, time] | None:
        """Início e fim da programação ativa."""
        if self.kind is ScheduleKind.RUN:
            return self.run_start, self.run_end
        if self.kind is ScheduleKind.BLOCK:
            return self.block_start, self.block_end
        return None

    def with_program(
        self, kind: ScheduleKind, days: list[str], start: time | None, end: time | None
    ) -> GnSchedule:
        """Agenda com só esta programação ativa; os dados da outra ficam guardados."""
        off = replace(
            self, run_mask=self.run_mask & ~_ENABLED, block_mask=self.block_mask & ~_ENABLED
        )
        if kind is ScheduleKind.NONE:
            return off
        if not days or start is None or end is None or start == end:
            raise ValueError("a programação precisa de dias e de início diferente do fim")
        mask = _ENABLED | sum(DAYS[day] for day in set(days))
        if kind is ScheduleKind.RUN:
            return replace(off, run_mask=mask, run_start=start, run_end=end)
        return replace(off, block_mask=mask, block_start=start, block_end=end)

    def same_program(self, other: GnSchedule) -> bool:
        """Compara a programação, sem o relógio."""
        return self.encode() == other.encode()

    def encode(self) -> str:
        """Valor do RECEBEPROG&: dias, dias, bloqueia, parte, desbloqueia, desliga."""
        times = (self.block_start, self.run_start, self.block_end, self.run_end)
        return f"{self.run_mask:03d}{self.block_mask:03d}" + "".join(f"{t:%H%M}" for t in times)


def encode_clock(now: datetime) -> str:
    """Valor do RECEBERELO&: DDMMAA, dia da semana (domingo = 01) e HHMM."""
    return f"{now:%d%m%y}{now.isoweekday() % 7 + 1:02d}{now:%H%M}"


def encode_timer(code: int, value: int) -> str:
    """Pedido GMxx&VVVVV, só dentro da faixa que o app aceita."""
    timer = next((t for t in TIMERS + FULL_TIMERS if t.code == code), None)
    if timer is None or not timer.minimum <= value <= timer.maximum:
        raise ValueError(f"GM{code:02d} não aceita {value}")
    return f"GM{code:02d}&{value:05d}"
