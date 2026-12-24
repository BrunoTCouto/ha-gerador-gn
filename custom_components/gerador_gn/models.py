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


class GnFormatError(GnError):
    """A resposta chegou corrompida ou cortada."""


class GnTruncatedError(GnFormatError):
    """A resposta veio menor que o tamanho anunciado; guarda o pedaço que chegou."""

    def __init__(self, text: str) -> None:
        """Guarda o que chegou."""
        super().__init__("resposta cortada")
        self.text = text


class GnUnconfirmedError(GnError):
    """O pedido saiu sem confirmação: não dá para saber se a placa executou."""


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
        raise GnFormatError(f"resposta sem {marker}")
    parts = text[start:].strip().split("*")
    # todo campo termina em "*": sem ele, o último chegou cortado
    fields = tuple(part.strip() for part in parts[:-1])
    if len(fields) < count:
        raise GnFormatError(f"{marker} incompleto: {len(fields)} de {count} campos")
    return fields


def _number(fields: tuple[str, ...], index: int, width: int) -> int:
    """Lê um número de largura fixa: um byte perdido na serial não pode virar outro valor."""
    value = fields[index]
    if len(value) != width or not (value.isascii() and value.isdigit()):
        raise GnFormatError(f"campo {index} inválido: {value[:12]!r}")
    return int(value)


def _flag(fields: tuple[str, ...], index: int, width: int = 3) -> bool:
    value = _number(fields, index, width)
    if value > 1:
        raise GnFormatError(f"campo {index} deveria ser 0 ou 1: {value}")
    return value == 1


def _battery(value: str) -> float:
    """Aceita qualquer largura: não se sabe se a placa manda 095 ou 95 com a bateria fraca.

    Recusar o status inteiro justo nessa hora seria pior que um valor errado no gráfico.
    """
    if not (value.isascii() and value.isdigit() and len(value) <= 3):
        raise GnFormatError(f"bateria inválida: {value[:12]!r}")
    return int(value) / 10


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
        fields = _fields(text, "STATUSPAGO&", 22) if full else _fields(text, "STATUS&", 22)
        # o básico tem dois campos a mais antes da bateria
        base = 10 if full else 12
        timers = {timer.code: _number(fields, timer.code, 3) for timer in TIMERS}
        if full:
            # o app trata estes como opcionais: firmware mais antigo não manda
            extra = {10: 22, 11: 24, 12: 25}
            timers |= {
                code: _number(fields, index, 3)
                for code, index in extra.items()
                if index < len(fields)
            }
        return cls(
            raw=fields,
            timers=timers,
            battery=_battery(fields[base]),
            error_code=_number(fields, base + 1, 3),
            hour_meter=_number(fields, base + 2, 5),
            load_on_grid=_flag(fields, base + 3),
            running=_flag(fields, base + 4),
            grid=_flag(fields, base + 5),
            cooling=_flag(fields, base + 6),
            automatic=_flag(fields, base + 8),
            firmware=fields[base + 9],
            remote=_flag(fields, 21, 2) if full else None,
            minutes_since_refuel=_number(fields, 20, 4) * 10 if full else None,
        )

    @property
    def signals(self) -> tuple[bool | int | None, ...]:
        """O que dispara alerta ou libera comando."""
        return (
            self.load_on_grid,
            self.running,
            self.grid,
            self.cooling,
            self.automatic,
            self.remote,
            self.error_code,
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


def _clock(fields: tuple[str, ...], index: int) -> time | None:
    """Horário da agenda; fora do relógio vira None, para dar para ler e regravar por cima."""
    hour, minute = _number(fields, index, 2), _number(fields, index + 1, 2)
    return time(hour, minute) if hour < 24 and minute < 60 else None


@dataclass(frozen=True)
class GnSchedule:
    """Agenda da placa e o relógio que ela segue."""

    raw: tuple[str, ...]
    run_mask: int
    block_mask: int
    block_start: time | None
    run_start: time | None
    block_end: time | None
    run_end: time | None
    board_time: datetime | None

    @classmethod
    def parse(cls, text: str) -> GnSchedule:
        """Lê CONFIGPAGO&."""
        fields = _fields(text, "CONFIGPAGO&", 17)
        masks = _number(fields, 1, 3), _number(fields, 2, 3)
        if max(masks) > 255:
            raise GnFormatError(f"dias inválidos na agenda: {masks}")
        try:
            day, month, year = (_number(fields, i, 2) for i in (11, 12, 13))
            hour, minute = _number(fields, 15, 2), _number(fields, 16, 2)
            board_time = datetime(2000 + year, month, day, hour, minute)  # noqa: DTZ001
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
        """Qual das duas programações está ativa; com as duas, a que impede a partida."""
        if self.block_mask & _ENABLED:
            return ScheduleKind.BLOCK
        if self.run_mask & _ENABLED:
            return ScheduleKind.RUN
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
        start, end = {
            ScheduleKind.RUN: (self.run_start, self.run_end),
            ScheduleKind.BLOCK: (self.block_start, self.block_end),
        }.get(self.kind, (None, None))
        return None if start is None or end is None else (start, end)

    def with_program(
        self, kind: ScheduleKind, days: list[str], start: time | None, end: time | None
    ) -> GnSchedule:
        """Agenda com só esta programação ativa; os dados da outra ficam guardados."""
        off = replace(
            self, run_mask=self.run_mask & ~_ENABLED, block_mask=self.block_mask & ~_ENABLED
        )
        if kind is ScheduleKind.NONE:
            return off
        if start is not None and end is not None:  # a placa só guarda hora e minuto
            start, end = (t.replace(second=0, microsecond=0) for t in (start, end))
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
        return f"{self.run_mask:03d}{self.block_mask:03d}" + "".join(
            f"{t or time():%H%M}" for t in times
        )


def encode_clock(now: datetime) -> str:
    """Valor do RECEBERELO&: DDMMAA, dia da semana (domingo = 01) e HHMM."""
    return f"{now:%d%m%y}{now.isoweekday() % 7 + 1:02d}{now:%H%M}"


def encode_timer(code: int, value: int) -> str:
    """Pedido GMxx&VVVVV, só dentro da faixa que o app aceita."""
    timer = next((t for t in TIMERS + FULL_TIMERS if t.code == code), None)
    if timer is None or not timer.minimum <= value <= timer.maximum:
        raise ValueError(f"GM{code:02d} não aceita {value}")
    return f"GM{code:02d}&{value:05d}"
