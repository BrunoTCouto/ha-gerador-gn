"""Constantes da integração."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

DOMAIN = "gerador_gn"
DEFAULT_PORT = 1351
DEFAULT_PASSWORD = "00000000"  # noqa: S105 (senha de fábrica, está no manual da placa)

CONF_MODE = "modo"
MODE_HTTP = "http"  # placa responde HTTP sozinha (firmware com expansão Ethernet)
MODE_ESP = "esp8266"  # alternativa: firmware Wi-Fi, a integração faz o papel do ESP8266

CONF_CONTROL = "controle"
CONF_TANK = "capacidade_tanque"
CONF_CONSUMPTION = "consumo_hora"

SCAN_INTERVAL = timedelta(seconds=10)
SCHEDULE_INTERVAL = timedelta(minutes=30)
SCHEDULE_RETRY = timedelta(minutes=1)


@dataclass(frozen=True)
class Timer:
    """Tempo programável: código GMxx da placa, chave da entidade e faixa aceita pelo app."""

    code: int
    key: str
    minimum: int = 1
    maximum: int = 250


TIMERS = (
    Timer(1, "retardo_partida"),
    Timer(2, "motor_arranque"),
    Timer(3, "aquecimento"),
    Timer(4, "numero_partidas"),
    Timer(5, "retorno_rede"),
    Timer(6, "retardo_desligar"),
    Timer(7, "intervalo_testes"),
    Timer(8, "tempo_teste"),
    Timer(9, "afogador"),
)

# só existem no status completo
FULL_TIMERS = (
    Timer(10, "atraso_falta_energia", 0, 250),
    Timer(11, "ciclo_ligado", 0, 10),
    Timer(12, "ciclo_desligado", 1, 10),
)

UNKNOWN_ERROR = "desconhecido"
ERRORS = {
    0: "sem_erro",
    1: "verifique_gerador",
    2: "verifique_gerador",
    3: "alerta_oleo",
    4: "bateria_baixa",
    5: "temperatura",
    7: "nao_desligou",
}
