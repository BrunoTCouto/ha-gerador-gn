import json
from datetime import timedelta
from pathlib import Path

import pytest
from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.gerador_gn import binary_sensor, button, const, coordinator, sensor
from custom_components.gerador_gn.const import CONF_CONTROL, CONF_MODE, DOMAIN, MODE_HTTP
from custom_components.gerador_gn.diagnostics import async_get_config_entry_diagnostics

from .board import PASSWORD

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
    board.set(grid="0\xff1")
    await tick(hass)
    assert state(hass, "binary_sensor", "rede_externa") == "unavailable"
    board.set(grid="001")
    await tick(hass, 25)
    assert state(hass, "binary_sensor", "rede_externa") == "on"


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
    ],
)
async def test_guards_use_a_fresh_reading(hass, make_entry, board, key, board_state, reason):
    await make_entry()
    board.set(**board_state)  # mudou depois da última leitura do Home Assistant
    with pytest.raises(ServiceValidationError) as err:
        await press(hass, key)
    assert err.value.translation_key == reason
    assert board.commands == []


async def test_second_tap_is_refused(hass, make_entry, board):
    entry = await make_entry()
    status = entry.runtime_data.status
    async with status._exclusive():
        with pytest.raises(ServiceValidationError) as err:
            await press(hass, "ligar")
    assert err.value.translation_key == "busy"
    assert board.commands == []


async def test_return_to_automatic_from_remote(hass, make_entry, board):
    await make_entry()
    board.set(remote="01")
    await press(hass, "voltar_ao_automatico")
    assert board.commands == ["MODOMANUAL&", "MODOAUTOMA&"]
    await press(hass, "voltar_ao_automatico")  # já está no automático
    assert len(board.commands) == 2


async def test_stuck_in_manual_is_loud(hass, make_entry, board):
    await make_entry()
    board.set(remote="01")
    board.ignored.add("MODOAUTOMA")
    with pytest.raises(HomeAssistantError) as err:
        await press(hass, "voltar_ao_automatico")
    assert err.value.translation_key == "automatic_not_confirmed"
    assert board.commands.count("MODOAUTOMA&") == coordinator.AUTOMATIC_ATTEMPTS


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
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**data, CONF_PASSWORD: "99999999"}
    )
    await hass.async_block_till_done()
    assert result["errors"] == {"base": "invalid_auth"}
    assert entry.state is ConfigEntryState.LOADED  # voltou com os dados antigos
    result = await hass.config_entries.flow.async_configure(result["flow_id"], data)
    await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_PASSWORD] == PASSWORD  # em branco mantém a atual
    assert board.max_open == 1


async def test_options_create_the_buttons(hass, make_entry):
    entry = await make_entry(control=False)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(result["flow_id"], {CONF_CONTROL: True})
    await hass.async_block_till_done()
    assert entity(hass, "button", "ligar")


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
    assert {d.key for d in sensors} | {"combustivel_estimado"} == set(en["entity"]["sensor"])
    assert {d.key for d in binary_sensor.BINARIES} == set(en["entity"]["binary_sensor"])
    assert {d.key for d in button.BUTTONS} == set(en["entity"]["button"])
    assert {f"{key}_ajuste" for key in timers} == set(en["entity"]["number"])
