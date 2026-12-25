import asyncio
import json
import os
import shutil
import struct
from pathlib import Path

import pytest
from aiohttp import web
from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL
from homeassistant.setup import async_setup_component

from custom_components.gerador_gn import card
from custom_components.gerador_gn.const import DOMAIN

CARD = Path(card.__file__).parent / "www" / card.CARD
MAC_CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def chrome():
    names = ("google-chrome", "google-chrome-stable", "chromium", MAC_CHROME)
    return next((path for name in names if (path := shutil.which(name))), None)


async def test_card_is_served_and_loaded_by_the_dashboard(hass, hass_client_no_auth):
    await async_setup_component(hass, "http", {})
    hass.config.components.add("frontend")
    urls = hass.data[DATA_EXTRA_MODULE_URL] = set()
    assert await async_setup_component(hass, DOMAIN, {})
    manifest = json.loads((CARD.parent.parent / "manifest.json").read_text())
    assert urls == {f"/gerador_gn/hold-button-card.js?v={manifest['version']}"}
    client = await hass_client_no_auth()
    response = await client.get(urls.pop())
    assert response.status == 200
    assert await response.text() == CARD.read_text()


async def test_integration_works_without_the_dashboard(hass):
    assert await async_setup_component(hass, DOMAIN, {})
    assert hass.services.has_service(DOMAIN, "definir_programacao")


@pytest.mark.timeout(70)
async def test_card_in_a_real_browser(tmp_path):
    if not (browser := chrome()):
        if os.environ.get("CI"):
            pytest.fail("a esteira precisa do Chrome")
        pytest.skip("sem Chrome nesta máquina")
    done = asyncio.get_running_loop().create_future()

    async def result(request):
        if not done.done():
            done.set_result(json.loads(await request.text()))
        return web.Response()

    async def page(request):
        return web.FileResponse(Path(__file__).parent / "card.html")

    async def script(request):
        return web.FileResponse(CARD)

    app = web.Application()
    app.router.add_get("/", page)
    app.router.add_get("/hold-button-card.js", script)
    app.router.add_post("/result", result)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    process = await asyncio.create_subprocess_exec(
        browser,
        "--headless=new",
        "--disable-gpu",
        "--no-first-run",
        "--disable-background-networking",
        f"--user-data-dir={tmp_path}",
        f"http://127.0.0.1:{port}/",
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        results = await asyncio.wait_for(done, 50)
    finally:
        process.terminate()
        await process.wait()
        await runner.cleanup()
    assert len(results) > 25
    assert [name for name, passed in results if not passed] == []


def test_icon_has_the_sizes_home_assistant_asks_for():
    for name, size in (("icon.png", 256), ("icon@2x.png", 512)):
        header = (CARD.parent.parent / "brand" / name).read_bytes()[:26]
        assert header[:8] == b"\x89PNG\r\n\x1a\n"
        assert struct.unpack(">II", header[16:24]) == (size, size)
        assert header[25] == 6  # com transparência
