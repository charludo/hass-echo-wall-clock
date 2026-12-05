"""BlueZ, simulated: what `Bluez` and `open_link` would do, against a `World`
the tests control."""

from __future__ import annotations

import asyncio
import importlib
from collections.abc import Callable
from functools import partial

import standin

ADAPTER = "/org/bluez/hci0"
ADAPTER_ADDRESS = "00:1A:7D:DA:71:01"
ADDRESS = "F8:54:B8:00:00:01"


def module(name: str):
    return importlib.import_module(f"custom_components.echo_wall_clock.{name}")


async def until(check, timeout=3.0):
    end = asyncio.get_running_loop().time() + timeout
    while not check():
        assert asyncio.get_running_loop().time() < end, "timed out"
        await asyncio.sleep(0.02)


class World:
    """Adapters, clocks and links, as the integration sees them through BlueZ."""

    def __init__(self) -> None:
        bluez = module("bluetooth.bluez")
        self.error = bluez.BluezError
        self.adapters = [bluez.Adapter(ADAPTER, ADAPTER_ADDRESS, "hci0", True)]
        self.known = [bluez.Candidate(ADDRESS, "EchoWallClk0BE", ADAPTER, True, False)]
        self.in_pairing_mode: list = []
        self.connected: dict[str, bool] = {}
        self.watchers: dict[str, list[Callable[[bool], None]]] = {}
        self.restart_watchers: list[Callable[[], None]] = []
        self.pair_watchers: list[Callable[[bool], None]] = []

        self.power_watchers: list[Callable[[bool], None]] = []
        self.clocks: dict = {}
        self.links: list[tuple] = []
        self.paired: list[str] = []
        self.profile = False
        self.register_failures = 0
        self.register_error = bluez.BluezError
        self.refuse_bluez = False
        self.registrations = 0
        self.clock_adapter = ADAPTER
        self.open_failures = 0
        self.open_errno = 0
        self.fail_pairing = False
        self.bluez: FakeBluez

    def candidate(self, address: str, name: str = "EchoWallClk", paired: bool = False):
        return module("bluetooth.bluez").Candidate(address, name, ADAPTER, paired, False)

    def clock(self, address: str = ADDRESS):
        from fakeclock import FakeClock

        return self.clocks.setdefault(address, FakeClock())

    def link_up(self, address: str = ADDRESS) -> None:
        self.connected[address] = True
        for callback in self.watchers.get(address, []):
            callback(True)

    def drop_links(self, address: str = ADDRESS) -> None:
        for linked, link, _ in self.links:
            if linked == address:
                link.drop()

    def report_disconnected(self, address: str = ADDRESS) -> None:
        self.connected[address] = False
        for callback in self.watchers.get(address, []):
            callback(False)

    def link_down(self, address: str = ADDRESS) -> None:
        self.drop_links(address)
        self.report_disconnected(address)

    def set_paired(self, paired: bool) -> None:
        self.known[0].paired = paired
        for callback in list(self.pair_watchers):
            callback(paired)

    def set_powered(self, powered: bool) -> None:
        self.adapters[0].powered = powered
        for callback in list(self.power_watchers):
            callback(powered)

    def restart_bluetoothd(self) -> None:
        self.profile = False
        for callback in list(self.restart_watchers):
            callback()

    async def go_idle(self) -> None:
        await self.links[-1][2]()


