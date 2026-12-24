import asyncio
import time

import pytest

from custom_components.gerador_gn import api
from custom_components.gerador_gn.api import GnHttpClient
from custom_components.gerador_gn.esp import GnEspClient
from custom_components.gerador_gn.models import Command, GnAuthError, GnError, GnNoReplyError

from .board import PASSWORD, EspBoard
from .conftest import serve


async def test_does_not_wait_for_the_board_to_close(board):
    start = time.monotonic()
    await GnHttpClient("127.0.0.1", board.port, PASSWORD).status()
    assert time.monotonic() - start < 1


async def test_one_connection_at_a_time(board):
    client = GnHttpClient("127.0.0.1", board.port, PASSWORD)
    await asyncio.gather(*(client.status() for _ in range(5)))
    assert board.max_open == 1


async def test_wrong_password(board):
    with pytest.raises(GnAuthError):
        await GnHttpClient("127.0.0.1", board.port, "12345678").status()


async def test_silence_after_command_is_reported_and_not_repeated(board, monkeypatch):
    monkeypatch.setattr(api, "TIMEOUT", 0.2)
    board.silent.add("LIGARGERA")
    with pytest.raises(GnNoReplyError):
        await GnHttpClient("127.0.0.1", board.port, PASSWORD).command(Command.START)
    assert board.commands == ["LIGARGERA&"]


async def test_nobody_listening():
    server = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    server.close()
    await server.wait_closed()
    with pytest.raises(GnError):
        await GnHttpClient("127.0.0.1", port, PASSWORD).status()


async def test_endless_reply_is_cut():
    async def flood(reader, writer):
        try:
            while True:
                writer.write(b"x" * 1024)
                await writer.drain()
        except ConnectionError:
            writer.close()

    server = await asyncio.start_server(flood, "127.0.0.1", 0)
    with pytest.raises(GnError, match="grande"):
        await GnHttpClient("127.0.0.1", server.sockets[0].getsockname()[1], PASSWORD).status()
    server.close()


async def test_esp_reads_and_writes():
    board = EspBoard()
    async with serve(board):
        client = GnEspClient("127.0.0.1", board.port, PASSWORD)
        assert (await client.status()).firmware == "gl2001-38"
        await client.write_timer(1, 20)
        await client.close()
    assert board.requests == ["STATUS&", "GM01&00020"]


async def test_esp_refuses_absurd_size():
    board = EspBoard(bad_size=True)
    async with serve(board):
        client = GnEspClient("127.0.0.1", board.port, PASSWORD)
        with pytest.raises(GnNoReplyError):
            await client.status()
        await client.close()
