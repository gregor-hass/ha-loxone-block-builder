"""Per block: "Sync values to Loxone" switch, and "Forward outputs" if outputs are wired.
Both are off by default.

While on, the mapped Home Assistant entities are sent to the block's virtual inputs
on the Miniserver (see sync.py). Turning it on is the owner's approval for these
value writes; the program itself is never changed.

While "Forward outputs" is on, each block output wired in the block dialog is copied to
its Home Assistant entity (a switch, input boolean, number or input number) when it
changes. That only calls Home Assistant services; it sends nothing to the Miniserver.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import STATE_ON
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from . import LoxoneBlockBuilderConfigEntry
from .block_flow import CONF_BLOCK_TYPE, CONF_NAME
from .blocks import BLOCK_TYPES, clamp, limit_range
from .const import DOMAIN
from .loxws import LoxoneError
from .miniserver import CannotConnect, InvalidAuth
from .number import limit_unique_id
from .outputs import CONF_OUTPUTS, WALLBOX_OUTPUTS, block_control, forward_call, output_value
from .program import ProgramError
from .program_access import async_check_program
from .sync import RESEND_MINUTES, BlockSync, InputSync, TaggedSync, convert, format_value
from .tagged import CONF_ITEMS, SUBENTRY_TYPE

_LOGGER = logging.getLogger(__name__)


async def send_value(live, target: str, value: str) -> None:
    """The sync's one write: a value for a generated virtual input, over the websocket."""
    if live is None:
        raise LoxoneError("No live connection")
    await live.client.send_io(target, value)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LoxoneBlockBuilderConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """One sync switch per block, and a forward switch for blocks with wired outputs."""
    for subentry_id, subentry in entry.subentries.items():
        if subentry.subentry_type == "block":
            entities: list[SwitchEntity] = [SyncSwitch(entry, subentry)]
            if subentry.data.get(CONF_OUTPUTS):
                entities.append(ForwardSwitch(entry, subentry))
            async_add_entities(entities, config_subentry_id=subentry_id)
        elif subentry.subentry_type == SUBENTRY_TYPE:
            async_add_entities([TaggedSyncSwitch(entry, subentry)], config_subentry_id=subentry_id)


