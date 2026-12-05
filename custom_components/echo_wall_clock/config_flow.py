from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
)

from .bluetooth.bluez import (
    Adapter,
    Bluez,
    BluezAccessDenied,
    BluezError,
    Candidate,
    sockets_supported,
)
from .const import (
    CONF_ADAPTER,
    CONF_ADDRESS,
    CONF_MIRROR_TIMERS,
    CONF_MIRROR_VOICE_TIMERS,
    CONF_RING_FOR,
    DEFAULT_MIRROR_TIMERS,
    DEFAULT_MIRROR_VOICE_TIMERS,
    DEFAULT_RING_FOR,
    DOMAIN,
    SCAN_SECONDS,
)

SCAN = "scan"


def _choice(field: str, options: list[SelectOptionDict], **config: Any) -> vol.Schema:
    return vol.Schema(
        {vol.Required(field): SelectSelector(SelectSelectorConfig(options=options, **config))}
    )


def _clock_options(candidates: dict[str, Candidate]) -> list[SelectOptionDict]:
    return [
        SelectOptionDict(value=c.address, label=f"{c.name or 'Echo Wall Clock'} ({c.address})")
        for c in candidates.values()
    ]


class EchoWallClockConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._bluez: Bluez | None = None
        self._adapters: list[Adapter] = []
        self._adapter: Adapter
        self._candidates: dict[str, Candidate] = {}
        self._chosen: Candidate
        self._task: asyncio.Task | None = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> OptionsFlow:
        return EchoWallClockOptionsFlow()

    @callback
    def async_remove(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
        if self._bluez:
            self._bluez.close()

    def _progress(
        self,
        step_id: str,
        work: Callable[[], Coroutine[Any, Any, Any]],
        next_step_id: str,
    ) -> ConfigFlowResult:
        if self._task is None:
            self._task = self.hass.async_create_task(work())
        if not self._task.done():
            return self.async_show_progress(
                step_id=step_id, progress_action=step_id, progress_task=self._task
            )
        return self.async_show_progress_done(next_step_id=next_step_id)

    def _outcome(self) -> Any:
        task, self._task = self._task, None
        return task.result()

    def _unconfigured(self, candidates: list[Candidate]) -> dict[str, Candidate]:
        configured = {e.unique_id for e in self._async_current_entries(include_ignore=False)}
        return {c.address: c for c in candidates if c.address.upper() not in configured}

    def _prepare(self, error: str | None = None) -> ConfigFlowResult:
        return self.async_show_form(step_id="prepare", errors={"base": error} if error else None)

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if not sockets_supported():
            return self.async_abort(reason="no_bluetooth_sockets")
        self._bluez = Bluez()
        try:
            await self._bluez.connect()
            self._adapters = [a for a in await self._bluez.adapters() if a.powered]
        except BluezAccessDenied:
            return self.async_abort(reason="bluez_access_denied")
        except BluezError:
            return self.async_abort(reason="no_bluez")
        if not self._adapters:
            return self.async_abort(reason="no_adapter")
        if len(self._adapters) == 1:
            self._adapter = self._adapters[0]
            return await self.async_step_known()
        return await self.async_step_adapter()

    async def async_step_adapter(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            self._adapter = next(a for a in self._adapters if a.address == user_input[CONF_ADAPTER])
            return await self.async_step_known()
        options = [
            SelectOptionDict(value=a.address, label=f"{a.name} ({a.address})")
            for a in self._adapters
        ]
        return self.async_show_form(step_id="adapter", data_schema=_choice(CONF_ADAPTER, options))

    async def async_step_known(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._bluez
        if user_input is not None:
            if user_input[CONF_ADDRESS] == SCAN:
                return self._prepare()
            self._chosen = self._candidates[user_input[CONF_ADDRESS]]
            return await self._create()
        try:
            known = await self._bluez.clocks()
        except BluezAccessDenied:
            return self.async_abort(reason="bluez_access_denied")
        except BluezError:
            return self.async_abort(reason="no_bluez")
        self._candidates = self._unconfigured(
            [c for c in known if c.paired and c.adapter == self._adapter.path]
        )
        if not self._candidates:
            return self._prepare()
        options = [*_clock_options(self._candidates), SelectOptionDict(value=SCAN, label=SCAN)]
        return self.async_show_form(
            step_id="known",
            data_schema=_choice(CONF_ADDRESS, options, translation_key="known"),
        )

    async def async_step_prepare(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is None:
            return self._prepare()
        return await self.async_step_scan()

    async def async_step_scan(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._bluez
        return self._progress(
            "scan", lambda: self._bluez.discover(self._adapter.path, SCAN_SECONDS), "found"
        )

    async def async_step_found(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        try:
            self._candidates = self._unconfigured(self._outcome())
        except BluezAccessDenied:
            return self.async_abort(reason="bluez_access_denied")
        except BluezError:
            return self._prepare("scan_failed")
        if not self._candidates:
            return self._prepare("none_found")
        if len(self._candidates) == 1:
            self._chosen = next(iter(self._candidates.values()))
            return await self.async_step_pair()
        return await self.async_step_pick()

    async def async_step_pick(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is None:
            return self.async_show_form(
                step_id="pick",
                data_schema=_choice(CONF_ADDRESS, _clock_options(self._candidates)),
            )
        self._chosen = self._candidates[user_input[CONF_ADDRESS]]
        return await self.async_step_pair()

    async def async_step_pair(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._bluez
        return self._progress(
            "pair", lambda: self._bluez.pair(self._adapter.path, self._chosen.address), "paired"
        )

    async def async_step_paired(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        try:
            self._outcome()
        except BluezAccessDenied:
            return self.async_abort(reason="bluez_access_denied")
        except BluezError:
            return self._prepare("pair_failed")
        return await self._create()

    async def _create(self) -> ConfigFlowResult:
        await self.async_set_unique_id(self._chosen.address.upper())
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=self._chosen.name or "Echo Wall Clock",
            data={CONF_ADDRESS: self._chosen.address.upper(), CONF_ADAPTER: self._adapter.address},
        )


class EchoWallClockOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                data={**user_input, CONF_RING_FOR: int(user_input[CONF_RING_FOR])}
            )
        options = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_RING_FOR, default=options.get(CONF_RING_FOR, DEFAULT_RING_FOR)
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=10,
                            max=3600,
                            step=10,
                            unit_of_measurement="s",
                            mode=NumberSelectorMode.BOX,
                        )
                    ),
                    vol.Required(
                        CONF_MIRROR_TIMERS,
                        default=options.get(CONF_MIRROR_TIMERS, DEFAULT_MIRROR_TIMERS),
                    ): BooleanSelector(),
                    vol.Required(
                        CONF_MIRROR_VOICE_TIMERS,
                        default=options.get(CONF_MIRROR_VOICE_TIMERS, DEFAULT_MIRROR_VOICE_TIMERS),
                    ): BooleanSelector(),
                }
            ),
        )
