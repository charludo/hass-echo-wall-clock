"""BlueZ, simulated: what `Bluez` and `open_link` would do, against a `World`
the tests control."""

from __future__ import annotations

import asyncio
import importlib
from collections.abc import Callable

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
        self.clocks: dict = {}
        self.links: list[tuple] = []
        self.paired: list[str] = []
        self.profile = False
        self.register_failures = 0
        self.registrations = 0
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

    def link_down(self, address: str = ADDRESS) -> None:
        self.connected[address] = False
        for link in self.clock(address).links:
            link.drop()
        for callback in self.watchers.get(address, []):
            callback(False)

    def restart_bluetoothd(self) -> None:
        self.profile = False
        for callback in list(self.restart_watchers):
            callback()

    async def go_idle(self) -> None:
        _, on_idle = self.links[-1]
        await on_idle()


class FakeBluez:
    def __init__(self, world: World) -> None:
        self.world = world
        self.closed = False

    async def connect(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True

    async def adapters(self):
        return list(self.world.adapters)

    async def adapter_path(self, address):
        for adapter in self.world.adapters:
            if adapter.address == address:
                return adapter.path
        raise self.world.error(f"no adapter {address}")

    async def clocks(self):
        return list(self.world.known)

    async def discover(self, adapter, seconds):
        return [c for c in self.world.in_pairing_mode if c.adapter == adapter]

    async def pair(self, adapter, address):
        if self.world.fail_pairing:
            raise self.world.error("pairing failed")
        self.world.paired.append(address)

    async def is_connected(self, adapter, address):
        return self.world.connected.get(address, False)

    def watch_connected(self, adapter, address, callback):
        self.world.watchers.setdefault(address, []).append(callback)
        return lambda: self.world.watchers[address].remove(callback)

    def watch_restarts(self, callback):
        self.world.restart_watchers.append(callback)
        return lambda: self.world.restart_watchers.remove(callback)

    async def register_profile(self):
        if self.world.register_failures:
            self.world.register_failures -= 1
            raise self.world.error("ProfileManager1 not ready")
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
    return world
