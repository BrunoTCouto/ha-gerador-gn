import asyncio
import json
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import probatio as vol
import pytest
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_USER,
    ConfigEntryState,
    OperationNotAllowed,
)
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.gerador_gn import (
    api,
    binary_sensor,
    button,
    config_flow,
    const,
    coordinator,
    sensor,
)
from custom_components.gerador_gn.const import CONF_CONTROL, CONF_MODE, DOMAIN, MODE_ESP, MODE_HTTP
from custom_components.gerador_gn.diagnostics import async_get_config_entry_diagnostics

from .board import PASSWORD, EspBoard
from .conftest import serve

ROOT = Path(const.__file__).parent


def entity(hass, platform, key):
    return er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"127.0.0.1:1351_{key}")


def state(hass, platform, key):
    return hass.states.get(entity(hass, platform, key)).state


async def press(hass, key):
    await hass.services.async_call(
        "button", "press", {"entity_id": entity(hass, "button", key)}, blocking=True
    )


async def tick(hass, seconds=11):
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=seconds))
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_unique_ids_of_the_previous_version_are_kept(hass, make_entry):
    await make_entry(control=False)
    for key in ("ligado", "rede_externa", "carga_na_rede", "resfriamento", "modo_automatico"):
        assert entity(hass, "binary_sensor", key)
    for key in ("bateria", "horimetro", "erro", "alimentacao", "firmware", "retardo_partida"):
        assert entity(hass, "sensor", key)
    assert entity(hass, "number", "afogador_ajuste")


async def test_no_command_buttons_until_allowed(hass, make_entry, board):
    entry = await make_entry(control=False)
    assert entity(hass, "button", "ligar") is None
    with pytest.raises(ServiceValidationError):
        await entry.runtime_data.status.async_command(button.Command.START)
    assert board.commands == []


async def test_corrupted_reading_does_not_look_like_an_outage(hass, make_entry, board):
    await make_entry()
    board.set(grid="00")  # um byte perdido de "001"
    await tick(hass)
    assert state(hass, "binary_sensor", "rede_externa") == "unavailable"
    board.set(grid="001")
    await tick(hass, 25)
    assert state(hass, "binary_sensor", "rede_externa") == "on"


@pytest.mark.parametrize("garbage", ["000", "00", "0?1"])
async def test_one_bad_reading_is_read_again(hass, make_entry, board, garbage):
    await make_entry()
    board.garbled = [board.status_with(15, garbage)]
    await tick(hass)
    assert board.garbled == []
    assert state(hass, "binary_sensor", "rede_externa") == "on"


async def test_one_flipped_error_code_is_not_a_fault(hass, make_entry, board):
    await make_entry()
    board.garbled = [board.status_with(11, "001")]
    await tick(hass)
    assert state(hass, "binary_sensor", "falha") == "off"


async def test_outage_is_reported_even_without_the_second_reading(hass, make_entry, board):
    await make_entry()
    board.garbled = [board.status_with(15, "000"), "lixo"]
    await tick(hass)
    assert state(hass, "binary_sensor", "rede_externa") == "off"


async def test_real_outage_shows_in_the_same_reading(hass, make_entry, board):
    await make_entry()
    board.set(grid="000")
    await tick(hass)
    assert state(hass, "binary_sensor", "rede_externa") == "off"


async def test_start_and_stop(hass, make_entry, board):
    await make_entry()
    await press(hass, "ligar")
    await tick(hass)
    assert state(hass, "binary_sensor", "ligado") == "on"
    assert state(hass, "binary_sensor", "modo_remoto") == "on"
    await press(hass, "desligar")
    assert board.commands == ["LIGARGERA&", "DESLIGARGERA&"]


@pytest.mark.parametrize(
    ("key", "board_state", "reason"),
    [
        ("ligar", {"automatic": "000"}, "needs_automatic"),
        ("ligar", {"cooling": "001"}, "cooling"),
        ("ligar", {"running": "001"}, "already_running"),
        ("desligar", {}, "not_running"),
        ("desligar", {"running": "001", "load": "000"}, "load_on_generator"),
        ("desligar", {"running": "001", "cooling": "001"}, "cooling"),
        ("passar_carga_para_gerador", {}, "not_running"),
        ("passar_carga_para_rede", {"automatic": "000"}, "needs_automatic"),
        ("limpar_falha", {}, "no_fault"),
        ("voltar_ao_automatico", {"remote": "01", "running": "001"}, "stop_before_automatic"),
        ("voltar_ao_automatico", {"remote": "01", "load": "000"}, "stop_before_automatic"),
        ("voltar_ao_automatico", {"remote": "01", "cooling": "001"}, "stop_before_automatic"),
    ],
)
async def test_guards_use_a_fresh_reading(hass, make_entry, board, key, board_state, reason):
    await make_entry()
    board.set(**board_state)  # mudou depois da última leitura do Home Assistant
    with pytest.raises(ServiceValidationError) as err:
        await press(hass, key)
    assert err.value.translation_key == reason
    assert board.commands == []


