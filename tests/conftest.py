import sys
from pathlib import Path

import pytest
from homeassistant import block_async_io, loader
from homeassistant.bootstrap import async_load_base_functionality
from homeassistant.config_entries import ConfigEntries
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

ROOT = Path(__file__).resolve().parent.parent
PKG_DIR = ROOT / "custom_components" / "echo_wall_clock"

sys.path.insert(0, str(ROOT / "tests" / "core"))

# HA enables this in its own bootstrap, which these tests skip, and leaves out
# open(), listdir() and friends under pytest: exactly what an integration gets wrong.
block_async_io._IN_TESTS = False
block_async_io.enable()


@pytest.fixture
def no_blocking_calls_in_the_loop(caplog):
    yield
    blocking = [
        message
        for phase in ("setup", "call")
        for record in caplog.get_records(phase)
        if "Detected blocking call" in (message := record.getMessage())
        and "integration 'echo_wall_clock'" in message
    ]
    assert not blocking, blocking[0]


async def start_hass(config_dir: Path) -> HomeAssistant:
    custom = config_dir / "custom_components"
    custom.mkdir(exist_ok=True)
    (custom / "echo_wall_clock").symlink_to(PKG_DIR)
    hass = HomeAssistant(str(config_dir))
    hass.config.skip_pip = True
    await hass.config.async_set_time_zone("Europe/Berlin")
    loader.async_setup(hass)
    hass.config_entries = ConfigEntries(hass, {})
    await hass.config_entries.async_initialize()
    assert await async_load_base_functionality(hass)
    assert await async_setup_component(hass, "homeassistant", {})
    return hass


@pytest.fixture
async def hass(tmp_path, no_blocking_calls_in_the_loop):
    hass = await start_hass(tmp_path)
    yield hass
    await hass.async_stop(force=True)
    for name in [m for m in sys.modules if m.startswith("custom_components")]:
        del sys.modules[name]


@pytest.fixture
def world(hass, monkeypatch):
    from world import install

    return install(monkeypatch)
