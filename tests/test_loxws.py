"""Live connection: login, state events, read-only (a fake Miniserver, made-up IDs)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import struct
from urllib.parse import unquote

import aiohttp
import pytest
from aiohttp import web
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from custom_components.loxone_block_builder.loxws import (
    HEADER,
    ID_TEXT,
    ID_TEXTS,
    ID_VALUES,
    LoxoneWebsocket,
    format_uuid,
    parse_texts,
    parse_values,
)

MODE = "0f000001-0002-0003-0405060708090a0b"
MODES = "0f000001-0002-0004-0405060708090a0b"
USER, PASSWORD = "user", "secret"
KEY_HEX = b"made-up-hmac-key".hex()
SALT = "0a1b2c3d"


def raw_uuid(text: str) -> bytes:
    d1, d2, d3, rest = text.split("-")
    return struct.pack("<IHH", int(d1, 16), int(d2, 16), int(d3, 16)) + bytes.fromhex(rest)


def value_table(values: dict[str, float]) -> bytes:
    return b"".join(raw_uuid(k) + struct.pack("<d", v) for k, v in values.items())


def text_table(texts: dict[str, str]) -> bytes:
    out = b""
    for key, text in texts.items():
        data = text.encode()
        out += raw_uuid(key) + bytes(16) + struct.pack("<I", len(data)) + data + b"\0" * (-len(data) % 4)
    return out


def test_uuid_and_tables() -> None:
    assert format_uuid(raw_uuid(MODE)) == MODE
    assert parse_values(value_table({MODE: 2.0, MODES: 99.0})) == {MODE: 2.0, MODES: 99.0}
    texts = {MODES: '[{"id":1,"name":"Solar"}]', MODE: "abc"}
    assert parse_texts(text_table(texts)) == texts


class FakeMiniserver:
    """Checks every login step for real and records what the client sends."""

    def __init__(self) -> None:
        self.private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.received: list[str] = []
        self.aes: tuple[bytes, bytes] | None = None
        self.password = PASSWORD

    def public_key_text(self) -> str:
        der = self.private.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        # The Miniserver wraps it as a "certificate", without line breaks.
        return f"-----BEGIN CERTIFICATE-----{base64.b64encode(der).decode()}-----END CERTIFICATE-----"

    def expected_hash(self) -> str:
        pw = hashlib.sha256(f"{self.password}:{SALT}".encode()).hexdigest().upper()
        return hmac.new(bytes.fromhex(KEY_HEX), f"{USER}:{pw}".encode(), hashlib.sha256).hexdigest()

    def decrypt(self, cipher_b64: str) -> str:
        key, iv = self.aes
        decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
        plain = decryptor.update(base64.b64decode(unquote(cipher_b64))) + decryptor.finalize()
        text = plain.rstrip(b"\0").decode()
        assert text.startswith("salt/")
        return text.split("/", 2)[2]

    def answer(self, command: str) -> tuple[str, object]:
        if command.startswith("jdev/sys/keyexchange/"):
            session = self.private.decrypt(
                base64.b64decode(command[len("jdev/sys/keyexchange/"):]), padding.PKCS1v15()
            ).decode()
            key_hex, iv_hex = session.split(":")
            self.aes = (bytes.fromhex(key_hex), bytes.fromhex(iv_hex))
            return "200", "ok"
        if command == f"jdev/sys/getkey2/{USER}":
            return "200", {"key": KEY_HEX, "salt": SALT, "hashAlg": "SHA256"}
        if command.startswith("jdev/sys/enc/"):
            inner = self.decrypt(command[len("jdev/sys/enc/"):])
            self.received.append(inner)
            parts = inner.split("/")
            if parts[:3] == ["jdev", "sys", "getjwt"] and parts[3] == self.expected_hash():
                assert parts[5] == "2"  # short-lived web token
                return "200", {"token": "tok", "key": "k", "validUntil": 1}
            return "401", "denied"
        if command == "jdev/sps/enablebinstatusupdate":
            return "200", "1"
        if command.startswith("jdev/sys/killtoken/"):
            return "200", "ok"
        if command.startswith("jdev/sps/io/"):
            return ("200", "3.7") if command.split("/")[3] == "good-id" else ("500", "no")
        return "400", "unknown"

    async def handle_key(self, request: web.Request) -> web.Response:
        return web.json_response({"LL": {"control": "x", "value": self.public_key_text(), "Code": "200"}})

    async def handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(protocols=("remotecontrol",))
        await ws.prepare(request)
        async for msg in ws:
            command = msg.data
            self.received.append(command)
            if command == "keepalive":
                continue
            code, value = self.answer(command)
            text = json.dumps({"LL": {"control": command, "value": value, "Code": code}})
            await ws.send_bytes(HEADER.pack(3, ID_TEXT, 0, 0, len(text)))
            await ws.send_str(text)
            if command == "jdev/sps/enablebinstatusupdate":
                values = value_table({MODE: 2.0})
                await ws.send_bytes(HEADER.pack(3, ID_VALUES, 0, 0, len(values)))
                await ws.send_bytes(values)
                texts = text_table({MODES: '[{"id":1,"name":"Solar"},{"id":2,"name":"Fast"}]'})
                await ws.send_bytes(HEADER.pack(3, ID_TEXTS, 0, 0, len(texts)))
                await ws.send_bytes(texts)
        return ws


async def _start(aiohttp_server, fake: FakeMiniserver):
    app = web.Application()
    app.router.add_get("/jdev/sys/getPublicKey", fake.handle_key)
    app.router.add_get("/ws/rfc6455", fake.handle_ws)
    return await aiohttp_server(app)


async def _wait(predicate, timeout=5.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        assert asyncio.get_running_loop().time() < deadline, "timed out"
        await asyncio.sleep(0.01)


async def test_login_and_states(aiohttp_server, socket_enabled) -> None:
    fake = FakeMiniserver()
    server = await _start(aiohttp_server, fake)
    values: dict = {}
    async with aiohttp.ClientSession() as session:
        client = LoxoneWebsocket(
            session, f"http://{server.host}", server.port, USER, PASSWORD, on_values=values.update
        )
        task = asyncio.create_task(client.run())
        await _wait(lambda: MODES in values)
        assert client.status == "connected"
        assert values[MODE] == 2.0 and "Fast" in values[MODES]
        await client.stop()
        await asyncio.wait_for(task, 5)
    # Read-only: only login, status updates and logout; never a control command.
    plain = [c for c in fake.received if not c.startswith("jdev/sys/enc/")]
    assert not any(c.startswith("jdev/sps/io") for c in fake.received)
    assert plain[0].startswith("jdev/sys/keyexchange/")
    assert f"jdev/sys/getkey2/{USER}" in plain and "jdev/sps/enablebinstatusupdate" in plain
    assert any(c.startswith("jdev/sys/killtoken/") for c in plain)
    assert client.status == "stopped"


async def test_wrong_password_is_reported(aiohttp_server, socket_enabled) -> None:
    fake = FakeMiniserver()
    fake.password = "other"
    server = await _start(aiohttp_server, fake)
    async with aiohttp.ClientSession() as session:
        client = LoxoneWebsocket(session, f"http://{server.host}", server.port, USER, PASSWORD)
        task = asyncio.create_task(client.run())
        await _wait(lambda: client.status == "login_refused")
        await client.stop()
        task.cancel()
    assert "jdev/sps/enablebinstatusupdate" not in fake.received


async def test_send_io_over_the_websocket(aiohttp_server, socket_enabled) -> None:
    """The sync's one write goes over the open connection; errors are reported."""
    from custom_components.loxone_block_builder.loxws import LoxoneError

    fake = FakeMiniserver()
    server = await _start(aiohttp_server, fake)
    async with aiohttp.ClientSession() as session:
        client = LoxoneWebsocket(session, f"http://{server.host}", server.port, USER, PASSWORD)
        with pytest.raises(LoxoneError, match="disconnected"):
            await client.send_io("good-id", "1")  # not connected yet: nothing is sent
        task = asyncio.create_task(client.run())
        await _wait(lambda: client.status == "connected")
        await client.send_io("good-id", "3.7")
        with pytest.raises(LoxoneError, match="code 500"):
            await client.send_io("bad-id", "1")
        await client.stop()
        await asyncio.wait_for(task, 5)
    assert [c for c in fake.received if c.startswith("jdev/sps/io/")] == [
        "jdev/sps/io/good-id/3.7", "jdev/sps/io/bad-id/1",
    ]

