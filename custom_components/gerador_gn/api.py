"""Cliente da placa GN: os pedidos do app original (GET /?SENHA*COMANDO&VALOR)."""

from __future__ import annotations

import asyncio
import contextlib
import re
from abc import ABC, abstractmethod
from datetime import datetime

from .models import (
    Command,
    GnAuthError,
    GnError,
    GnSchedule,
    GnStatus,
    GnTruncatedError,
    GnUnconfirmedError,
    encode_clock,
    encode_timer,
)

TIMEOUT = 10
MAX_REPLY = 8192  # a maior resposta conhecida tem menos de 300 bytes

_CONTENT_LENGTH = re.compile(rb"\r\ncontent-length:[ \t]*(\d{1,5})[ \t]*\r\n", re.IGNORECASE)


def _missing(data: bytes) -> int | None:
    """Quantos bytes faltam para o Content-Length; None se a resposta não informa."""
    head, separator, body = data.partition(b"\r\n\r\n")
    size = _CONTENT_LENGTH.search(head + b"\r\n") if separator else None
    return max(0, int(size[1]) - len(body)) if size else None


class GnClient(ABC):
    """Pedidos do app; as subclasses dizem como chegam à placa."""

    # status completo, agenda e comandos: só confirmados no firmware que responde HTTP
    full = False

    def __init__(self, host: str, port: int, password: str) -> None:
        """Guarda os dados da conexão."""
        self.host = host
        self.port = port
        self._password = password
        self._lock = asyncio.Lock()
        self._stopped = False

    @abstractmethod
    async def _exchange(self, request: str) -> str:
        """Entrega um pedido e devolve a resposta crua; quem chama já tem a vez."""

    async def _disconnect(self) -> None:  # noqa: B027 (só o modo ESP fica conectado)
        """Solta a conexão, se houver uma aberta."""

    async def close(self) -> None:
        """Encerra de vez: espera o pedido em andamento e recusa os próximos."""
        self._stopped = True
        async with self._lock:
            await self._disconnect()

    async def _request(self, query: str) -> str:
        async with self._lock:
            if self._stopped:
                raise GnError("cliente encerrado")
            try:
                text = await self._exchange(f"/?{self._password}*{query}")
            except GnTruncatedError as err:
                if "ERRS&" not in err.text:
                    raise
                text = err.text
        if "ERRS&" in text:
            raise GnAuthError("senha recusada pela placa")
        return text

    async def _read(self, query: str) -> str:
        try:
            return await self._request(query)
        except GnUnconfirmedError as err:
            raise GnError(str(err)) from err  # leitura não executa nada: é só falha

    async def _confirm(self, query: str, *accepted: str) -> None:
        try:
            text = await self._request(query)
        except GnTruncatedError as err:
            text = err.text  # a confirmação inteira vale, mesmo com o tamanho anunciado errado
        if not any(reply in text for reply in accepted):
            raise GnUnconfirmedError(f"a placa não confirmou {query.partition('&')[0]}")

    async def status(self) -> GnStatus:
        """Lê o status."""
        return GnStatus.parse(await self._read("STATUSPAGO&" if self.full else "STATUS&"))

    async def schedule(self) -> GnSchedule:
        """Lê a agenda e o relógio da placa."""
        return GnSchedule.parse(await self._read("PROGRAMARELO&"))

    async def command(self, command: Command) -> None:
        """Manda um comando uma única vez: repetir às cegas poderia dar partida em dobro."""
        await self._confirm(f"{command}&", "CMOK&")

    async def write_timer(self, code: int, value: int) -> None:
        """Grava um tempo programável."""
        await self._confirm(encode_timer(code, value), "GVOK&")

    async def write_schedule(self, schedule: GnSchedule) -> None:
        """Grava a agenda."""
        await self._confirm(f"RECEBEPROG&{schedule.encode()}", "CMOK&", "GVOK&", "CONFIGPAGO&")

    async def write_clock(self, now: datetime) -> None:
        """Acerta o relógio da placa."""
        await self._confirm(f"RECEBERELO&{encode_clock(now)}", "CMOK&", "GVOK&", "CONFIGPAGO&")


class GnHttpClient(GnClient):
    """Placa que responde HTTP sozinha (firmware com expansão Ethernet): um pedido por conexão."""

    full = True

    async def _exchange(self, request: str) -> str:
        try:
            async with asyncio.timeout(TIMEOUT):
                reader, writer = await asyncio.open_connection(self.host, self.port)
        except (OSError, TimeoutError) as err:
            raise GnError(f"sem conexão com {self.host}:{self.port}: {err!r}") from err
        try:
            writer.write(
                f"GET {request} HTTP/1.1\r\nHost: {self.host}:{self.port}\r\n"
                "Connection: close\r\n\r\n".encode()
            )
            data = await self._receive(reader, writer)
        except OSError as err:
            raise GnUnconfirmedError(f"a conexão caiu antes da resposta: {err!r}") from err
        finally:
            writer.close()
            with contextlib.suppress(OSError, TimeoutError):
                async with asyncio.timeout(1):
                    await writer.wait_closed()
        if not data:
            raise GnUnconfirmedError("a placa não respondeu")
        return data.decode("latin-1")

    @staticmethod
    async def _receive(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> bytes:
        """Lê até o Content-Length: a placa não fecha a conexão depois de responder."""
        data = b""
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(TIMEOUT):
                await writer.drain()
                while chunk := await reader.read(1024):
                    data += chunk
                    if len(data) > MAX_REPLY:
                        raise GnUnconfirmedError("resposta grande demais para ser da placa")
                    if _missing(data) == 0:
                        break
        if _missing(data):
            raise GnTruncatedError(data.decode("latin-1"))
        return data
