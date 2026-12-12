"""One-time download links for generated programs, shown in the dialog.

Files stay in memory for 30 minutes. The link is signed by Home Assistant, so
only someone logged in to this Home Assistant can create it, and it expires.
"""

from __future__ import annotations

from datetime import timedelta
from http import HTTPStatus
import secrets
import time

from aiohttp import web

from homeassistant.components.http import HomeAssistantView
from homeassistant.components.http.auth import async_sign_path
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.http import KEY_HASS

from .const import DOMAIN

LIFETIME = timedelta(minutes=30)
_KEY = f"{DOMAIN}_downloads"


@callback
def async_register(hass: HomeAssistant) -> None:
    """Register the download view once."""
    if _KEY in hass.data:
        return
    hass.data[_KEY] = {}
    hass.http.register_view(ProgramDownloadView())


@callback
def async_add_download(hass: HomeAssistant, filename: str, data: bytes) -> str:
    """Keep data for download and return a signed relative URL."""
    store: dict = hass.data.setdefault(_KEY, {})
    now = time.monotonic()
    for token in [t for t, (_, _, exp) in store.items() if exp < now]:
        store.pop(token)
    token = secrets.token_urlsafe(16)
    store[token] = (filename, data, now + LIFETIME.total_seconds())
    return async_sign_path(hass, f"/api/{DOMAIN}/download/{token}", LIFETIME)


class ProgramDownloadView(HomeAssistantView):
    """Serve a generated file once it was registered."""

    url = f"/api/{DOMAIN}/download/{{token}}"
    name = f"api:{DOMAIN}:download"
    requires_auth = True

    async def get(self, request: web.Request, token: str) -> web.StreamResponse:
        """Return the file as an attachment."""
        hass: HomeAssistant = request.app[KEY_HASS]
        item = hass.data.get(_KEY, {}).get(token)
        if item is None or item[2] < time.monotonic():
            return web.Response(status=HTTPStatus.NOT_FOUND, text="Link expired")
        filename, data, _ = item
        return web.Response(
            body=data,
            content_type="application/octet-stream",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