async def test_second_tap_is_refused_not_queued(hass, make_entry, board):
    await make_entry()
    board.ignored.add("LIGARGERA")  # durante a partida o status ainda diz desligado
    results = await asyncio.gather(
        press(hass, "ligar"), press(hass, "ligar"), return_exceptions=True
    )
    assert board.commands == ["LIGARGERA&"]
    assert [r.translation_key for r in results if r] == ["busy"]


async def test_start_is_not_queued_behind_the_return_to_automatic(hass, make_entry, board):
    await make_entry()
    board.set(remote="01")
    results = await asyncio.gather(
        press(hass, "voltar_ao_automatico"), press(hass, "ligar"), return_exceptions=True
    )
    assert board.commands == ["MODOMANUAL&", "MODOAUTOMA&"]
    assert [r.translation_key for r in results if r] == ["busy"]


async def test_message_tells_whether_the_command_left(hass, make_entry, board, monkeypatch):
    monkeypatch.setattr(api, "TIMEOUT", 0.2)
    await make_entry()
    board.mute.add("LIGARGERA")
    with pytest.raises(HomeAssistantError) as err:
        await press(hass, "ligar")
    assert err.value.translation_key == "unconfirmed"
    board.silent.add("STATUSPAGO")
    with pytest.raises(HomeAssistantError) as err:
        await press(hass, "desligar")
    assert err.value.translation_key == "communication"
    assert board.commands == ["LIGARGERA&"]


async def test_load_goes_to_the_grid_even_without_grid(hass, make_entry, board):
    """Sem isso não haveria como desligar o gerador durante a falta de energia."""
    await make_entry()
    board.set(running="001", load="000", grid="000")
    await press(hass, "passar_carga_para_rede")
    await press(hass, "desligar")
    assert board.commands == ["CARGAREDE&", "DESLIGARGERA&"]


async def test_return_to_automatic_from_remote(hass, make_entry, board):
    await make_entry()
    board.set(remote="01")
    await press(hass, "voltar_ao_automatico")
    assert board.commands == ["MODOMANUAL&", "MODOAUTOMA&"]
    await press(hass, "voltar_ao_automatico")  # já está no automático
    assert len(board.commands) == 2


async def test_return_to_automatic_from_manual(hass, make_entry, board):
    await make_entry()
    board.set(automatic="000")
    await press(hass, "voltar_ao_automatico")
    assert board.commands == ["MODOAUTOMA&"]


@pytest.mark.parametrize("lost", ["MODOMANUAL", "MODOAUTOMA"])
async def test_lost_confirmation_does_not_leave_the_board_in_manual(hass, make_entry, board, lost):
    await make_entry()
    board.set(remote="01")
    board.mute.add(lost)
    await press(hass, "voltar_ao_automatico")
    assert (board.fields[18], board.fields[21]) == ("001", "00")


async def test_cancelled_script_does_not_leave_the_board_in_manual(
    hass, make_entry, board, monkeypatch
):
    monkeypatch.setattr(coordinator, "AUTOMATIC_DELAY", 0.05)
    await make_entry()
    board.set(remote="01")
    caller = asyncio.create_task(press(hass, "voltar_ao_automatico"))
    await board.first_command.wait()
    caller.cancel()
    await asyncio.gather(caller, return_exceptions=True)
    await hass.async_block_till_done()
    assert board.commands == ["MODOMANUAL&", "MODOAUTOMA&"]


async def test_home_assistant_stop_waits_for_the_return(hass, make_entry, board, monkeypatch):
    monkeypatch.setattr(coordinator, "AUTOMATIC_DELAY", 0.3)
    await make_entry()
    board.set(remote="01")
    caller = asyncio.create_task(press(hass, "voltar_ao_automatico"))
    await board.first_command.wait()
    await hass.async_stop(force=True)
    await asyncio.gather(caller, return_exceptions=True)
    assert board.commands == ["MODOMANUAL&", "MODOAUTOMA&"]


