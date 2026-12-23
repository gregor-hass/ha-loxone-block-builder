"""Downloads from the Miniserver are read to the end."""

from __future__ import annotations

import aiohttp
import pytest
from aiohttp import web

from custom_components.loxone_block_builder.miniserver import CannotConnect, fetch_bytes

BIG = bytes(range(256)) * 4000  # 1 MB, arrives in many chunks


async def _server(aiohttp_server, body: bytes, length: int | None = None):
    async def handler(request: web.Request) -> web.StreamResponse:
        resp = web.StreamResponse()
        if length is not None:
            resp.content_length = length
        await resp.prepare(request)
        for i in range(0, len(body), 16 * 1024):
            await resp.write(body[i : i + 16 * 1024])
        return resp

    app = web.Application()
    app.router.add_get("/dev/fsget/prog/x.zip", handler)
    return await aiohttp_server(app)


async def test_reads_whole_body(aiohttp_server, socket_enabled) -> None:
    server = await _server(aiohttp_server, BIG, len(BIG))
    async with aiohttp.ClientSession() as session:
        data = await fetch_bytes(
            session, f"http://{server.host}", server.port, "u", "p", "/dev/fsget/prog/x.zip"
        )
    assert data == BIG


async def test_too_large_is_refused(aiohttp_server, socket_enabled) -> None:
    server = await _server(aiohttp_server, BIG)
    async with aiohttp.ClientSession() as session:
        with pytest.raises(CannotConnect, match="too large"):
            await fetch_bytes(
                session, f"http://{server.host}", server.port, "u", "p",
                "/dev/fsget/prog/x.zip", max_size=100_000,
            )

