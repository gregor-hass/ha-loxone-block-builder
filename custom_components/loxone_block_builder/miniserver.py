"""Client for the Loxone Miniserver.

Reads only: the structure file and program files (GET). Values for the sync go over
the live connection (loxws.LoxoneWebsocket.send_io). Nothing here uploads a program or
restarts the Miniserver.
"""

from __future__ import annotations

import asyncio
from typing import Any

import aiohttp

from .const import STRUCTURE_FILE_PATH


class CannotConnect(Exception):
    """The Miniserver could not be reached."""


class InvalidAuth(Exception):
    """The Miniserver rejected the username or password."""


def base_url(host: str, port: int) -> str:
    """Build the base URL from a host (with or without scheme) and a port."""
    host = host.strip().rstrip("/")
    if host.startswith(("http://", "https://")):
        scheme, rest = host.split("://", 1)
    else:
        scheme, rest = ("https" if port == 443 else "http"), host
    default_port = 443 if scheme == "https" else 80
    hostpart = rest.split("/", 1)[0]
    if port != default_port and ":" not in hostpart:
        hostpart = f"{hostpart}:{port}"
    return f"{scheme}://{hostpart}"


async def fetch_structure(
    session: aiohttp.ClientSession,
    host: str,
    port: int,
    username: str,
    password: str,
    verify_ssl: bool = True,
) -> dict[str, Any]:
    """Download and parse the structure file."""
    url = base_url(host, port) + STRUCTURE_FILE_PATH
    try:
        async with session.get(
            url,
            auth=aiohttp.BasicAuth(username, password),
            ssl=bool(verify_ssl),
            timeout=aiohttp.ClientTimeout(total=30),
        ) as resp:
            if resp.status in (401, 403):
                raise InvalidAuth(f"HTTP {resp.status}")
            if resp.status != 200:
                raise CannotConnect(f"HTTP {resp.status} from {url}")
            data = await resp.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
        raise CannotConnect(str(err)) from err
    if not isinstance(data, dict) or "msInfo" not in data:
        raise CannotConnect("Response is not a Loxone structure file")
    return data


async def fetch_bytes(
    session: aiohttp.ClientSession,
    host: str,
    port: int,
    username: str,
    password: str,
    path: str,
    verify_ssl: bool = True,
    max_size: int = 64 * 1024 * 1024,
) -> bytes:
    """GET a path from the Miniserver and return the body. Read-only."""
    url = base_url(host, port) + path
    try:
        async with session.get(
            url,
            auth=aiohttp.BasicAuth(username, password),
            ssl=bool(verify_ssl),
            timeout=aiohttp.ClientTimeout(total=120),
        ) as resp:
            if resp.status in (401, 403):
                raise InvalidAuth(f"HTTP {resp.status} for {path}")
            if resp.status != 200:
                raise CannotConnect(f"HTTP {resp.status} for {path}")
            expected = resp.content_length
            if expected is not None and expected > max_size:
                raise CannotConnect(f"Response for {path} is too large")
            # Read to the end: one read() returns only what has arrived so far.
            data = bytearray()
            async for chunk in resp.content.iter_chunked(64 * 1024):
                data += chunk
                if len(data) > max_size:
                    raise CannotConnect(f"Response for {path} is too large")
    except (aiohttp.ClientError, asyncio.TimeoutError) as err:
        raise CannotConnect(str(err)) from err
    if expected is not None and len(data) != expected:
        raise CannotConnect(
            f"Download of {path} was incomplete: {len(data):,} of {expected:,} bytes"
        )
    return bytes(data)


def named_items(structure: dict[str, Any], key: str) -> list[dict[str, str]]:
    """Return rooms or categories (key 'rooms' or 'cats') as a sorted name/uuid list."""
    items = structure.get(key) or {}
    result = [
        {"name": item.get("name", ""), "uuid": item.get("uuid", uuid)}
        for uuid, item in items.items()
    ]
    return sorted(result, key=lambda item: item["name"].casefold())


def controls_of_type(structure: dict[str, Any], control_type: str) -> list[dict[str, Any]]:
    """Return the controls (blocks) of one type, for example 'Wallbox2'.

    Each item has name, uuid, room and category (uuid and name) and, under
    'structure', the block's complete entry from the structure file (states,
    details, sub-controls). That entry holds UUIDs and settings only, no login.
    """
    controls = structure.get("controls") or {}
    rooms = structure.get("rooms") or {}
    cats = structure.get("cats") or {}
    return [
        {
            "name": c.get("name", ""),
            "uuid": uuid,
            "room": c.get("room"),
            "room_name": (rooms.get(c.get("room")) or {}).get("name"),
            "cat": c.get("cat"),
            "cat_name": (cats.get(c.get("cat")) or {}).get("name"),
            "structure": c,
        }
        for uuid, c in controls.items()
        if c.get("type") == control_type
    ]