async def test_start_cancelled_before_leaving_does_not_leave(hass, make_entry, board):
    entry = await make_entry()
    hold = asyncio.Event()
    client = entry.runtime_data.client
    read = client.status

    async def slow():
        await hold.wait()
        return await read()

    with patch.object(client, "status", slow):
        caller = asyncio.create_task(press(hass, "ligar"))
        await asyncio.sleep(0.05)
        caller.cancel()
        hold.set()
        await asyncio.gather(caller, return_exceptions=True)
        await hass.async_block_till_done()
    assert board.commands == []


@asynccontextmanager
async def start_in_flight(hass, entry):
    """Aperta "ligar" e cancela com o pedido já no ar; a resposta só chega na saída."""
    client = entry.runtime_data.client
    exchange, sent, answer = client._exchange, asyncio.Event(), asyncio.Event()

    async def slow(request):
        text = await exchange(request)
        if "LIGARGERA" in request:
            sent.set()
            await answer.wait()
        return text

    client._exchange = slow
    await entry.runtime_data.status.async_request_refresh()  # a próxima releitura fica para depois
    caller = asyncio.create_task(press(hass, "ligar"))
    await sent.wait()
    caller.cancel()
    try:
        yield
    finally:
        answer.set()
        await asyncio.gather(caller, return_exceptions=True)


async def test_cancelled_in_flight_does_not_allow_a_second_start(hass, make_entry, board, caplog):
    entry = await make_entry()
    board.ignored.add("LIGARGERA")  # durante a partida o status ainda diz desligado
    board.mute.add("LIGARGERA")
    async with start_in_flight(hass, entry):
        second = asyncio.create_task(press(hass, "ligar"))
        await asyncio.wait({second}, timeout=1)
    with pytest.raises(ServiceValidationError) as err:
        await second
    assert err.value.translation_key == "busy"
    await hass.async_block_till_done()
    assert board.commands == ["LIGARGERA&"]
    assert "Comando ao gerador terminou com erro" in caplog.text  # ninguém mais veria


async def test_reload_waits_for_the_request_in_flight(hass, make_entry, board):
    entry = await make_entry()
    async with start_in_flight(hass, entry):
        reload = asyncio.create_task(hass.config_entries.async_reload(entry.entry_id))
        await asyncio.sleep(0.05)
        early = reload.done()
    assert not early
    assert await reload
    assert board.commands == ["LIGARGERA&"]
    assert board.max_open == 1


async def test_running_engine_never_gets_a_second_manual(hass, make_entry, board):
    await make_entry()
    board.set(remote="01")
    board.effects["MODOMANUAL"] = {"running": "001"}
    with pytest.raises(HomeAssistantError):
        await press(hass, "voltar_ao_automatico")
    assert board.commands == ["MODOMANUAL&"]


@pytest.mark.parametrize("engine", ["000", "001"])
@pytest.mark.parametrize("remote", ["00", "01"])
async def test_board_slow_to_enter_manual(hass, make_entry, board, remote, engine):
    """O manual aparece uma leitura depois, com o remoto já baixado ou o motor ligando no meio."""
    await make_entry()
    board.set(remote="01")
    board.effects["MODOMANUAL"] = {"remote": remote, "running": engine}
    reply, reads = board.reply, 0

    def slow(path):
        nonlocal reads
        answer = reply(path)
        if "STATUSPAGO" in path and board.commands == ["MODOMANUAL&"]:
            reads += 1
            if reads == 1:
                board.set(automatic="000", remote="00")
                board.effects["MODOMANUAL"] = {"automatic": "000", "remote": "00"}
        return answer

    board.reply = slow
    await press(hass, "voltar_ao_automatico")
    assert (board.fields[18], board.fields[21]) == ("001", "00")
    assert board.commands[-1] == "MODOAUTOMA&"


@pytest.mark.parametrize("readings", [1, 5])
async def test_remote_flag_slow_to_clear(hass, make_entry, board, readings):
    await make_entry()
    board.set(remote="01")
    board.effects["MODOMANUAL"] = {"automatic": "000"}
    reply, left = board.reply, readings

    def slow(path):
        nonlocal left
        answer = reply(path)
        if "STATUSPAGO" in path and "MODOAUTOMA&" in board.commands:
            left -= 1
            if left == 0:
                board.set(remote="00")
        return answer

    board.reply = slow
    await press(hass, "voltar_ao_automatico")
    # visto o manual uma vez, nunca volta para ele
    assert board.commands == ["MODOMANUAL&", "MODOAUTOMA&"]


