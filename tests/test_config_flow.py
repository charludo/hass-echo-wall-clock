import asyncio

from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.translation import async_get_translations
from world import ADAPTER_ADDRESS, ADDRESS, module

DOMAIN = "echo_wall_clock"


async def start(hass):
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})


async def configure(hass, result, user_input=None):
    return await hass.config_entries.flow.async_configure(result["flow_id"], user_input)


async def advance(hass, result):
    """Through progress steps, as the frontend would."""
    while result["type"] in (FlowResultType.SHOW_PROGRESS, FlowResultType.SHOW_PROGRESS_DONE):
        await hass.async_block_till_done()
        result = await configure(hass, result)
    return result


async def test_offers_an_already_paired_clock(hass, world):
    result = await start(hass)
    assert (result["type"], result["step_id"]) == (FlowResultType.FORM, "known")
    result = await configure(hass, result, {"address": ADDRESS})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "EchoWallClk0BE"
    assert result["data"] == {"address": ADDRESS, "adapter": ADAPTER_ADDRESS}
    assert world.bluez.closed


async def test_does_not_offer_a_configured_clock_again(hass, world):
    result = await configure(hass, await start(hass), {"address": ADDRESS})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert (await start(hass))["step_id"] == "prepare"


async def test_scans_and_pairs_a_new_clock(hass, world):
    new = world.candidate("F8:54:B8:00:00:02", "EchoWallClkNEW")
    world.known = []
    result = await start(hass)
    assert result["step_id"] == "prepare"

    result = await advance(hass, await configure(hass, result, {}))
    assert (result["step_id"], result["errors"]) == ("prepare", {"base": "none_found"})

    world.in_pairing_mode = [new]
    result = await advance(hass, await configure(hass, result, {}))
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "EchoWallClkNEW"
    assert result["data"]["address"] == "F8:54:B8:00:00:02"
    assert world.paired == ["F8:54:B8:00:00:02"]


async def test_lets_the_user_pick_among_several_clocks(hass, world):
    world.known = []
    world.in_pairing_mode = [
        world.candidate("F8:54:B8:00:00:02", "EchoWallClkOne"),
        world.candidate("F8:54:B8:00:00:03", "EchoWallClkTwo"),
    ]
    result = await advance(hass, await configure(hass, await start(hass), {}))
    assert (result["type"], result["step_id"]) == (FlowResultType.FORM, "pick")
    result = await advance(hass, await configure(hass, result, {"address": "F8:54:B8:00:00:03"}))
    assert result["data"]["address"] == "F8:54:B8:00:00:03"


async def test_reports_failed_pairing(hass, world):
    world.known = []
    world.in_pairing_mode = [world.candidate("F8:54:B8:00:00:03")]
    world.fail_pairing = True
    result = await advance(hass, await configure(hass, await start(hass), {}))
    assert (result["step_id"], result["errors"]) == ("prepare", {"base": "pair_failed"})


async def test_reports_a_failed_scan(hass, world, monkeypatch):
    async def broken(adapter, seconds):
        raise world.error("discovery failed")

    world.known = []
    monkeypatch.setattr(world.bluez, "discover", broken)
    result = await advance(hass, await configure(hass, await start(hass), {}))
    assert (result["step_id"], result["errors"]) == ("prepare", {"base": "scan_failed"})


async def test_the_chosen_adapter_is_stored_by_its_address(hass, world):
    second = module("bluetooth.bluez").Adapter("/org/bluez/hci1", "00:1A:7D:DA:71:02", "hci1", True)
    world.adapters.append(second)
    world.known[0].adapter = second.path
    result = await start(hass)
    assert (result["type"], result["step_id"]) == (FlowResultType.FORM, "adapter")
    result = await configure(hass, result, {"adapter": second.address})
    assert result["step_id"] == "known"
    result = await configure(hass, result, {"address": ADDRESS})
    assert result["data"]["adapter"] == second.address


async def test_only_powered_adapters_count(hass, world):
    world.adapters[0].powered = False
    result = await start(hass)
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "no_adapter")


async def test_aborts_without_an_adapter(hass, world):
    world.adapters = []
    result = await start(hass)
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "no_adapter")


async def test_aborts_without_bluetooth_sockets(hass, world, monkeypatch):
    monkeypatch.setattr(module("config_flow"), "sockets_supported", lambda: False)
    result = await start(hass)
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "no_bluetooth_sockets")


async def test_aborts_without_bluez(hass, world, monkeypatch):
    async def refuse():
        raise world.error("no system D-Bus")

    monkeypatch.setattr(world.bluez, "connect", refuse)
    result = await start(hass)
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "no_bluez")


async def test_ui_texts_load(hass):
    texts = await async_get_translations(hass, "en", "config", [DOMAIN])
    assert (
        texts[f"component.{DOMAIN}.config.step.prepare.title"] == "Put the clock into pairing mode"
    )


async def test_dismissing_the_flow_cancels_a_running_scan(hass, world, monkeypatch):
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def slow(adapter, seconds):
        started.set()
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    world.known = []
    monkeypatch.setattr(world.bluez, "discover", slow)
    result = await configure(hass, await start(hass), {})
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    await started.wait()

    hass.config_entries.flow.async_abort(result["flow_id"])
    await asyncio.wait_for(cancelled.wait(), 1)
    assert world.bluez.closed


async def test_aborts_when_bluez_refuses(hass, world):
    world.refuse_bluez = True
    result = await start(hass)
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "bluez_access_denied")


async def test_aborts_when_bluez_refuses_the_scan(hass, world, monkeypatch):
    async def refused(adapter, seconds):
        raise module("bluetooth.bluez").BluezAccessDenied("StartDiscovery: AccessDenied")

    world.known = []
    monkeypatch.setattr(world.bluez, "discover", refused)
    result = await advance(hass, await configure(hass, await start(hass), {}))
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "bluez_access_denied")


async def test_aborts_when_bluez_refuses_the_pairing(hass, world, monkeypatch):
    async def refused(adapter, address):
        raise module("bluetooth.bluez").BluezAccessDenied("RegisterAgent: AccessDenied")

    world.known = []
    world.in_pairing_mode = [world.candidate("F8:54:B8:00:00:03")]
    monkeypatch.setattr(world.bluez, "pair", refused)
    result = await advance(hass, await configure(hass, await start(hass), {}))
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "bluez_access_denied")