class SyncSwitch(SwitchEntity, RestoreEntity):
    """Send the block's input values to its virtual inputs while on."""

    _attr_has_entity_name = True
    _attr_translation_key = "sync"
    _attr_icon = "mdi:sync"

    def __init__(self, entry: LoxoneBlockBuilderConfigEntry, subentry: ConfigSubentry) -> None:
        """Initialize from the block's subentry."""
        self._entry = entry
        data = subentry.data
        definition = BLOCK_TYPES[data[CONF_BLOCK_TYPE]]
        self._subentry_id = subentry.subentry_id
        self._data = dict(data)
        self._definition = definition
        self._sync = BlockSync.from_data(data.get(CONF_NAME, subentry.title), definition, self._data)
        self._attr_unique_id = f"{subentry.subentry_id}_sync"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, subentry.subentry_id)})
        self._attr_is_on = False
        self._unsubs: list[Any] = []
        self._lock = asyncio.Lock()
        self._resolved = False
        self._was_connected = False

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Per input: entity, virtual input, last value sent, last error."""
        return {item.key: item.summary() for item in self._sync.inputs}

    async def async_added_to_hass(self) -> None:
        """Resume if it was on before Home Assistant restarted."""
        last = await self.async_get_last_state()
        if last is not None and last.state == STATE_ON:
            self._attr_is_on = True
            self.hass.async_create_task(self._start())

    async def async_will_remove_from_hass(self) -> None:
        """Stop listening."""
        self._stop()

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Start syncing: find the virtual inputs, send all values, then follow changes."""
        self._attr_is_on = True
        self.async_write_ha_state()
        await self._start()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Stop syncing. The virtual inputs keep their last value."""
        self._stop()
        self._attr_is_on = False
        self.async_write_ha_state()

    async def _start(self) -> None:
        self._stop()
        self._sync = self._build_sync()
        await self._resolve()
        self._unsubs.append(async_track_state_change_event(
            self.hass, [i.entity_id for i in self._sync.inputs if i.entity_id], self._on_change
        ))
        self._unsubs.append(async_track_time_interval(
            self.hass, self._resend, timedelta(minutes=RESEND_MINUTES)
        ))
        live = self._entry.runtime_data.live
        if live is not None:
            self._was_connected = live.status == "connected"
            self._unsubs.append(live.listen(self._live_changed))
        await self._send_all(force=True)

    def _build_sync(self):
        # The Charging limit number of this block (Home Assistant control), by unique ID.
        limit = er.async_get(self.hass).async_get_entity_id(
            "number", DOMAIN, limit_unique_id(self._subentry_id)
        ) or ""
        return BlockSync.from_data(self._sync.block_name, self._definition, self._data, limit)

    def _stop(self) -> None:
        while self._unsubs:
            self._unsubs.pop()()

    async def _resolve(self) -> None:
        """Find the virtual inputs in the program running on the Miniserver (read)."""
        try:
            _, _, _, xml = await async_check_program(self.hass, dict(self._entry.data))
            if xml is None:
                raise ProgramError("The program on the Miniserver could not be read")
            problems = await self.hass.async_add_executor_job(self._sync.resolve, xml)
        except (CannotConnect, InvalidAuth, ProgramError) as err:
            problems = [f"Reading the program failed: {err}"]
            for item in self._sync.inputs:
                item.last_error = problems[0]
        self._resolved = not problems
        if problems:
            persistent_notification.async_create(
                self.hass,
                "Some values cannot be sent yet. Nothing was sent to these inputs:\n\n"
                + "\n".join(f"- ❌ {p}" for p in problems)
                + "\n\nApply the generated program to the Miniserver first (it adds these "
                "virtual inputs). The sync looks again every "
                f"{RESEND_MINUTES} minutes.",
                title=f"Loxone sync: {self._sync.block_name}",
                notification_id=f"{DOMAIN}_sync_{self.unique_id}",
            )
        else:
            persistent_notification.async_dismiss(self.hass, f"{DOMAIN}_sync_{self.unique_id}")

    @callback
    def _on_change(self, event: Event[EventStateChangedData]) -> None:
        entity_id = event.data["entity_id"]
        for item in self._sync.inputs:
            if item.entity_id == entity_id:
                self.hass.async_create_task(self._send(item, force=False))

    @callback
    def _live_changed(self) -> None:
        """Send everything again once the live connection is back (values wait meanwhile)."""
        connected = self._entry.runtime_data.live.status == "connected"
        if connected and not self._was_connected:
            self.hass.async_create_task(self._resend())
        self._was_connected = connected

    async def _resend(self, _now=None) -> None:
        if not self._resolved:
            await self._resolve()
        await self._send_all(force=True)

    async def _send_all(self, force: bool) -> None:
        for item in self._sync.inputs:
            await self._send(item, force)
        self.async_write_ha_state()

    async def _send(self, item: InputSync, force: bool) -> None:
        """Send one value if it is usable (and changed, unless forced)."""
        if not self._attr_is_on or item.uuid is None:
            return
        if not item.entity_id and item.kind != "constant":
            return  # the limit number is not there (yet)
        value = convert(item.kind, self.hass.states.get(item.entity_id) if item.entity_id else None)
        if value is not None and item.kind == "power_limit":
            # Inside the block's own range (also for a chosen limit entity).
            value = clamp(value, limit_range(self._entry.runtime_data.data, self._data))
        if value is None or (not force and value == item.last_sent):
            return
        live = self._entry.runtime_data.live
        if live is None or live.status != "connected":
            # Not an error: the value waits, and all values are sent once it connects.
            return
        async with self._lock:
            try:
                await send_value(self._entry.runtime_data.live, item.uuid, format_value(value))
            except LoxoneError as err:
                if item.last_error != str(err):
                    _LOGGER.warning("Sending %s to %s failed: %s", item.entity_id, item.title, err)
                item.last_error = str(err)
            else:
                item.last_sent, item.last_error, item.last_ok = value, None, dt_util.utcnow()
        self.async_write_ha_state()


class ForwardSwitch(SwitchEntity, RestoreEntity):
    """Copy the block's wired outputs to their Home Assistant entities while on."""

    _attr_has_entity_name = True
    _attr_translation_key = "forward"
    _attr_icon = "mdi:arrow-right-bold-box-outline"

    def __init__(self, entry: LoxoneBlockBuilderConfigEntry, subentry: ConfigSubentry) -> None:
        self._entry = entry
        self._data = dict(subentry.data)
        self._wired = [(o, self._data[CONF_OUTPUTS][o.key]) for o in WALLBOX_OUTPUTS
                       if (self._data.get(CONF_OUTPUTS) or {}).get(o.key)]
        self._attr_unique_id = f"{subentry.subentry_id}_forward"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, subentry.subentry_id)})
        self._attr_is_on = False
        self._unsub: Any = None
        self._last: dict[str, Any] = {}
        self._errors: dict[str, str | None] = {}

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Per wired output: target, last value forwarded, last error."""
        return {
            o.key: {"to": target, "last_forwarded": self._last.get(o.key),
                    "error": self._errors.get(o.key)}
            for o, target in self._wired
        }

    async def async_added_to_hass(self) -> None:
        last = await self.async_get_last_state()
        if last is not None and last.state == STATE_ON:
            self._attr_is_on = True
            self._start()

    async def async_will_remove_from_hass(self) -> None:
        self._stop()

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._attr_is_on = True
        self._start()
        await self._forward(force=True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Stop forwarding. The wired entities keep their last value."""
        self._stop()
        self._attr_is_on = False
        self.async_write_ha_state()

    def _start(self) -> None:
        self._stop()
        live = self._entry.runtime_data.live
        if live is not None:
            self._unsub = live.listen(self._changed)
        self._last.clear()  # forward everything once (again)
        self.async_write_ha_state()

    def _stop(self) -> None:
        if self._unsub is not None:
            self._unsub()
            self._unsub = None

    @callback
    def _changed(self) -> None:
        self.hass.async_create_task(self._forward(force=False))

    def _values(self) -> dict[str, Any]:
        live = self._entry.runtime_data.live
        control = block_control(self._entry.runtime_data.data, self._data) or {}
        states = control.get("states") or {}
        values = {}
        for output, _ in self._wired:
            uuid = states.get(output.state)
            raw = live.values.get(uuid) if live is not None and uuid else None
            values[output.key] = output_value(output, raw)
        return values

    async def _forward(self, force: bool) -> None:
        """Copy changed (or, forced, all) known values. Unknown values are not copied."""
        if not self._attr_is_on:
            return
        values = self._values()
        for output, target in self._wired:
            value = values.get(output.key)
            if value is None or (not force and self._last.get(output.key) == value):
                continue
            self._last[output.key] = value
            domain, service, data = forward_call(output, value, target, self.hass.states.get(target))
            try:
                await self.hass.services.async_call(domain, service, data, blocking=True)
            except (HomeAssistantError, ValueError) as err:
                if self._errors.get(output.key) != str(err):
                    _LOGGER.warning("Forwarding %s to %s failed: %s", output.key, target, err)
                self._errors[output.key] = str(err)
            else:
                self._errors[output.key] = None
        self.async_write_ha_state()


