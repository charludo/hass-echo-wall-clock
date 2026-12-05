from __future__ import annotations

from datetime import datetime, timedelta
from functools import partial
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util

from .const import (
    ATTR_ALERT_ID,
    ATTR_AT,
    ATTR_DEVICE_ID,
    ATTR_DURATION,
    ATTR_EXTEND,
    ATTR_KIND,
    ATTR_LABEL,
    DOMAIN,
)
from .coordinator import EchoWallClockCoordinator
from .core.alerts import Kind


def _local(value: Any) -> datetime:
    if isinstance(value, datetime):
        return (
            dt_util.as_local(value)
            if value.tzinfo
            else value.replace(tzinfo=dt_util.get_default_time_zone())
        )
    now = dt_util.now()
    moment = now.replace(hour=value.hour, minute=value.minute, second=value.second, microsecond=0)
    return moment if moment > now else moment + timedelta(days=1)


def _signed_period(value: Any) -> timedelta:
    if isinstance(value, int | float):
        return timedelta(seconds=value)
    if isinstance(value, str) and value.strip().startswith("-"):
        return -cv.time_period(value.strip()[1:])
    return cv.time_period(value)


MOMENT = vol.All(vol.Any(cv.datetime, cv.time), _local)
POSITIVE_PERIOD = vol.All(cv.time_period, cv.positive_timedelta)
KIND = vol.All(vol.In([kind.value for kind in Kind]), Kind)

BASE = {vol.Optional(ATTR_DEVICE_ID): cv.string}
ALERT = {
    **BASE,
    vol.Optional(ATTR_ALERT_ID): vol.All(cv.string, vol.Length(min=1, max=255)),
    vol.Optional(ATTR_LABEL): cv.string,
}


def _coordinator(hass: HomeAssistant, call: ServiceCall) -> EchoWallClockCoordinator:
    loaded = [
        e for e in hass.config_entries.async_entries(DOMAIN) if e.state is ConfigEntryState.LOADED
    ]
    device_id = call.data.get(ATTR_DEVICE_ID)
    if device_id is None:
        if len(loaded) == 1:
            return loaded[0].runtime_data
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="which_clock" if loaded else "no_clock",
        )
    device = dr.async_get(hass).async_get(device_id)
    for entry in loaded:
        if device and entry.entry_id in device.config_entries:
            return entry.runtime_data
    raise ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key="unknown_clock",
        translation_placeholders={"device_id": device_id},
    )


def _unknown_alert(alert_id: str) -> ServiceValidationError:
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key="unknown_alert",
        translation_placeholders={"alert_id": alert_id},
    )


async def _set_alert(
    hass: HomeAssistant, call: ServiceCall, kind: Kind, at: datetime
) -> ServiceResponse:
    coordinator = _coordinator(hass, call)
    if at <= dt_util.now():
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="in_the_past")
    alert = await coordinator.wall.set_alert(
        kind, at, call.data.get(ATTR_ALERT_ID), call.data.get(ATTR_LABEL)
    )
    return coordinator.view(alert)


async def _set_timer(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    return await _set_alert(hass, call, Kind.TIMER, dt_util.now() + call.data[ATTR_DURATION])


async def _set_alarm(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    return await _set_alert(hass, call, Kind.ALARM, call.data[ATTR_AT])


async def _set_reminder(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    return await _set_alert(hass, call, Kind.REMINDER, call.data[ATTR_AT])


async def _update_alert(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    coordinator = _coordinator(hass, call)
    alert_id = call.data[ATTR_ALERT_ID]
    if (alert := coordinator.wall.state.alerts.get(alert_id)) is None:
        raise _unknown_alert(alert_id)
    if ATTR_AT in call.data:
        at = call.data[ATTR_AT]
    elif ATTR_DURATION in call.data:
        at = dt_util.now() + call.data[ATTR_DURATION]
    elif ATTR_EXTEND in call.data:
        at = max(alert.at, dt_util.now()) + call.data[ATTR_EXTEND]
    else:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_change")
    if at <= dt_util.now():
        await coordinator.async_cancel(alert_id)
        return {**alert.as_dict(), "cancelled": True}
    return coordinator.view(await coordinator.wall.move_alert(alert_id, at))


async def _cancel_alert(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    coordinator = _coordinator(hass, call)
    alert_id = call.data[ATTR_ALERT_ID]
    if (alert := await coordinator.async_cancel(alert_id)) is None:
        raise _unknown_alert(alert_id)
    return {**alert.as_dict(), "cancelled": True}


async def _cancel_all(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    coordinator = _coordinator(hass, call)
    return {"cancelled": await coordinator.async_cancel_all(call.data.get(ATTR_KIND))}


async def _list_alerts(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    coordinator = _coordinator(hass, call)
    return {
        "connected": coordinator.connected,
        "alerts": [coordinator.view(a) for a in coordinator.alerts(call.data.get(ATTR_KIND))],
    }


async def _sync_time(hass: HomeAssistant, call: ServiceCall) -> None:
    await _coordinator(hass, call).wall.sync_time()


ACTIONS = {
    "set_timer": (
        _set_timer,
        {**ALERT, vol.Required(ATTR_DURATION): POSITIVE_PERIOD},
        SupportsResponse.OPTIONAL,
    ),
    "set_alarm": (_set_alarm, {**ALERT, vol.Required(ATTR_AT): MOMENT}, SupportsResponse.OPTIONAL),
    "set_reminder": (
        _set_reminder,
        {**ALERT, vol.Required(ATTR_AT): MOMENT},
        SupportsResponse.OPTIONAL,
    ),
    "update_alert": (
        _update_alert,
        {
            **BASE,
            vol.Required(ATTR_ALERT_ID): cv.string,
            vol.Exclusive(ATTR_AT, "when"): MOMENT,
            vol.Exclusive(ATTR_DURATION, "when"): POSITIVE_PERIOD,
            vol.Exclusive(ATTR_EXTEND, "when"): _signed_period,
        },
        SupportsResponse.OPTIONAL,
    ),
    "cancel_alert": (
        _cancel_alert,
        {**BASE, vol.Required(ATTR_ALERT_ID): cv.string},
        SupportsResponse.OPTIONAL,
    ),
    "cancel_all": (
        _cancel_all,
        {**BASE, vol.Optional(ATTR_KIND): KIND},
        SupportsResponse.OPTIONAL,
    ),
    "list_alerts": (
        _list_alerts,
        {**BASE, vol.Optional(ATTR_KIND): KIND},
        SupportsResponse.ONLY,
    ),
    "sync_time": (_sync_time, BASE, SupportsResponse.NONE),
}


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    for name, (handler, schema, response) in ACTIONS.items():
        hass.services.async_register(
            DOMAIN,
            name,
            partial(handler, hass),
            schema=vol.Schema(schema),
            supports_response=response,
        )
