# Home Assistant's Bluetooth stack is LE only and the clock is Classic
# Bluetooth, hence BlueZ directly. After linking up, the clock looks for a
# Serial Port service record and gives up without one.
#
# No `from __future__ import annotations` here: dbus-fast reads the D-Bus
# signatures from the annotations of the service methods.

import asyncio
import contextlib
import logging
import os
import socket
from collections.abc import Callable
from dataclasses import dataclass

from dbus_fast import BusType, DBusError, Message, MessageType, Variant
from dbus_fast.aio import MessageBus
from dbus_fast.service import ServiceInterface, method

_LOGGER = logging.getLogger(__name__)

BLUEZ = "org.bluez"
GADGET_UUID = "6088d2b3-983a-4eed-9f94-5ad1256816b7"
SPP_UUID = "00001101-0000-1000-8000-00805f9b34fb"
NAME_PREFIX = "EchoWallClk"

PROFILE_PATH = "/io/github/charludo/echo_wall_clock/spp"
AGENT_PATH = "/io/github/charludo/echo_wall_clock/agent"


class BluezError(Exception):
    pass


class BluezAccessDenied(BluezError):
    pass


class ProfileTaken(BluezError):
    pass


class AdapterMissing(BluezError):
    pass


REFUSALS = {"org.freedesktop.DBus.Error.AccessDenied", "org.bluez.Error.NotPermitted"}
# BlueZ answers NotPermitted, not AlreadyExists, when another client holds the UUID.
TAKEN = "UUID already registered"


def sockets_supported() -> bool:
    return hasattr(socket, "AF_BLUETOOTH") and hasattr(socket, "BTPROTO_RFCOMM")


def device_path(adapter: str, address: str) -> str:
    return f"{adapter}/dev_{address.upper().replace(':', '_')}"


@dataclass
class Adapter:
    path: str
    address: str
    name: str
    powered: bool


@dataclass
class Candidate:
    address: str
    name: str
    adapter: str
    paired: bool
    connected: bool


class _Profile(ServiceInterface):
    # Exists only so BlueZ publishes the record the clock looks for. The clock
    # never connects to it; anything that does is hung up.

    def __init__(self) -> None:
        super().__init__("org.bluez.Profile1")

    @method()
    def Release(self):  # noqa: N802 - D-Bus names
        pass

    @method()
    def NewConnection(self, device: "o", fd: "h", properties: "a{sv}"):  # noqa: N802
        os.close(fd)

    @method()
    def RequestDisconnection(self, device: "o"):  # noqa: N802
        pass


class _Agent(ServiceInterface):
    # The clock has no display or buttons to confirm with, so the device being
    # paired is accepted as is. Any other device is turned away.

    def __init__(self, device: str) -> None:
        super().__init__("org.bluez.Agent1")
        self._device = device

    def _check(self, device: str) -> None:
        if device != self._device:
            raise DBusError("org.bluez.Error.Rejected", f"not the device being paired: {device}")

    @method()
    def Release(self):  # noqa: N802
        pass

    @method()
    def RequestPinCode(self, device: "o") -> "s":  # noqa: N802
        self._check(device)
        return "0000"

    @method()
    def DisplayPinCode(self, device: "o", pincode: "s"):  # noqa: N802
        self._check(device)

    @method()
    def RequestPasskey(self, device: "o") -> "u":  # noqa: N802
        self._check(device)
        return 0

    @method()
    def DisplayPasskey(self, device: "o", passkey: "u", entered: "q"):  # noqa: N802
        self._check(device)

    @method()
    def RequestConfirmation(self, device: "o", passkey: "u"):  # noqa: N802
        self._check(device)

    @method()
    def RequestAuthorization(self, device: "o"):  # noqa: N802
        self._check(device)

    @method()
    def AuthorizeService(self, device: "o", uuid: "s"):  # noqa: N802
        self._check(device)

    @method()
    def Cancel(self):  # noqa: N802
        pass