class FakeBluez:
    def __init__(self, world: World) -> None:
        self.world = world
        self.closed = False

    async def connect(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True

    async def adapters(self):
        if self.world.refuse_bluez:
            raise module("bluetooth.bluez").BluezAccessDenied("GetManagedObjects: AccessDenied")
        return list(self.world.adapters)

    async def adapter_path(self, address):
        for adapter in self.world.adapters:
            if adapter.address == address:
                return adapter.path
        raise module("bluetooth.bluez").AdapterMissing(f"no adapter {address}")

    async def clocks(self):
        return list(self.world.known)

    async def discover(self, adapter, seconds):
        return [c for c in self.world.in_pairing_mode if c.adapter == adapter]

    async def pair(self, adapter, address):
        if self.world.fail_pairing:
            raise self.world.error("pairing failed")
        self.world.paired.append(address)

    async def is_paired(self, adapter, address):
        return any(
            c.address == address and c.adapter == adapter and c.paired for c in self.world.known
        )

    def watch_paired(self, adapter, address, callback):
        self.world.pair_watchers.append(callback)
        return lambda: self.world.pair_watchers.remove(callback)

    async def is_powered(self, adapter):
        return next(a.powered for a in self.world.adapters if a.path == adapter)

    def watch_powered(self, adapter, callback):
        self.world.power_watchers.append(callback)
        return lambda: self.world.power_watchers.remove(callback)

    async def is_connected(self, adapter, address):
        return self.world.connected.get(address, False) and adapter == self.world.clock_adapter

    def watch_connected(self, adapter, address, callback):
        self.world.watchers.setdefault(address, []).append(callback)
        return lambda: self.world.watchers[address].remove(callback)

    def watch_restarts(self, callback):
        self.world.restart_watchers.append(callback)
        return lambda: self.world.restart_watchers.remove(callback)

    async def register_profile(self):
        if self.world.register_failures:
            self.world.register_failures -= 1
            raise self.world.register_error("ProfileManager1 not ready")
        await asyncio.sleep(0)
        self.world.registrations += 1
        self.world.profile = True

    async def unregister_profile(self):
        self.world.profile = False


def install(monkeypatch) -> World:
    standin.share_core("custom_components.echo_wall_clock")
    world = World()
    fake = world.bluez = FakeBluez(world)
    for name in ("hub", "config_flow"):
        monkeypatch.setattr(module(name), "Bluez", lambda: fake)
        monkeypatch.setattr(module(name), "sockets_supported", lambda: True)
    monkeypatch.setattr(module("hub"), "REGISTER_RETRY", 0.05)

    async def open_link(address, local, on_idle=None):
        if world.open_errno:
            raise module("bluetooth.rfcomm").SocketsBlocked(world.open_errno, "blocked")
        if not world.connected.get(address):
            raise ConnectionRefusedError("not linked")
        if world.open_failures:
            world.open_failures -= 1
            raise ConnectionResetError("reset while setting up encryption")
        link = world.clock(address).link()
        world.links.append((address, link, on_idle))
        return link

    coordinator = module("coordinator")
    monkeypatch.setattr(coordinator, "open_link", open_link)
    monkeypatch.setattr(coordinator, "SESSION_PAUSE", 0.05)
    monkeypatch.setattr(coordinator, "RECONNECT_DELAY", 0.05)
    monkeypatch.setattr(coordinator, "RESTART_CHECKS", (0.05, 0.15))
    monkeypatch.setattr(
        coordinator,
        "WallClock",
        partial(module("core.session").WallClock, settle=0, discover_timeout=0.3),
    )
    return world


async def add_entry(hass, options=None, *, loaded=True, address=ADDRESS, title="EchoWallClk0BE"):
    from homeassistant.config_entries import ConfigEntry, ConfigEntryState

    entry = ConfigEntry(
        version=1,
        minor_version=1,
        domain="echo_wall_clock",
        title=title,
        data={"address": address, "adapter": ADAPTER_ADDRESS},
        options=options or {},
        source="user",
        unique_id=address,
        discovery_keys={},
        subentries_data=None,
    )
    await hass.config_entries.async_add(entry)
    await hass.async_block_till_done()
    if loaded:
        assert entry.state is ConfigEntryState.LOADED
    return entry


async def connect(hass, world):
    world.link_up()
    clock = world.clock()
    await until(lambda: "Notifications/ClearIndicator" in clock.names())
    await hass.async_block_till_done()
    return clock


def events(hass, name):
    seen = []
    hass.bus.async_listen(f"echo_wall_clock_{name}", lambda e: seen.append(e.data))
    return seen
