import asyncio

import pytest
from homeassistant.exceptions import ConfigEntryNotReady
from world import module, until


async def test_one_record_for_all_users_released_with_the_last(hass, world):
    hub = module("hub").Hub(hass)
    await hub.async_acquire()
    await hub.async_acquire()
    assert world.profile

    await hub.async_release()
    assert world.profile and not world.bluez.closed
    await hub.async_release()
    assert not world.profile and world.bluez.closed


async def test_a_clock_without_bluetooth_sockets_is_not_ready(hass, world, monkeypatch):
    monkeypatch.setattr(module("hub"), "sockets_supported", lambda: False)
    with pytest.raises(ConfigEntryNotReady) as error:
        await module("hub").Hub(hass).async_acquire()
    assert error.value.translation_key == "no_bluetooth_sockets"


async def test_an_unreachable_bluez_is_not_ready(hass, world, monkeypatch):
    async def refuse():
        raise world.error("no system D-Bus")

    monkeypatch.setattr(world.bluez, "connect", refuse)
    hub = module("hub").Hub(hass)
    with pytest.raises(ConfigEntryNotReady) as error:
        await hub.async_acquire()
    assert error.value.translation_key == "no_bluez"


async def test_a_failed_registration_is_retried(hass, world):
    world.register_failures = 2
    hub = module("hub").Hub(hass)
    await hub.async_acquire()
    assert not world.profile
    await until(lambda: world.profile)
    await hub.async_release()


async def test_the_record_is_published_again_after_bluetoothd_restarts(hass, world):
    hub = module("hub").Hub(hass)
    await hub.async_acquire()
    world.restart_bluetoothd()
    await until(lambda: world.profile)
    await hub.async_release()
    assert not world.restart_watchers


async def test_releasing_cancels_a_registration_after_a_restart(hass, world, monkeypatch):
    hub = module("hub").Hub(hass)
    await hub.async_acquire()

    async def stall():
        await asyncio.sleep(10)

    monkeypatch.setattr(world.bluez, "register_profile", stall)
    world.restart_bluetoothd()
    task = hub._registration
    assert task and not task.done()
    await hub.async_release()
    await asyncio.sleep(0)
    assert task.cancelled()


async def test_restarts_back_to_back_register_once_and_leave_no_retry(hass, world):
    hub = module("hub").Hub(hass)
    await hub.async_acquire()
    assert world.registrations == 1

    world.restart_bluetoothd()
    world.restart_bluetoothd()
    await until(lambda: world.profile)
    await asyncio.sleep(0.2)
    assert world.registrations == 2
    assert hub._registration.done()
    await hub.async_release()


async def test_a_retry_in_flight_does_not_outlive_a_restart(hass, world):
    world.register_failures = 1
    hub = module("hub").Hub(hass)
    await hub.async_acquire()
    world.restart_bluetoothd()
    await until(lambda: world.profile)
    await asyncio.sleep(0.2)
    assert world.registrations == 1
    await hub.async_release()
