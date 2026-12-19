"""Cliente da placa GN com firmware Wi-Fi, ligada a um conversor serial-Ethernet.

A placa espera um ESP8266 com firmware AT do outro lado da serial (19200 8N1). Ela manda
AT+CIPMUX, AT+CIPSTA? e AT+CIPSERVER na partida, recebe os pedidos como
"+IPD,<link>,<tamanho>:<dados>" e responde com AT+CIPSEND=<link>,<tamanho> seguido do corpo.

Este cliente fica conectado ao conversor (modo TCP Server, serial transparente), faz o papel
do ESP8266 e entrega os pedidos HTTP do app original (?SENHA*STATUS&, ?SENHA*GM0n&VVVVV).
"""
from __future__ import annotations

import asyncio
import logging
import re

_LOGGER = logging.getLogger(__name__)

TIMEOUT = 10
LINK = 0


class GnError(Exception):
    """Falha de comunicação com a placa."""


class GnAuthError(GnError):
    """A placa recusou a senha (ERRS&)."""


class GnBase:
    """Pedidos do app original; as subclasses dizem como chegam à placa."""

    def __init__(self, host: str, port: int, password: str) -> None:
        self.host = host
        self.port = port
        self.password = password

    async def _request(self, query: str) -> str:
        raise NotImplementedError

    async def close(self) -> None:
        """Nada a fechar por padrão."""

    async def status(self) -> list[str]:
        text = await self._request(f"{self.password}*STATUS&")
        if "STATUS&" not in text:
            raise GnError(f"resposta inesperada: {text[:80]!r}")
        fields = text[text.index("STATUS&") :].strip().split("*")
        if len(fields) < 22:
            raise GnError(f"status incompleto: {len(fields)} campos")
        return [f.strip() for f in fields]

    async def write_timer(self, code: int, value: int) -> None:
        if not 1 <= code <= 9 or not 1 <= value <= 250:
            raise ValueError("código 1..9 e valor 1..250")
        text = await self._request(f"{self.password}*GM0{code}&{value:05d}")
        if "GVOK&" not in text:
            raise GnError(f"a placa não confirmou a gravação: {text[:80]!r}")


def _check_auth(text: str) -> str:
    if "ERRS&" in text:
        raise GnAuthError("senha recusada pela placa")
    return text


class GnHttpClient(GnBase):
    """Placa que responde HTTP sozinha (firmware com expansão Ethernet): um pedido por conexão."""

    def __init__(self, host: str, port: int, password: str) -> None:
        super().__init__(host, port, password)
        self._lock = asyncio.Lock()

    async def _request(self, query: str) -> str:
        async with self._lock:
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(self.host, self.port), TIMEOUT
                )
            except (OSError, asyncio.TimeoutError) as err:
                raise GnError(f"sem conexão com {self.host}:{self.port}: {err!r}") from err
            try:
                writer.write(
                    f"GET /?{query} HTTP/1.1\r\nHost: {self.host}:{self.port}\r\n"
                    "Connection: close\r\n\r\n".encode()
                )
                await writer.drain()
                data = b""
                loop = asyncio.get_running_loop()
                end = loop.time() + TIMEOUT
                # a placa nem sempre fecha a conexão nem manda Content-Length:
                # lê até fechar, até o fim do status ou até o prazo
                while loop.time() < end:
                    try:
                        chunk = await asyncio.wait_for(reader.read(4096), end - loop.time())
                    except asyncio.TimeoutError:
                        break
                    if not chunk:
                        break
                    data += chunk
                    text = data.decode("latin-1")
                    if ("STATUS&" in text and text.count("*") >= 23) or "ERRS&" in text or "GVOK&" in text:
                        break
            except OSError as err:
                raise GnError(f"a placa não respondeu: {err!r}") from err
            finally:
                writer.close()
            if not data:
                raise GnError("a placa não respondeu")
            return _check_auth(data.decode("latin-1"))


class GnEspClient(GnBase):
    """Alternativa: placa com firmware Wi-Fi; a integração faz o papel do ESP8266."""

    def __init__(self, host: str, port: int, password: str) -> None:
        super().__init__(host, port, password)
        self._ip = host.encode()
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._task: asyncio.Task | None = None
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
        return self._writer is not None and not self._writer.is_closing()

    async def _connect(self) -> None:
        self._reader, self._writer = await asyncio.wait_for(
            asyncio.open_connection(self.host, self.port), TIMEOUT
        )
        self._buf, self._sending, self._body = b"", None, b""
        self._task = asyncio.get_running_loop().create_task(self._read_loop())
        # a placa pode estar parada esperando o OK do ESP8266; um OK solto destrava
        await self._send(b"\r\nOK\r\n")
        # o conversor pode entregar na conexão nova o que a placa mandou antes
        # (o "Clear buffer" do USR vem desligado): espera e descarta esse resto
        await asyncio.sleep(1.5)
        self._buf, self._sending, self._body = b"", None, b""
        _LOGGER.debug("conectado a %s:%s", self.host, self.port)

    async def close(self) -> None:
        task, self._task = self._task, None
        if task:
            task.cancel()
        await self._drop()

    async def _drop(self) -> None:
        writer, self._writer = self._writer, None
        self._reader = None
        if writer:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass
        if self._reply and not self._reply.done():
            self._reply.set_exception(GnError("conexão com o conversor caiu"))

    async def _send(self, data: bytes) -> None:
        if not self.connected:
            raise GnError("sem conexão com o conversor")
        async with self._write_lock:
            self._writer.write(data)
            await self._writer.drain()

    # ------------------------------------------------------- lado da placa
    async def _read_loop(self) -> None:
        try:
            while True:
                data = await self._reader.read(4096)
                if not data:
                    raise GnError("o conversor fechou a conexão")
                self._buf += data
                await self._process()
        except asyncio.CancelledError:
            raise
        except (OSError, GnError) as err:
            _LOGGER.debug("leitura parou: %s", err)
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
            self._sending, self._body = int(m.group(2)), b""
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
    async def _request(self, query: str) -> str:
        async with self._lock:
            if not self.connected:
                try:
                    await self._connect()
                except (OSError, asyncio.TimeoutError, GnError) as err:
                    await self.close()
                    raise GnError(f"sem conexão com {self.host}:{self.port}: {err!r}") from err
            req = (
                f"GET /?{query} HTTP/1.1\r\nHost: {self.host}:{self.port}\r\n\r\n"
            ).encode()
            loop = asyncio.get_running_loop()
            self._reply = loop.create_future()
            self._closed.clear()
            try:
                await self._send(b"%d,CONNECT\r\n" % LINK)
                await self._send(b"\r\n+IPD,%d,%d:" % (LINK, len(req)) + req)
                body = await asyncio.wait_for(self._reply, TIMEOUT)
            except (asyncio.TimeoutError, OSError) as err:
                await self.close()
                raise GnError(f"a placa não respondeu: {err!r}") from err
            finally:
                self._reply = None
            # a placa fecha o link sozinha logo depois; espera para não atropelar
            try:
                await asyncio.wait_for(self._closed.wait(), 2)
            except asyncio.TimeoutError:
                await self._send(b"%d,CLOSED\r\n" % LINK)
            return _check_auth(body.decode("latin-1"))


CLIENTS = {"http": GnHttpClient, "esp8266": GnEspClient}