class TaggedSyncSwitch(SyncSwitch):
    """Send the tagged entities' states to their virtual inputs while on (off by default)."""

    _attr_translation_key = "sync_tagged"

    def __init__(self, entry: LoxoneBlockBuilderConfigEntry, subentry: ConfigSubentry) -> None:
        self._entry = entry
        self._subentry_id = subentry.subentry_id
        self._data = dict(subentry.data)
        self._definition = None
        self._items = dict(self._data.get(CONF_ITEMS) or {})
        self._sync = TaggedSync("Loxone sync")
        self._attr_unique_id = f"{subentry.subentry_id}_sync"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, subentry.subentry_id)})
        self._attr_is_on = False
        self._unsubs: list[Any] = []
        self._lock = asyncio.Lock()
        self._resolved = False
        self._was_connected = False

    async def async_added_to_hass(self) -> None:
        self._sync = self._build_sync()
        await super().async_added_to_hass()
        # An entity renamed in Home Assistant: follow its new entity ID.
        self.async_on_remove(self.hass.bus.async_listen(
            er.EVENT_ENTITY_REGISTRY_UPDATED, self._registry_updated
        ))

    @callback
    def _registry_updated(self, event: Event) -> None:
        if event.data.get("action") != "update" or "entity_id" not in (event.data.get("changes") or {}):
            return
        if any(item.entity_id == event.data["old_entity_id"] for item in self._sync.inputs) \
                and self._attr_is_on:
            self.hass.async_create_task(self._start())
        elif not self._attr_is_on:
            self._sync = self._build_sync()

    def _build_sync(self):
        return TaggedSync.from_items(self.hass, self._items)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Per entity (by its current entity ID): virtual input, last value sent, error."""
        return {item.entity_id or item.key: item.summary() for item in self._sync.inputs}

