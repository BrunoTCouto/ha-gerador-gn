import asyncio
import time

import pytest

from custom_components.gerador_gn import api
from custom_components.gerador_gn.api import GnHttpClient
from custom_components.gerador_gn.esp import GnEspClient
from custom_components.gerador_gn.models import (
    Command,
    GnAuthError,
    GnError,
    GnFormatError,
    GnUnconfirmedError,
)

from .board import PASSWORD, STATUS_FULL, EspBoard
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
    with pytest.raises(GnUnconfirmedError):
        await GnHttpClient("127.0.0.1", board.port, PASSWORD).command(Command.START)
    assert board.commands == ["LIGARGERA&"]


async def test_garbled_confirmation_is_not_a_success(board):
    board.mute.add("LIGARGERA")
    with pytest.raises(GnUnconfirmedError):
        await GnHttpClient("127.0.0.1", board.port, PASSWORD).command(Command.START)


async def test_silence_on_a_reading_is_a_plain_failure(board, monkeypatch):
    monkeypatch.setattr(api, "TIMEOUT", 0.2)
    board.silent.add("STATUSPAGO")
    with pytest.raises(GnError) as err:
        await GnHttpClient("127.0.0.1", board.port, PASSWORD).status()
    assert not isinstance(err.value, GnUnconfirmedError)


async def test_reply_shorter_than_announced_is_an_error(monkeypatch):
    monkeypatch.setattr(api, "TIMEOUT", 0.2)

    async def short(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        body = "*".join(STATUS_FULL.split("*")[:23]) + "*"
        writer.write(f"HTTP/1.0 200 OK\r\nContent-Length: 122\r\n\r\n\r\n{body}".encode())
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(short, "127.0.0.1", 0)
    client = GnHttpClient("127.0.0.1", server.sockets[0].getsockname()[1], PASSWORD)
    with pytest.raises(GnFormatError):
        await client.status()
    with pytest.raises(GnUnconfirmedError):
        await client.command(Command.START)
    server.close()


@pytest.mark.parametrize("extra", [-4, 0, 3])
async def test_confirmation_counts_whatever_the_announced_size(monkeypatch, extra):
    monkeypatch.setattr(api, "TIMEOUT", 0.2)
    text = "CMOK&"

    async def answer(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        body = f"\r\n{text}\r\n\r\n"
        size = len(body) + extra
        writer.write(f"HTTP/1.0 200 OK\r\nContent-Length: {size}\r\n\r\n{body}".encode())
        await writer.drain()
        await reader.read()
        writer.close()

    server = await asyncio.start_server(answer, "127.0.0.1", 0)
    client = GnHttpClient("127.0.0.1", server.sockets[0].getsockname()[1], PASSWORD)
    await client.command(Command.START)
    text = "ERRS&"
    with pytest.raises(GnAuthError):
        await client.status()
    server.close()


async def test_close_waits_for_the_request_in_progress(board, monkeypatch):
    monkeypatch.setattr(api, "TIMEOUT", 0.3)
    board.silent.add("STATUSPAGO")
    client = GnHttpClient("127.0.0.1", board.port, PASSWORD)
    reading = asyncio.create_task(client.status())
    await asyncio.sleep(0.05)
    await client.close()
    assert reading.done()
    await asyncio.gather(reading, return_exceptions=True)


async def test_closed_client_refuses_requests(board):
    client = GnHttpClient("127.0.0.1", board.port, PASSWORD)
    await client.close()
    with pytest.raises(GnError, match="encerrado"):
        await client.status()
    assert board.requests == []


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


async def test_esp_close_during_connect_leaves_nothing_open():
    board = EspBoard()
    async with serve(board):
        client = GnEspClient("127.0.0.1", board.port, PASSWORD)
        reading = asyncio.create_task(client.status())
        await asyncio.sleep(0.05)
        await client.close()
        await asyncio.gather(reading, return_exceptions=True)
        assert not client.connected
        with pytest.raises(GnError, match="encerrado"):
            await client.status()
        assert board.connections == 1


async def test_esp_tells_its_address(monkeypatch):
    client = GnEspClient("192.0.2.7", 1, PASSWORD)
    sent = []
    monkeypatch.setattr(client, "_send", lambda data: asyncio.sleep(0, sent.append(data)))
    await client._command(b"AT+CIPSTA?")
    assert b'ip:"192.0.2.7"' in sent[0]


async def test_esp_refuses_absurd_size():
    board = EspBoard(bad_size=True)
    async with serve(board):
        client = GnEspClient("127.0.0.1", board.port, PASSWORD)
        with pytest.raises(GnError):
            await client.status()
        await client.close()
