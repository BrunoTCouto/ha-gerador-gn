"""Coordenador que lê o status da placa a cada 30 s."""
from __future__ import annotations

from dataclasses import dataclass
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import GnAuthError, GnBase, GnError
from .const import DOMAIN, ERRORS, SCAN_INTERVAL

_LOGGER = logging.getLogger(__name__)


def _int(value: str, default: int = 0) -> int:
    try:
        return int(value)
    except ValueError:
        return default


@dataclass
class GnStatus:
    raw: list[str]

    def timer(self, pos: int) -> int:
        return _int(self.raw[pos])

    @property
    def battery(self) -> float:
        return round(_int(self.raw[12]) / 10, 1)

    @property
    def error_code(self) -> int:
        return _int(self.raw[13], -1)

    @property
    def error(self) -> str:
        return ERRORS.get(self.error_code, "desconhecido")

    @property
    def hour_meter(self) -> int:
        return _int(self.raw[14])

    @property
    def load_on_grid(self) -> bool:
        return _int(self.raw[15]) == 1

    @property
    def running(self) -> bool:
        return _int(self.raw[16]) == 1

    @property
    def grid(self) -> bool:
        return _int(self.raw[17]) == 1

    @property
    def cooling(self) -> bool:
        return _int(self.raw[18]) == 1

    @property
    def automatic(self) -> bool:
        return _int(self.raw[20]) == 1

    @property
    def firmware(self) -> str:
        return self.raw[21]

    @property
    def phase(self) -> str:
        """Momento do ciclo da placa, deduzido das saídas do status."""
        if self.error_code != 0:
            return "alarme"
        if self.cooling:
            return "resfriando"
        if self.running:
            if not self.load_on_grid:
                # carga no gerador; se a rede já voltou, a placa está contando o retorno
                return "retorno_rede" if self.grid else "ligado"
            # gerador girando com a carga ainda na rede
            return "teste" if self.grid else "aquecendo"
        if not self.grid:
            return "partida" if self.automatic else "sem_rede_manual"
        return "espera"

    @property
    def supply(self) -> str:
        if self.load_on_grid and self.grid:
            return "rede"
        if not self.load_on_grid and self.running and not self.cooling:
            return "gerador"
        return "sem_alimentacao"


type GnConfigEntry = ConfigEntry[GnCoordinator]


class GnCoordinator(DataUpdateCoordinator[GnStatus]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: GnBase) -> None:
        super().__init__(
            hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=SCAN_INTERVAL
        )
        self.client = client

    async def _async_update_data(self) -> GnStatus:
        try:
            return GnStatus(await self.client.status())
        except GnAuthError as err:
            raise UpdateFailed("a placa recusou a senha; use Reconfigurar") from err
        except GnError as err:
            raise UpdateFailed(str(err)) from err
