import asyncio
import os
import socket

import pytest
from dbus_fast import DBusError, Message, MessageType, Variant
from dbus_fast.service import ServiceInterface

from echo_wall_clock.bluetooth import bluez

CLOCK = "F8:54:B8:9B:20:E6"
HCI0 = "/org/bluez/hci0"
HCI1 = "/org/bluez/hci1"


class FakeBus:
    def __init__(self):
        self.handlers = []
        self.exported = {}
        self.calls = []

    def add_message_handler(self, handler):
        self.handlers.append(handler)

    def remove_message_handler(self, handler):
        self.handlers.remove(handler)

    def export(self, path, interface):
        self.exported[path] = interface

    def unexport(self, path, interface=None):
        self.exported.pop(path, None)

    async def call(self, message):
        self.calls.append(message)
        return Message(message_type=MessageType.METHOD_RETURN, reply_serial=1)

    def deliver(self, message):
        for handler in list(self.handlers):
            handler(message)


@pytest.fixture
def client():
    client = bluez.Bluez()
    client._bus = FakeBus()
    return client


def adapter(address, alias, powered=True):
    return {
        "org.bluez.Adapter1": {
            "Address": Variant("s", address),
            "Alias": Variant("s", alias),
            "Powered": Variant("b", powered),
        }
    }


def device(address, name, adapter_path=HCI0, uuids=(), paired=False):
    return {
        "org.bluez.Device1": {
            "Address": Variant("s", address),
            "Name": Variant("s", name),
            "Adapter": Variant("o", adapter_path),
            "UUIDs": Variant("as", list(uuids)),
            "Paired": Variant("b", paired),
        }
    }


async def test_adapters_resolve_by_address(client, monkeypatch):
    async def objects():
        return {
            HCI1: adapter("00:1A:7D:DA:71:02", "second"),
            HCI0: adapter("00:1A:7D:DA:71:01", "first", powered=False),
        }

    monkeypatch.setattr(client, "_objects", objects)
    assert [a.path for a in await client.adapters()] == [HCI0, HCI1]
    assert await client.adapter_path("00:1a:7d:da:71:02") == HCI1
    with pytest.raises(bluez.AdapterMissing):
        await client.adapter_path("00:00:00:00:00:00")


async def test_clocks_are_found_by_name_or_gadget_uuid(client, monkeypatch):
    async def objects():
        return {
            f"{HCI0}/dev_a": device(CLOCK, "EchoWallClk0BE", paired=True),
            f"{HCI0}/dev_b": device("11:22:33:44:55:66", "Speaker"),
            f"{HCI0}/dev_c": device(
                "AA:BB:CC:DD:EE:FF", "Clock", uuids=[bluez.GADGET_UUID.upper()]
            ),
        }

    monkeypatch.setattr(client, "_objects", objects)
    clocks = await client.clocks()
    assert [c.address for c in clocks] == ["AA:BB:CC:DD:EE:FF", CLOCK]
    assert [c.paired for c in clocks] == [False, True]


def agent_methods(agent):
    return {
        m.name: lambda *args, m=m: m.fn(agent, *args) for m in ServiceInterface._get_methods(agent)
    }


async def test_agent_accepts_only_the_device_being_paired():
    mine = f"{HCI0}/dev_F8_54_B8_9B_20_E6"
    other = f"{HCI0}/dev_11_22_33_44_55_66"
    agent = agent_methods(bluez._Agent(mine))
    assert agent["RequestPinCode"](mine) == "0000"
    agent["RequestConfirmation"](mine, 123456)
    agent["AuthorizeService"](mine, bluez.SPP_UUID)
    for call in (
        lambda: agent["RequestPinCode"](other),
        lambda: agent["RequestPasskey"](other),
        lambda: agent["RequestConfirmation"](other, 1),
        lambda: agent["RequestAuthorization"](other),
        lambda: agent["AuthorizeService"](other, bluez.SPP_UUID),
    ):
        with pytest.raises(DBusError) as rejected:
            call()
        assert rejected.value.type == "org.bluez.Error.Rejected"


async def test_pairing_registers_the_agent_only_while_pairing(client, monkeypatch):
    async def get(path, interface, name):
        return True

    monkeypatch.setattr(client, "_get", get)
    seen = []
    bus = client._bus
    original = bus.call

    async def call(message):
        seen.append((message.member, bluez.AGENT_PATH in bus.exported))
        return await original(message)

    bus.call = call
    await client.pair(HCI0, CLOCK)
    assert seen == [("RegisterAgent", True), ("Set", True), ("UnregisterAgent", True)]
    assert bluez.AGENT_PATH not in bus.exported