async def test_unload_waits_for_the_command(hass, make_entry, board, monkeypatch):
    monkeypatch.setattr(coordinator, "AUTOMATIC_DELAY", 0.05)
    entry = await make_entry()
    board.set(remote="01")
    caller = asyncio.create_task(press(hass, "voltar_ao_automatico"))
    await board.first_command.wait()
    await hass.config_entries.async_unload(entry.entry_id)
    assert board.commands == ["MODOMANUAL&", "MODOAUTOMA&"]
    seen = len(board.requests)
    await asyncio.gather(caller, return_exceptions=True)
    await asyncio.sleep(0.1)
    assert len(board.requests) == seen


async def test_stuck_in_manual_is_loud(hass, make_entry, board):
    await make_entry()
    board.set(remote="01")
    board.ignored.add("MODOAUTOMA")
    with pytest.raises(HomeAssistantError) as err:
        await press(hass, "voltar_ao_automatico")
    assert err.value.translation_key == "automatic_not_confirmed"
    assert board.commands == ["MODOMANUAL&"] + ["MODOAUTOMA&"] * 7


async def test_board_that_ignores_manual_ends_in_automatic_side(hass, make_entry, board):
    await make_entry()
    board.set(remote="01")
    board.ignored.add("MODOMANUAL")
    with pytest.raises(HomeAssistantError):
        await press(hass, "voltar_ao_automatico")
    # as últimas tentativas não mandam mais MODOMANUAL
    assert board.commands == ["MODOMANUAL&"] * 5


async def test_every_command_needs_control(hass, make_entry, board):
    status = (await make_entry(control=False)).runtime_data.status
    board.set(remote="01")
    for call in (status.async_return_to_automatic, status.async_write_clock):
        with pytest.raises(ServiceValidationError) as err:
            await call()
        assert err.value.translation_key == "control_disabled"
    assert board.commands == []


async def test_clock(hass, make_entry, board, freezer):
    freezer.move_to("2026-12-27T15:40:20+00:00")
    await hass.config.async_set_time_zone("America/Sao_Paulo")
    board.schedule = board.schedule.replace("24*12*26*05*12*31", "27*12*26*01*12*45")
    await make_entry()
    assert state(hass, "sensor", "desvio_relogio") == "5"  # adiantada
    await press(hass, "acertar_relogio")
    assert board.commands == ["RECEBERELO&271226011240"]


async def test_number_writes_to_the_board(hass, make_entry, board):
    entry = await make_entry(control=False)
    number_id = entity(hass, "number", "afogador_ajuste")
    er.async_get(hass).async_update_entity(number_id, disabled_by=None)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(number_id).state == "8"
    await hass.services.async_call(
        "number", "set_value", {"entity_id": number_id, "value": 12}, blocking=True
    )
    assert board.commands == ["GM09&00012"]


async def test_schedule_that_fails_at_start_is_retried_soon(hass, make_entry, board):
    good, board.schedule = board.schedule, "CONFIGPAGO&*0"
    entry = await make_entry()
    assert state(hass, "sensor", "programacao") == "unavailable"
    schedule = entry.runtime_data.schedule
    assert schedule.update_interval == const.SCHEDULE_RETRY
    board.schedule = good
    await tick(hass, 65)
    assert state(hass, "sensor", "programacao") == "nenhuma"


async def test_firmware_without_schedule_is_not_insisted_on(hass, make_entry, board):
    board.schedule = "CONFIGPAGO&*0"
    schedule = (await make_entry()).runtime_data.schedule
    for _ in range(coordinator.SCHEDULE_RETRIES):
        await schedule.async_refresh()
    assert schedule.update_interval == const.SCHEDULE_INTERVAL


