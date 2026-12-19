"""Constantes da integração."""
from datetime import timedelta

DOMAIN = "gerador_gn"
DEFAULT_PORT = 1351
CONF_MODE = "modo"
MODE_HTTP = "http"  # placa responde HTTP sozinha (firmware com expansão Ethernet)
MODE_ESP = "esp8266"  # alternativa: firmware Wi-Fi, a integração faz o papel do ESP8266
SCAN_INTERVAL = timedelta(seconds=30)

# posição no status, código GMxx, nome, ícone
TIMERS = [
    (1, "retardo_partida", "Retardo de partida", "mdi:timer-sand"),
    (2, "motor_arranque", "Tempo do motor de arranque", "mdi:engine"),
    (3, "aquecimento", "Aquecimento", "mdi:fire"),
    (4, "numero_partidas", "Número de partidas", "mdi:counter"),
    (5, "retorno_rede", "Tempo de retorno da rede", "mdi:transmission-tower"),
    (6, "retardo_desligar", "Retardo para desligar", "mdi:timer-off-outline"),
    (7, "intervalo_testes", "Intervalo entre testes", "mdi:calendar-sync"),
    (8, "tempo_teste", "Tempo de teste", "mdi:timer-play-outline"),
    (9, "afogador", "Tempo do afogador", "mdi:valve"),
]

ERRORS = {
    0: "sem_erro",
    1: "verifique_gerador",
    2: "verifique_gerador",
    3: "alerta_oleo",
    4: "bateria_baixa",
    5: "temperatura",
}
