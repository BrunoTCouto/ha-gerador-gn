"""Escolhe o cliente pelo modo configurado."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT

from .api import GnClient, GnHttpClient
from .const import CONF_MODE, MODE_ESP, MODE_HTTP
from .esp import GnEspClient

CLIENTS: dict[str, type[GnClient]] = {MODE_HTTP: GnHttpClient, MODE_ESP: GnEspClient}


def create_client(data: Mapping[str, Any]) -> GnClient:
    """Cria o cliente a partir dos dados da entrada."""
    return CLIENTS[data.get(CONF_MODE, MODE_HTTP)](
        data[CONF_HOST], data[CONF_PORT], data[CONF_PASSWORD]
    )