async def test_esp_mode_only_reads(hass, make_entry):
    esp = EspBoard()
    async with serve(esp):
        entry = await make_entry(**{CONF_MODE: MODE_ESP, CONF_PORT: esp.port})
        assert entry.state is ConfigEntryState.LOADED
        assert state(hass, "sensor", "firmware") == "gl2001-38"
        assert entity(hass, "button", "ligar") is None
        assert entity(hass, "sensor", "programacao") is None
        assert set(esp.requests) == {"STATUS&"}
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_program(hass, make_entry, board):
    entry = await make_entry()
    call = {
        "config_entry_id": entry.entry_id,
        "tipo": "partida",
        "dias": ["seg", "qua"],
        "inicio": "18:00",
        "fim": "21:00",
    }
    await hass.services.async_call(DOMAIN, "definir_programacao", call, blocking=True)
    assert board.commands == ["RECEBEPROG&0210000000180000002100"]
    program = hass.states.get(entity(hass, "sensor", "programacao"))
    assert program.state == "partida"
    assert program.attributes["dias"] == ["seg", "qua"]
    assert (program.attributes["inicio"], program.attributes["fim"]) == ("18:00", "21:00")

    board.ignored.add("RECEBEPROG")
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            DOMAIN, "definir_programacao", {**call, "tipo": "bloqueio"}, blocking=True
        )
    assert err.value.translation_key == "program_not_confirmed"


async def test_program_needs_control(hass, make_entry, board):
    entry = await make_entry(control=False)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "definir_programacao",
            {"config_entry_id": entry.entry_id, "tipo": "nenhuma"},
            blocking=True,
        )
    assert board.commands == []


async def test_fuel_estimate(hass, make_entry, board):
    board.set(fuel="0030")  # 300 min a 10 L/h num tanque de 100 L
    await make_entry(options={"capacidade_tanque": 100, "consumo_hora": 10})
    assert state(hass, "sensor", "combustivel_estimado") == "50"


async def test_rejected_password_keeps_reading(hass, make_entry, board):
    await make_entry()
    board.password = "11111111"
    await tick(hass)
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == [SOURCE_REAUTH]
    before = len(board.requests)
    await tick(hass, 25)
    assert len(board.requests) > before

    # errar uma vez não fecha a tela
    result = await hass.config_entries.flow.async_configure(
        flows[0]["flow_id"], {CONF_PASSWORD: "22222222"}
    )
    assert result["errors"] == {"base": "invalid_auth"}
    result = await hass.config_entries.flow.async_configure(
        flows[0]["flow_id"], {CONF_PASSWORD: "11111111"}
    )
    await hass.async_block_till_done()
    assert result["reason"] == "reauth_successful"
    assert state(hass, "binary_sensor", "rede_externa") == "on"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        (CONF_PASSWORD, "0000*LIG"),
        (CONF_PASSWORD, "00000\r\n0"),
        (CONF_PASSWORD, "0000000"),
        (CONF_HOST, "127.0.0.1\r\nX: y"),
        (CONF_HOST, "http://127.0.0.1"),
    ],
)
async def test_form_refuses_injection(hass, board, field, value):
    data = {CONF_HOST: "127.0.0.1", CONF_PORT: board.port, CONF_PASSWORD: PASSWORD}
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}, data={**data, CONF_MODE: MODE_HTTP, field: value}
    )
    assert result["type"] is FlowResultType.FORM
    assert field in result["errors"]
    assert board.requests == []


async def test_user_form_does_not_suggest_a_password(hass):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    key = next(key for key in result["data_schema"].schema if key == CONF_PASSWORD)
    assert key.default is vol.UNDEFINED
    assert key.description is None


async def test_user_flow(hass, board):
    data = {CONF_HOST: "127.0.0.1", CONF_PORT: board.port, CONF_MODE: MODE_HTTP}
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}, data={**data, CONF_PASSWORD: "99999999"}
    )
    assert result["errors"] == {"base": "invalid_auth"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**data, CONF_PASSWORD: PASSWORD}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_PORT] == board.port
    await hass.async_block_till_done()


async def test_reconfigure_tests_before_saving(hass, make_entry, board):
    entry = await make_entry()
    result = await entry.start_reconfigure_flow(hass)
    assert PASSWORD not in str(result["data_schema"].schema)
    data = {CONF_HOST: "127.0.0.1", CONF_PORT: board.port, CONF_MODE: MODE_HTTP}
    states = []
    original = config_flow._try_connection

    async def spy(new):
        states.append(entry.state)
        return await original(new)

    with patch.object(config_flow, "_try_connection", spy):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {**data, CONF_PASSWORD: "99999999"}
        )
        # reenvia na hora, com a carga antiga ainda voltando
        again = await hass.config_entries.flow.async_configure(result["flow_id"], data)
    await hass.async_block_till_done()
    assert result["errors"] == {"base": "invalid_auth"}
    assert again["reason"] == "reconfigure_successful"
    assert entry.data[CONF_PASSWORD] == PASSWORD  # em branco mantém a atual
    assert states == [ConfigEntryState.NOT_LOADED] * 2  # nunca dois clientes na placa
    assert entry.state is ConfigEntryState.LOADED


