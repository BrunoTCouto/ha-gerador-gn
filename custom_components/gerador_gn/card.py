"""Entrega ao painel o cartão de botão que só dispara depois de segurar."""

from __future__ import annotations

from pathlib import Path

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration

from .const import DOMAIN

CARD = "hold-button-card.js"
CARD_URL = f"/{DOMAIN}/{CARD}"


async def async_setup_card(hass: HomeAssistant) -> None:
    """Publica o arquivo e pede ao painel para carregá-lo em toda página."""
    if "frontend" not in hass.config.components:
        return
    path = Path(__file__).parent / "www" / CARD
    await hass.http.async_register_static_paths([StaticPathConfig(CARD_URL, str(path), True)])
    # a versão no endereço faz o app buscar o arquivo novo depois de atualizar
    integration = await async_get_integration(hass, DOMAIN)
    add_extra_js_url(hass, f"{CARD_URL}?v={integration.version}")