def properties_changed(path, changed, interface="org.bluez.Device1"):
    return Message(
        message_type=MessageType.SIGNAL,
        path=path,
        interface="org.freedesktop.DBus.Properties",
        member="PropertiesChanged",
        signature="sa{sv}as",
        body=[interface, changed, []],
    )


def name_owner_changed(name, old, new):
    return Message(
        message_type=MessageType.SIGNAL,
        path="/org/freedesktop/DBus",
        interface="org.freedesktop.DBus",
        member="NameOwnerChanged",
        signature="sss",
        body=[name, old, new],
    )


async def test_watch_connected_reports_changes_of_that_clock(client):
    seen = []
    client.watch_connected(HCI0, CLOCK, seen.append)
    path = bluez.device_path(HCI0, CLOCK)
    client._bus.deliver(properties_changed(path, {"Connected": Variant("b", True)}))
    client._bus.deliver(properties_changed(path, {"RSSI": Variant("n", -50)}))
    client._bus.deliver(properties_changed(f"{HCI0}/dev_other", {"Connected": Variant("b", False)}))
    client._bus.deliver(properties_changed(path, {"Connected": Variant("b", False)}))
    assert seen == [True, False]


async def test_watch_restarts_fires_when_bluetoothd_comes_back(client):
    restarts = []
    unsubscribe = client.watch_restarts(lambda: restarts.append(1))
    client._bus.deliver(name_owner_changed("org.bluez", ":1.5", ""))
    assert restarts == []
    client._bus.deliver(name_owner_changed("org.other", "", ":1.9"))
    assert restarts == []
    client._bus.deliver(name_owner_changed("org.bluez", "", ":1.7"))
    assert restarts == [1]
    unsubscribe()
    assert client._bus.handlers == []


async def test_watch_subscribes_to_the_signal_on_the_bus(client):
    client.watch_restarts(lambda: None)
    await asyncio.sleep(0)
    (call,) = client._bus.calls
    assert call.member == "AddMatch"
    assert call.destination == "org.freedesktop.DBus"
    assert "NameOwnerChanged" in call.body[0]
    assert "arg0='org.bluez'" in call.body[0]


async def test_profile_is_registered_again_after_a_restart(client):
    await client.register_profile()
    await client.register_profile()
    registrations = [m for m in client._bus.calls if m.member == "RegisterProfile"]
    assert len(registrations) == 2
    assert registrations[0].body[1] == bluez.SPP_UUID
    assert registrations[0].body[2]["RequireAuthentication"].value is True
    await client.unregister_profile()
    assert bluez.PROFILE_PATH not in client._bus.exported


class Daemon:
    def __init__(self, client, paired=True, fail=(), error="org.bluez.Error.Failed"):
        self.paired = paired
        self.fail = fail
        self.error = error
        self.detail = "no"
        self.calls = []
        client._bus.call = self.call

    async def call(self, message):
        self.calls.append(message)
        if message.member in self.fail:
            return Message(
                message_type=MessageType.ERROR,
                error_name=self.error,
                reply_serial=1,
                signature="s",
                body=[self.detail],
            )
        body = [Variant("b", self.paired)] if message.member == "Get" else []
        return Message(
            message_type=MessageType.METHOD_RETURN,
            reply_serial=1,
            signature="v" if body else "",
            body=body,
        )

    @property
    def members(self):
        return [m.member for m in self.calls]


async def test_pairing_pairs_when_needed_and_trusts(client):
    daemon = Daemon(client, paired=False)
    await client.pair(HCI0, CLOCK)
    assert daemon.members == ["RegisterAgent", "Get", "Pair", "Set", "UnregisterAgent"]
    trusted = daemon.calls[3]
    assert trusted.body == ["org.bluez.Device1", "Trusted", Variant("b", True)]


async def test_pairing_skips_pair_when_paired(client):
    daemon = Daemon(client, paired=True)
    await client.pair(HCI0, CLOCK)
    assert "Pair" not in daemon.members
    assert "Set" in daemon.members


