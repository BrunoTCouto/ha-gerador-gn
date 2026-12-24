import asyncio
from contextlib import asynccontextmanager

import pytest
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.gerador_gn import coordinator
from custom_components.gerador_gn.const import CONF_CONTROL, CONF_MODE, DOMAIN, MODE_HTTP

from .board import PASSWORD, Board


@pytest.fixture(autouse=True)
def _setup(enable_custom_integrations, socket_enabled, monkeypatch):
    monkeypatch.setattr(coordinator, "AUTOMATIC_DELAY", 0)


@asynccontextmanager
async def serve(board):
    server = await asyncio.start_server(board.handle, "127.0.0.1", 0)
    board.port = server.sockets[0].getsockname()[1]
    try:
        yield
    finally:
        server.close()
        server.close_clients()
        await server.wait_closed()
        await asyncio.sleep(0.05)  # deixa os atendentes terminarem


@pytest.fixture
async def board():
    board = Board()
    async with serve(board):
        yield board


@pytest.fixture
def make_entry(hass, board):
    async def make(control=True, options=None, **data):
        entry = MockConfigEntry(
            domain=DOMAIN,
            unique_id="127.0.0.1:1351",
            data={
                CONF_HOST: "127.0.0.1",
                CONF_PORT: board.port,
                CONF_PASSWORD: PASSWORD,
                CONF_MODE: MODE_HTTP,
                **data,
            },
            options={CONF_CONTROL: control, **(options or {})},
        )
        entry.add_to_hass(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        return entry

    return make
