"""Placas simuladas: respostas copiadas da placa real em 2026-12-24."""

import asyncio
import re

STATUS_FULL = (
    "STATUSPAGO&*020*003*005*004*030*030*007*010*008*132*000*00000*001*000*001*000*000*001*"
    "Es2020-44*0000*00*000*000*000*001*"
)
STATUS_BASIC = (
    "STATUS&*015*003*005*004*030*030*007*010*008*000*000*131*000*00002*001*000*001*000*000*001*"
    "gl2001-38*000*"
)
SCHEDULE = "CONFIGPAGO&*000*000*00*00*00*00*00*00*00*00*24*12*26*05*12*31*"
PASSWORD = "00000000"


class Board:
    """Placa com firmware HTTP."""

    def __init__(self):
        self.fields = STATUS_FULL.split("*")
        self.schedule = SCHEDULE
        self.password = PASSWORD
        self.requests = []
        self.silent = set()  # chegam e ficam sem resposta nem efeito
        self.mute = set()  # executados, mas a confirmação se perde
        self.garbled = []  # próximas leituras de status, no lugar da verdadeira
        self.ignored = set()  # comandos confirmados que não mudam nada
        self.effects = {
            "LIGARGERA": {"running": "001", "remote": "01"},
            "DESLIGARGERA": {"running": "000", "remote": "01"},
            "CARGAREDE": {"load": "001", "remote": "01"},
            "CARGAGERADOR": {"load": "000", "remote": "01"},
            "MODOMANUAL": {"automatic": "000", "remote": "00"},
            "MODOAUTOMA": {"automatic": "001"},
            "RESETFAL": {"error": "000"},
            "RESETTAN": {"fuel": "0000"},
        }
        self.first_command = asyncio.Event()
        self.open = 0
        self.max_open = 0
        self.port = 0

    def set(self, **values):
        index = {"battery": 10, "error": 11, "load": 13, "running": 14, "grid": 15}
        index |= {"cooling": 16, "automatic": 18, "fuel": 20, "remote": 21}
        for name, value in values.items():
            self.fields[index[name]] = str(value)

    @property
    def commands(self):
        reads = ("STATUSPAGO", "PROGRAMARELO")
        return [r for r in self.requests if not r.startswith(reads)]

    def status_with(self, index, value):
        return "*".join([*self.fields[:index], value, *self.fields[index + 1 :]])

    def _effect(self, name, value):
        self.set(**self.effects.get(name, {}))
        if name == "RECEBEPROG":
            parts = [value[:3], value[3:6], *re.findall("..", value[6:])]
            self.schedule = "CONFIGPAGO&*" + "*".join([*parts, *SCHEDULE.split("*")[11:]])

    def reply(self, path):
        password, _, query = path.removeprefix("/?").partition("*")
        self.requests.append(query)
        name, _, value = query.partition("&")
        if password != self.password:
            return "ERRS&"
        if name in self.silent:
            return None
        if name == "STATUSPAGO" and self.garbled:
            return self.garbled.pop(0)
        if name == "STATUSPAGO":
            return "*".join(self.fields)
        if name == "PROGRAMARELO":
            return self.schedule
        if name not in self.ignored:
            self._effect(name, value)
        self.first_command.set()
        if name in self.mute:
            return "CM?K&"
        return "GVOK&" if name.startswith("GM") else "CMOK&"

    async def handle(self, reader, writer):
        self.open += 1
        self.max_open = max(self.max_open, self.open)
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            body = self.reply(head.split(b" ")[1].decode())
            if body is not None:
                payload = f"\r\n{body}\r\n\r\n"
                # a placa real conta 4 bytes a menos e não fecha a conexão
                writer.write(
                    f"HTTP/1.0 200 OK\r\nConnection: close\r\nContent-Length: {len(payload) - 4}"
                    f"\r\nContent-Type: text/html\r\n\r\n{payload}".encode()
                )
                await writer.drain()
            await reader.read()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            self.open -= 1
            writer.close()


class EspBoard:
    """Placa com firmware Wi-Fi: fala AT com quem estiver no lugar do ESP8266."""

    def __init__(self, bad_size=False):
        self.port = 0
        self.connections = 0
        self.answers = b""
        self.requests = []
        self.bad_size = bad_size

    async def handle(self, reader, writer):
        self.connections += 1
        # resto de um pedido antigo que o conversor entrega na conexão nova
        writer.write(b"AT+CIPSEND=0,151\r\nHTTP/1.0 200")
        try:
            while head := await reader.readuntil(b"\r\n\r\n"):
                self.answers += head
                if not (match := re.search(rb"\+IPD,0,\d+:GET /\?\d+\*(\S+) ", head)):
                    continue
                query = match[1].decode()
                self.requests.append(query)
                body = f"\r\n{STATUS_BASIC if query == 'STATUS&' else 'GVOK&'}\r\n\r\n".encode()
                size = 999999 if self.bad_size else len(body) - 2
                writer.write(b"AT+CIPSEND=0,%d\r\n" % size + body)
                await writer.drain()
                await asyncio.sleep(0.05)
                writer.write(b"AT+CIPCLOSE=0\r\n")
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()