@pytest.mark.parametrize("password", [PASSWORD, "99999999"])
async def test_closing_the_form_does_not_stop_the_readings(
    hass, make_entry, board, monkeypatch, password
):
    monkeypatch.setattr(api, "TIMEOUT", 0.3)
    entry = await make_entry()
    board.silent.add("STATUSPAGO")
    result = await entry.start_reconfigure_flow(hass)
    reading = asyncio.create_task(entry.runtime_data.status.async_refresh())
    await asyncio.sleep(0.05)
    data = {CONF_HOST: "127.0.0.1", CONF_PORT: board.port, CONF_MODE: MODE_HTTP}
    form = asyncio.create_task(
        hass.config_entries.flow.async_configure(
            result["flow_id"], {**data, CONF_PASSWORD: password}
        )
    )
    await asyncio.sleep(0.05)
    assert entry.state is ConfigEntryState.UNLOAD_IN_PROGRESS
    form.cancel()
    board.silent.clear()
    await asyncio.gather(form, reading, return_exceptions=True)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert state(hass, "binary_sensor", "rede_externa") == "on"


async def test_entry_that_cannot_be_unloaded_is_explained(hass, make_entry, board):
    entry = await make_entry()
    result = await entry.start_reconfigure_flow(hass)
    with patch.object(hass.config_entries, "async_unload", side_effect=OperationNotAllowed):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_HOST: "127.0.0.1", CONF_PORT: board.port, CONF_MODE: MODE_HTTP},
        )
    assert result["errors"] == {"base": "entry_busy"}


async def test_failed_reconfigure_goes_back_to_the_old_data(hass, make_entry, board):
    entry = await make_entry()
    result = await entry.start_reconfigure_flow(hass)
    data = {CONF_HOST: "127.0.0.1", CONF_PORT: board.port, CONF_MODE: MODE_HTTP}
    await hass.config_entries.flow.async_configure(
        result["flow_id"], {**data, CONF_PASSWORD: "99999999"}
    )
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data[CONF_PASSWORD] == PASSWORD


async def test_reconfigure_refuses_the_address_of_another_entry(hass, make_entry, board):
    entry = await make_entry()
    MockConfigEntry(domain=DOMAIN, data={**entry.data, CONF_HOST: "192.0.2.1"}).add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_HOST: "192.0.2.1", CONF_PORT: board.port, CONF_MODE: MODE_HTTP},
    )
    assert result["errors"] == {"base": "address_in_use"}
    assert entry.state is ConfigEntryState.LOADED


async def test_options_create_the_buttons(hass, make_entry):
    entry = await make_entry(control=False)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(result["flow_id"], {CONF_CONTROL: True})
    await hass.async_block_till_done()
    assert entity(hass, "button", "ligar")
    result = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(result["flow_id"], {CONF_CONTROL: False})
    await hass.async_block_till_done()
    assert entity(hass, "button", "ligar") is None


async def test_diagnostics_has_no_secret(hass, make_entry):
    entry = await make_entry()
    dump = json.dumps(await async_get_config_entry_diagnostics(hass, entry))
    assert "127.0.0.1" not in dump
    assert PASSWORD not in dump


async def test_unload(hass, make_entry):
    entry = await make_entry()
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


def _keys(value, prefix=""):
    if not isinstance(value, dict):
        return {prefix}
    return set().union(*(_keys(v, f"{prefix}.{k}") for k, v in value.items()), set())


def test_translations_are_complete():
    en, pt = (json.loads((ROOT / f"translations/{n}.json").read_text()) for n in ("en", "pt-BR"))
    assert _keys(en) == _keys(pt)
    timers = [t.key for t in const.TIMERS + const.FULL_TIMERS]
    sensors = [*sensor.SENSORS, *sensor.FULL_SENSORS, *sensor.SCHEDULE_SENSORS]
    assert {d.key for d in sensors} | {"combustivel_estimado", *timers} == set(
        en["entity"]["sensor"]
    )
    assert {d.key for d in binary_sensor.BINARIES} == set(en["entity"]["binary_sensor"])
    assert {d.key for d in button.BUTTONS} == set(en["entity"]["button"])
    assert {f"{key}_ajuste" for key in timers} == set(en["entity"]["number"])
