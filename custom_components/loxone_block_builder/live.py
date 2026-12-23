"""Live states from the Miniserver (pushed over the websocket), for the entities."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_USERNAME, CONF_VERIFY_SSL
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .loxws import LoxoneWebsocket


class LiveStates:
    """Latest value per state UUID, and who wants to hear about changes."""

    def __init__(self, hass: HomeAssistant, data: dict[str, Any]) -> None:
        self.values: dict[str, Any] = {}
        self._listeners: list[Callable[[], None]] = []
        self._hass = hass
        self.client = LoxoneWebsocket(
            async_get_clientsession(hass), data[CONF_HOST], data[CONF_PORT],
            data[CONF_USERNAME], data[CONF_PASSWORD], data.get(CONF_VERIFY_SSL, True),
            on_values=self._values, on_status=self._status,
        )

    @property
    def status(self) -> str:
        return self.client.status

    @property
    def detail(self) -> str | None:
        return self.client.detail

    @callback
    def listen(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call listener on every change; returns the function that stops it."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    def _values(self, values: dict[str, Any]) -> None:
        self.values.update(values)
        self._notify()

    def _status(self, status: str, detail: str | None) -> None:
        if status != "connected":
            self.values.clear()  # stale once the connection is gone; resent on reconnect
        self._notify()
