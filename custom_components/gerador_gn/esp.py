"""Cliente da placa GN com firmware Wi-Fi, ligada a um conversor serial-Ethernet.

A placa espera um ESP8266 com firmware AT do outro lado da serial (19200 8N1). Ela manda
AT+CIPMUX, AT+CIPSTA? e AT+CIPSERVER na partida, recebe os pedidos como
"+IPD,<link>,<tamanho>:<dados>" e responde com AT+CIPSEND=<link>,<tamanho> seguido do corpo.

Este cliente fica conectado ao conversor (modo TCP Server, serial transparente), faz o papel
do ESP8266 e entrega à placa os pedidos HTTP do app.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re

from .api import MAX_REPLY, TIMEOUT, GnClient
from .models import GnError, GnNoReplyError

_LOGGER = logging.getLogger(__name__)

LINK = 0


class GnEspClient(GnClient):
    """Alternativa: placa com firmware Wi-Fi; a integração faz o papel do ESP8266."""

    def __init__(self, host: str, port: int, password: str) -> None:
        """Guarda os dados; a conexão abre no primeiro pedido."""
        super().__init__(host, port, password)
        self._ip = host.encode()
        self._writer: asyncio.StreamWriter | None = None
        self._task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self._write_lock = asyncio.Lock()
        self._buf = b""
        self._sending: int | None = None  # bytes que faltam do corpo de um CIPSEND
        self._body = b""
        self._reply: asyncio.Future[bytes] | None = None
        self._closed = asyncio.Event()

    # ---------------------------------------------------------------- conexão
    @property
    def connected(self) -> bool:
        """Há conexão aberta com o conversor."""
        return self._writer is not None and not self._writer.is_closing()

    async def _connect(self) -> None:
        reader, self._writer = await asyncio.wait_for(
            asyncio.open_connection(self.host, self.port), TIMEOUT
        )
        self._buf, self._sending, self._body = b"", None, b""
        self._task = asyncio.get_running_loop().create_task(self._read_loop(reader))
        # a placa pode estar parada esperando o OK do ESP8266; um OK solto destrava
        await self._send(b"\r\nOK\r\n")
        # o conversor pode entregar na conexão nova o que a placa mandou antes
        # (o "Clear buffer" do USR vem desligado): espera e descarta esse resto
        await asyncio.sleep(1.5)
        self._buf, self._sending, self._body = b"", None, b""
        _LOGGER.debug("conectado a %s:%s", self.host, self.port)

    async def close(self) -> None:
        """Para a leitura e solta a conexão."""
        task, self._task = self._task, None
        if task:
            task.cancel()
        await self._drop()

    async def _drop(self) -> None:
        writer, self._writer = self._writer, None
        if writer:
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()
        if self._reply and not self._reply.done():
            self._reply.set_exception(GnError("conexão com o conversor caiu"))

    async def _send(self, data: bytes) -> None:
        writer = self._writer
        if writer is None or writer.is_closing():
            raise GnError("sem conexão com o conversor")
        async with self._write_lock:
            writer.write(data)
            await writer.drain()

    # ------------------------------------------------------- lado da placa
    async def _read_loop(self, reader: asyncio.StreamReader) -> None:
        reason: object = "o conversor fechou a conexão"
        try:
            while data := await reader.read(4096):
                self._buf += data
                await self._process()
                if len(self._buf) > MAX_REPLY:
                    reason = "dados demais sem fim de linha"
                    break
        except (OSError, GnError) as err:
            reason = err
        _LOGGER.debug("leitura parou: %s", reason)
        await self._drop()

    async def _process(self) -> None:
        while True:
            if self._sending is not None:
                if not self._body:
                    # a placa manda uma linha em branco depois do comando e às vezes
                    # já emenda o corpo sem esperar o "> "
                    self._buf = self._buf.lstrip(b"\r\n")
                    if not self._buf:
                        return
                chunk, self._buf = self._buf[: self._sending], self._buf[self._sending :]
                self._body += chunk
                self._sending -= len(chunk)
                if self._sending > 0:
                    return
                self._sending = None
                body, self._body = self._body, b""
                await self._send(b"\r\nRecv %d bytes\r\n\r\nSEND OK\r\n" % len(body))
                if self._reply and not self._reply.done():
                    self._reply.set_result(body)
                continue
            if b"\r\n" not in self._buf:
                return
            line, self._buf = self._buf.split(b"\r\n", 1)
            line = line.strip()
            if line.startswith(b"AT"):
                await self._command(line)

    async def _command(self, line: bytes) -> None:
        _LOGGER.debug("placa: %s", line)
        if m := re.match(rb"AT\+CIPSEND=(\d+),(\d+)", line):
            size = int(m.group(2))
            if not 0 < size <= MAX_REPLY:
                raise GnError(f"tamanho de resposta inválido: {size}")
            self._sending, self._body = size, b""
            await self._send(b"\r\nOK\r\n> ")
        elif m := re.match(rb"AT\+CIPCLOSE=(\d+)", line):
            self._closed.set()
            await self._send(b"%s,CLOSED\r\n\r\nOK\r\n" % m.group(1))
        elif line.startswith(b"AT+CIPSTA?"):
            await self._send(b'+CIPSTA:ip:"%s"\r\n\r\nOK\r\n' % self._ip)
        elif line.startswith(b"AT+CIFSR"):
            await self._send(b'+CIFSR:STAIP,"%s"\r\n\r\nOK\r\n' % self._ip)
        elif line.startswith(b"AT+RST"):
            await self._send(b"\r\nOK\r\n\r\nready\r\n")
        elif line.startswith(b"AT+CWJAP"):
            await self._send(b"WIFI CONNECTED\r\nWIFI GOT IP\r\n\r\nOK\r\n")
        else:
            await self._send(b"\r\nOK\r\n")

    # ------------------------------------------------------ pedidos HTTP
    async def _exchange(self, request: str) -> str:
        async with self._lock:
            if not self.connected:
                try:
                    await self._connect()
                except (OSError, TimeoutError, GnError) as err:
                    await self.close()
                    raise GnError(f"sem conexão com {self.host}:{self.port}: {err!r}") from err
            req = (f"GET {request} HTTP/1.1\r\nHost: {self.host}:{self.port}\r\n\r\n").encode()
            loop = asyncio.get_running_loop()
            self._reply = loop.create_future()
            self._closed.clear()
            try:
                await self._send(b"%d,CONNECT\r\n" % LINK)
                await self._send(b"\r\n+IPD,%d,%d:" % (LINK, len(req)) + req)
                body = await asyncio.wait_for(self._reply, TIMEOUT)
            except (TimeoutError, OSError, GnError) as err:
                await self.close()
                raise GnNoReplyError(f"a placa não respondeu: {err!r}") from err
            finally:
                self._reply = None
            # a placa fecha o link sozinha logo depois; espera para não atropelar
            try:
                await asyncio.wait_for(self._closed.wait(), 2)
            except TimeoutError:
                # a resposta já chegou: se a conexão caiu agora, o próximo pedido reabre
                with contextlib.suppress(OSError, GnError):
                    await self._send(b"%d,CLOSED\r\n" % LINK)
            return body.decode("latin-1")