class Bluez:
    def __init__(self) -> None:
        self._bus: MessageBus | None = None
        self._profile_registered = False
        self._pending: set[asyncio.Task] = set()

    async def connect(self) -> None:
        try:
            self._bus = await MessageBus(bus_type=BusType.SYSTEM, negotiate_unix_fd=True).connect()
        except (OSError, ValueError) as err:
            raise BluezError(f"no system D-Bus: {err}") from err

    def close(self) -> None:
        for task in self._pending:
            task.cancel()
        if self._bus is not None:
            self._bus.disconnect()
            self._bus = None

    @property
    def bus(self) -> MessageBus:
        if self._bus is None:
            raise BluezError("not connected")
        return self._bus

    async def _call(
        self,
        path: str,
        interface: str,
        member: str,
        signature: str = "",
        body: list | None = None,
        destination: str = BLUEZ,
    ):
        reply = await self.bus.call(
            Message(
                destination=destination,
                path=path,
                interface=interface,
                member=member,
                signature=signature,
                body=body or [],
            )
        )
        if reply is None:
            raise BluezError(f"{member}: bus closed")
        if reply.message_type == MessageType.ERROR:
            detail = " ".join(map(str, reply.body))
            if TAKEN in detail:
                error = ProfileTaken
            elif reply.error_name in REFUSALS:
                error = BluezAccessDenied
            else:
                error = BluezError
            raise error(f"{member}: {reply.error_name}: {detail}")
        return reply.body

    async def _objects(self) -> dict[str, dict[str, dict[str, Variant]]]:
        (objects,) = await self._call(
            "/", "org.freedesktop.DBus.ObjectManager", "GetManagedObjects"
        )
        return objects

    async def _set(self, path: str, interface: str, name: str, value: Variant) -> None:
        await self._call(
            path, "org.freedesktop.DBus.Properties", "Set", "ssv", [interface, name, value]
        )

    async def _get(self, path: str, interface: str, name: str):
        (value,) = await self._call(
            path, "org.freedesktop.DBus.Properties", "Get", "ss", [interface, name]
        )
        return value.value

    def _in_background(self, coro) -> asyncio.Task:
        task = asyncio.ensure_future(coro)
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)
        return task

    async def adapters(self) -> list[Adapter]:
        found = []
        for path, interfaces in (await self._objects()).items():
            props = interfaces.get("org.bluez.Adapter1")
            if props is None:
                continue
            found.append(
                Adapter(
                    path=path,
                    address=props["Address"].value,
                    name=props.get("Alias", props.get("Name", Variant("s", path))).value,
                    powered=props.get("Powered", Variant("b", False)).value,
                )
            )
        return sorted(found, key=lambda a: a.path)

    async def adapter_path(self, address: str) -> str:
        for adapter in await self.adapters():
            if adapter.address.upper() == address.upper():
                return adapter.path
        raise AdapterMissing(f"no adapter {address}")

    async def clocks(self) -> list[Candidate]:
        found = []
        for interfaces in (await self._objects()).values():
            props = interfaces.get("org.bluez.Device1")
            if props is None:
                continue
            name = props.get("Name", props.get("Alias", Variant("s", ""))).value
            uuids = [u.lower() for u in props.get("UUIDs", Variant("as", [])).value]
            if GADGET_UUID not in uuids and not name.startswith(NAME_PREFIX):
                continue
            found.append(
                Candidate(
                    address=props["Address"].value,
                    name=name,
                    adapter=props["Adapter"].value,
                    paired=props.get("Paired", Variant("b", False)).value,
                    connected=props.get("Connected", Variant("b", False)).value,
                )
            )
        return sorted(found, key=lambda c: c.address)

    async def is_paired(self, adapter: str, address: str) -> bool:
        device = (await self._objects()).get(device_path(adapter, address), {})
        props = device.get("org.bluez.Device1", {})
        return props.get("Paired", Variant("b", False)).value

    async def discover(self, adapter: str, seconds: float) -> list[Candidate]:
        await self._call(
            adapter,
            "org.bluez.Adapter1",
            "SetDiscoveryFilter",
            "a{sv}",
            [{"Transport": Variant("s", "bredr")}],
        )
        await self._call(adapter, "org.bluez.Adapter1", "StartDiscovery")
        try:
            await asyncio.sleep(seconds)
        finally:
            with contextlib.suppress(BluezError):
                await self._call(adapter, "org.bluez.Adapter1", "StopDiscovery")
        return [c for c in await self.clocks() if c.adapter == adapter]

    async def pair(self, adapter: str, address: str) -> None:
        path = device_path(adapter, address)
        agent = _Agent(path)
        self.bus.export(AGENT_PATH, agent)
        try:
            await self._call(
                "/org/bluez",
                "org.bluez.AgentManager1",
                "RegisterAgent",
                "os",
                [AGENT_PATH, "NoInputNoOutput"],
            )
            try:
                if not await self._get(path, "org.bluez.Device1", "Paired"):
                    await self._call(path, "org.bluez.Device1", "Pair")
                await self._set(path, "org.bluez.Device1", "Trusted", Variant("b", True))
            finally:
                with contextlib.suppress(BluezError):
                    await self._call(
                        "/org/bluez",
                        "org.bluez.AgentManager1",
                        "UnregisterAgent",
                        "o",
                        [AGENT_PATH],
                    )
        finally:
            self.bus.unexport(AGENT_PATH, agent)

    async def remove(self, adapter: str, address: str) -> None:
        await self._call(
            adapter, "org.bluez.Adapter1", "RemoveDevice", "o", [device_path(adapter, address)]
        )

    async def is_powered(self, adapter: str) -> bool:
        return bool(await self._get(adapter, "org.bluez.Adapter1", "Powered"))

    async def is_connected(self, adapter: str, address: str) -> bool:
        try:
            return bool(
                await self._get(device_path(adapter, address), "org.bluez.Device1", "Connected")
            )
        except BluezError:
            return False

    def _watch(self, rule: str, handler: Callable[[Message], None]) -> Callable[[], None]:
        self.bus.add_message_handler(handler)
        adding = self._in_background(self._match("AddMatch", rule))

        def unsubscribe() -> None:
            adding.cancel()
            if self._bus is not None:
                self._bus.remove_message_handler(handler)
                self._in_background(self._match("RemoveMatch", rule))

        return unsubscribe

    async def _match(self, member: str, rule: str) -> None:
        try:
            await self._call(
                "/org/freedesktop/DBus",
                "org.freedesktop.DBus",
                member,
                "s",
                [rule],
                destination="org.freedesktop.DBus",
            )
        except (BluezError, OSError, EOFError) as err:
            _LOGGER.debug("%s: %s", member, err)

    def _watch_flag(
        self, path: str, interface: str, name: str, callback: Callable[[bool], None]
    ) -> Callable[[], None]:
        rule = (
            "type='signal',sender='org.bluez',interface='org.freedesktop.DBus.Properties',"
            f"member='PropertiesChanged',path='{path}'"
        )

        def handler(message: Message) -> None:
            if (
                message.message_type != MessageType.SIGNAL
                or message.path != path
                or message.member != "PropertiesChanged"
                or not message.body
                or message.body[0] != interface
            ):
                return
            changed = message.body[1]
            if name in changed:
                callback(bool(changed[name].value))

        return self._watch(rule, handler)

    def watch_connected(
        self, adapter: str, address: str, callback: Callable[[bool], None]
    ) -> Callable[[], None]:
        return self._watch_flag(
            device_path(adapter, address), "org.bluez.Device1", "Connected", callback
        )

    def watch_paired(
        self, adapter: str, address: str, callback: Callable[[bool], None]
    ) -> Callable[[], None]:
        return self._watch_flag(
            device_path(adapter, address), "org.bluez.Device1", "Paired", callback
        )

    def watch_powered(self, adapter: str, callback: Callable[[bool], None]) -> Callable[[], None]:
        return self._watch_flag(adapter, "org.bluez.Adapter1", "Powered", callback)

    def watch_restarts(self, callback: Callable[[], None]) -> Callable[[], None]:
        # A restarted bluetoothd has lost the SPP record and may have missed
        # state changes; the caller registers the record again and re-reads
        # whether the clock is connected.
        rule = (
            "type='signal',sender='org.freedesktop.DBus',interface='org.freedesktop.DBus',"
            f"member='NameOwnerChanged',arg0='{BLUEZ}'"
        )

        def handler(message: Message) -> None:
            if (
                message.message_type == MessageType.SIGNAL
                and message.member == "NameOwnerChanged"
                and len(message.body) == 3
                and message.body[0] == BLUEZ
                and message.body[2]
            ):
                callback()

        return self._watch(rule, handler)

    async def register_profile(self) -> None:
        profile = _Profile()
        with contextlib.suppress(ValueError):
            self.bus.unexport(PROFILE_PATH)
        self.bus.export(PROFILE_PATH, profile)
        await self._call(
            "/org/bluez",
            "org.bluez.ProfileManager1",
            "RegisterProfile",
            "osa{sv}",
            [
                PROFILE_PATH,
                SPP_UUID,
                {
                    "Name": Variant("s", "Serial Port"),
                    "Role": Variant("s", "server"),
                    "RequireAuthentication": Variant("b", True),
                    "RequireAuthorization": Variant("b", False),
                    "AutoConnect": Variant("b", False),
                },
            ],
        )
        self._profile_registered = True

    async def unregister_profile(self) -> None:
        if not self._profile_registered:
            return
        self._profile_registered = False
        with contextlib.suppress(BluezError):
            await self._call(
                "/org/bluez", "org.bluez.ProfileManager1", "UnregisterProfile", "o", [PROFILE_PATH]
            )
        with contextlib.suppress(ValueError):
            self.bus.unexport(PROFILE_PATH)