async def test_discovery_filters_starts_and_stops(client, monkeypatch):
    daemon = Daemon(client, fail=("StopDiscovery",))

    async def objects():
        return {f"{HCI0}/dev_a": device(CLOCK, "EchoWallClk0BE")}

    monkeypatch.setattr(client, "_objects", objects)
    found = await client.discover(HCI0, 0)
    assert daemon.members == ["SetDiscoveryFilter", "StartDiscovery", "StopDiscovery"]
    assert daemon.calls[0].body == [{"Transport": Variant("s", "bredr")}]
    assert [c.address for c in found] == [CLOCK]


async def test_spp_record_properties(client):
    daemon = Daemon(client)
    await client.register_profile()
    (call,) = daemon.calls
    assert call.body == [
        bluez.PROFILE_PATH,
        "00001101-0000-1000-8000-00805f9b34fb",
        {
            "Name": Variant("s", "Serial Port"),
            "Role": Variant("s", "server"),
            "RequireAuthentication": Variant("b", True),
            "RequireAuthorization": Variant("b", False),
            "AutoConnect": Variant("b", False),
        },
    ]


async def test_connections_to_the_profile_are_hung_up():
    ours, theirs = socket.socketpair()
    fd = os.dup(ours.fileno())
    ours.close()
    methods = agent_methods(bluez._Profile())
    methods["NewConnection"](f"{HCI0}/dev_x", fd, {})
    assert theirs.recv(1) == b""
    theirs.close()


async def test_closed_bus_leaves_no_unretrieved_exception(client):
    async def gone(message):
        raise EOFError

    client._bus.call = gone
    await client._match("AddMatch", "rule")


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        ("org.freedesktop.DBus.Error.AccessDenied", bluez.BluezAccessDenied),
        ("org.bluez.Error.NotPermitted", bluez.BluezAccessDenied),
        ("org.bluez.Error.Failed", bluez.BluezError),
    ],
)
async def test_a_refusal_is_told_apart_from_other_failures(client, error, kind):
    Daemon(client, fail=("RegisterProfile",), error=error)
    with pytest.raises(bluez.BluezError) as raised:
        await client.register_profile()
    assert type(raised.value) is kind


async def test_a_clock_is_paired_only_when_bluez_knows_it_as_paired(client, monkeypatch):
    objects = {f"{HCI0}/dev_F8_54_B8_9B_20_E6": device(CLOCK, "EchoWallClk0BE", paired=True)}

    async def listed():
        return objects

    monkeypatch.setattr(client, "_objects", listed)
    assert await client.is_paired(HCI0, CLOCK)
    assert not await client.is_paired(HCI1, CLOCK)
    objects.clear()
    assert not await client.is_paired(HCI0, CLOCK)
    objects[f"{HCI0}/dev_F8_54_B8_9B_20_E6"] = device(CLOCK, "EchoWallClk0BE")
    assert not await client.is_paired(HCI0, CLOCK)


async def test_watch_paired_reports_pairing_changes_of_that_clock(client):
    seen = []
    client.watch_paired(HCI0, CLOCK, seen.append)
    path = bluez.device_path(HCI0, CLOCK)
    client._bus.deliver(properties_changed(path, {"Paired": Variant("b", False)}))
    client._bus.deliver(properties_changed(path, {"Connected": Variant("b", True)}))
    client._bus.deliver(properties_changed(path, {"Paired": Variant("b", True)}))
    assert seen == [False, True]


async def test_watch_powered_reports_changes_of_the_adapter(client):
    seen = []
    client.watch_powered(HCI0, seen.append)
    client._bus.deliver(
        properties_changed(HCI0, {"Powered": Variant("b", False)}, "org.bluez.Adapter1")
    )
    client._bus.deliver(
        properties_changed(HCI0, {"Discovering": Variant("b", True)}, "org.bluez.Adapter1")
    )
    client._bus.deliver(properties_changed(HCI0, {"Connected": Variant("b", True)}))
    client._bus.deliver(
        properties_changed(HCI1, {"Powered": Variant("b", True)}, "org.bluez.Adapter1")
    )
    assert seen == [False]


async def test_a_uuid_held_by_another_program_is_not_a_refusal(client):
    daemon = Daemon(client, fail=("RegisterProfile",), error="org.bluez.Error.NotPermitted")
    daemon.detail = "UUID already registered"
    with pytest.raises(bluez.ProfileTaken):
        await client.register_profile()
