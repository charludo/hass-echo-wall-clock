import asyncio
import errno

from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import issue_registry as ir
from world import add_entry, connect, module, until

ISSUE = ("echo_wall_clock", "no_power_saving")


def raised(hass) -> bool:
    return ir.async_get(hass).async_get_issue(*ISSUE) is not None


async def test_a_refused_sniff_raises_an_issue_and_a_working_one_removes_it(
    hass, world, monkeypatch
):
    refuse = True

    def request(adapter, address):
        if refuse:
            raise PermissionError

    monkeypatch.setattr(module("bluetooth.sniff"), "_request_sniff", request)
    await add_entry(hass)
    await connect(hass, world)
    assert not raised(hass)

    await world.go_idle()
    assert raised(hass)
    issue = ir.async_get(hass).async_get_issue(*ISSUE)
    assert (issue.translation_key, issue.is_fixable) == ("no_power_saving", False)

    await world.go_idle()
    assert raised(hass)

    refuse = False
    await world.go_idle()
    assert not raised(hass)


async def test_the_issue_goes_with_the_last_clock(hass, world, monkeypatch):
    def refuse(adapter, address):
        raise PermissionError

    monkeypatch.setattr(module("bluetooth.sniff"), "_request_sniff", refuse)
    entry = await add_entry(hass)
    await connect(hass, world)
    await world.go_idle()
    assert raised(hass)

    await hass.config_entries.async_unload(entry.entry_id)
    assert not raised(hass)


async def test_the_issue_has_texts(hass):
    from homeassistant.helpers.translation import async_get_translations

    texts = await async_get_translations(hass, "en", "issues", ["echo_wall_clock"])
    assert "CAP_NET_RAW" in texts["component.echo_wall_clock.issues.no_power_saving.description"]
    assert "org.bluez" in texts["component.echo_wall_clock.issues.bluez_access_denied.description"]


def bluez_issue(hass):
    return ir.async_get(hass).async_get_issue("echo_wall_clock", "bluez_access_denied")


async def test_a_refusing_bluez_raises_an_issue_until_the_record_is_published(hass, world):
    world.register_failures = 2
    world.register_error = module("bluetooth.bluez").BluezAccessDenied
    hub = module("hub").Hub(hass)
    await hub.async_acquire()
    assert bluez_issue(hass).translation_key == "bluez_access_denied"

    await until(lambda: world.profile)
    assert bluez_issue(hass) is None
    await hub.async_release()


async def test_another_failure_to_register_raises_no_issue(hass, world):
    world.register_failures = 1
    hub = module("hub").Hub(hass)
    await hub.async_acquire()
    assert bluez_issue(hass) is None
    await until(lambda: world.profile)
    await hub.async_release()


async def test_a_record_held_by_another_program_raises_no_issue(hass, world):
    world.register_failures = 2
    world.register_error = module("bluetooth.bluez").ProfileTaken
    hub = module("hub").Hub(hass)
    await hub.async_acquire()
    assert bluez_issue(hass) is None
    await until(lambda: world.profile)
    await hub.async_release()


async def test_the_refusal_issue_goes_when_the_hub_stops(hass, world):
    world.register_failures = 1000
    world.register_error = module("bluetooth.bluez").BluezAccessDenied
    hub = module("hub").Hub(hass)
    await hub.async_acquire()
    assert bluez_issue(hass)
    await hub.async_release()
    assert bluez_issue(hass) is None


def sockets_issue(hass, entry):
    return ir.async_get(hass).async_get_issue(
        "echo_wall_clock", f"bluetooth_sockets_blocked_{entry.entry_id}"
    )


async def test_blocked_sockets_raise_an_issue_until_a_link_opens(hass, world):
    entry = await add_entry(hass)
    world.open_errno = errno.EAFNOSUPPORT
    world.link_up()
    await until(lambda: sockets_issue(hass, entry))
    assert sockets_issue(hass, entry).translation_placeholders == {"clock": "EchoWallClk0BE"}

    world.open_errno = 0
    await until(lambda: not sockets_issue(hass, entry))
    await until(lambda: entry.runtime_data.connected)


async def test_a_refused_link_is_no_blocked_socket(hass, world):
    entry = await add_entry(hass)
    world.open_failures = 1000
    world.link_up()
    await until(lambda: world.open_failures < 1000)
    assert not sockets_issue(hass, entry)


async def test_the_blocked_sockets_issue_goes_with_the_entry(hass, world):
    entry = await add_entry(hass)
    world.open_errno = errno.EPERM
    world.link_up()
    await until(lambda: sockets_issue(hass, entry))
    await hass.config_entries.async_unload(entry.entry_id)
    assert not sockets_issue(hass, entry)


def entry_issue(hass, key, entry):
    return ir.async_get(hass).async_get_issue("echo_wall_clock", f"{key}_{entry.entry_id}")


async def test_a_missing_adapter_raises_an_issue_until_it_is_back(hass, world):
    adapters, world.adapters = world.adapters, []
    entry = await add_entry(hass, loaded=False)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry_issue(hass, "adapter_missing", entry).translation_key == "adapter_missing"

    world.adapters = adapters
    await hass.config_entries.async_reload(entry.entry_id)
    assert entry.state is ConfigEntryState.LOADED
    assert not entry_issue(hass, "adapter_missing", entry)


async def test_the_missing_adapter_issue_goes_with_the_entry(hass, world):
    world.adapters = []
    entry = await add_entry(hass, loaded=False)
    assert entry_issue(hass, "adapter_missing", entry)
    await hass.config_entries.async_remove(entry.entry_id)
    assert not entry_issue(hass, "adapter_missing", entry)


async def test_an_unpaired_clock_raises_an_issue_at_setup(hass, world):
    world.known = []
    entry = await add_entry(hass)
    assert entry_issue(hass, "clock_not_paired", entry).translation_placeholders == {
        "clock": "EchoWallClk0BE"
    }
    await hass.config_entries.async_unload(entry.entry_id)
    assert not entry_issue(hass, "clock_not_paired", entry)


async def test_a_clock_on_another_adapter_counts_as_unpaired(hass, world):
    world.known[0].adapter = "/org/bluez/hci1"
    entry = await add_entry(hass)
    assert entry_issue(hass, "clock_not_paired", entry)


async def test_a_pairing_that_goes_and_comes_back_follows_the_clock(hass, world):
    entry = await add_entry(hass)
    world.set_paired(False)
    assert entry_issue(hass, "clock_not_paired", entry)
    world.set_paired(True)
    assert not entry_issue(hass, "clock_not_paired", entry)


async def test_a_clock_still_unpaired_after_bluetoothd_restarts_raises_an_issue(hass, world):
    entry = await add_entry(hass)
    world.known[0].paired = False
    world.restart_bluetoothd()
    assert not entry_issue(hass, "clock_not_paired", entry)
    await until(lambda: entry_issue(hass, "clock_not_paired", entry))


async def test_a_clock_bluetoothd_loads_late_raises_no_issue(hass, world):
    entry = await add_entry(hass)
    known, world.known = world.known, []
    world.restart_bluetoothd()
    await asyncio.sleep(0.1)
    world.known = known
    await asyncio.sleep(0.2)
    assert not entry_issue(hass, "clock_not_paired", entry)
