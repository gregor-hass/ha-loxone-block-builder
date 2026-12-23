"""Live connection to the Miniserver over its websocket (written for this project).

Protocol as documented by Loxone ("Communicating with the Miniserver", token
authentication since firmware 10.2):

1. GET /jdev/sys/getPublicKey (no login), open ws(s)://<host>/ws/rfc6455 with the
   subprotocol "remotecontrol".
2. Key exchange: a random AES-256 key and IV, RSA-encrypted (PKCS#1 v1.5) with the
   Miniserver's public key: jdev/sys/keyexchange/<base64>.
3. jdev/sys/getkey2/<user> gives a key, a salt and the hash algorithm. The password
   is hashed with the salt, then HMAC'ed with the key.
4. jdev/sys/getjwt/<hash>/<user>/2/<client uuid>/<client name>, sent AES-encrypted
   (jdev/sys/enc/...). Permission 2 is a short-lived web token; it is killed again
   when the connection is closed (jdev/sys/killtoken).
5. jdev/sps/enablebinstatusupdate: the Miniserver sends every state now and each
   change later, as binary event tables. A keepalive every 60 s keeps it open.

The one write is send_io(): jdev/sps/io/<uuid>/<value>, a value for a virtual input.
Only the value sync calls it, only for the virtual inputs the tool generated for a
block, and only while that block's sync switch is on. Nothing else is sent besides the
login, keepalive and logout.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import struct
from collections.abc import Callable
from typing import Any
from urllib.parse import quote, urlsplit

import aiohttp
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.serialization import load_pem_public_key

from .miniserver import InvalidAuth, base_url

_LOGGER = logging.getLogger(__name__)

CLIENT_UUID = "6c0a3e9a-5b8e-4c2a-9d41-0b1c0f3e7a11"  # identifies this tool on the Miniserver
CLIENT_NAME = "Loxone Block Builder"
TOKEN_PERMISSION_WEB = 2
KEEPALIVE_SECONDS = 60
RESPONSE_TIMEOUT = 15

# Message header (8 bytes): 0x03, identifier, info flags, reserved, payload length.
HEADER = struct.Struct("<BBBBI")
ID_TEXT, ID_FILE, ID_VALUES, ID_TEXTS, ID_DAYTIMER, ID_OUT_OF_SERVICE, ID_KEEPALIVE, ID_WEATHER = range(8)
FLAG_ESTIMATED = 0x01


class LoxoneError(Exception):
    """The Miniserver refused a step, or answered something unexpected."""


def format_uuid(raw: bytes) -> str:
    """Loxone's 16-byte UUID as text: 8-4-4-16 hex digits."""
    d1, d2, d3 = struct.unpack_from("<IHH", raw)
    return f"{d1:08x}-{d2:04x}-{d3:04x}-{raw[8:16].hex()}"


def parse_values(payload: bytes) -> dict[str, float]:
    """Value event table: (UUID, double) pairs of 24 bytes."""
    out = {}
    for offset in range(0, len(payload) - len(payload) % 24, 24):
        out[format_uuid(payload[offset:offset + 16])] = struct.unpack_from("<d", payload, offset + 16)[0]
    return out


def parse_texts(payload: bytes) -> dict[str, str]:
    """Text event table: UUID, icon UUID, length, text padded to 4 bytes."""
    out = {}
    offset = 0
    while offset + 36 <= len(payload):
        key = format_uuid(payload[offset:offset + 16])
        (length,) = struct.unpack_from("<I", payload, offset + 32)
        start = offset + 36
        out[key] = payload[start:start + length].decode("utf-8", "replace")
        offset = start + length + (-length % 4)
    return out


def ll_value(text: str) -> tuple[str, Any]:
    """Code and value of an {"LL": {...}} answer."""
    data = json.loads(text)
    ll = data.get("LL", {}) if isinstance(data, dict) else {}
    code = str(ll.get("Code", ll.get("code", "")))
    return code, ll.get("value")


def load_public_key(text: str):
    """The Miniserver sends its RSA public key wrapped as a "CERTIFICATE"."""
    body = (
        text.replace("-----BEGIN CERTIFICATE-----", "")
        .replace("-----END CERTIFICATE-----", "")
        .replace("\n", "").replace("\r", "").strip()
    )
    lines = [body[i:i + 64] for i in range(0, len(body), 64)]
    pem = "-----BEGIN PUBLIC KEY-----\n" + "\n".join(lines) + "\n-----END PUBLIC KEY-----\n"
    return load_pem_public_key(pem.encode())


def hash_credentials(user: str, password: str, key_hex: str, salt: str, alg: str) -> str:
    """HMAC(key, user:HASH(password:salt).upper()), as getkey2 describes it."""
    digest = hashlib.sha256 if alg.upper() == "SHA256" else hashlib.sha1
    pw_hash = digest(f"{password}:{salt}".encode()).hexdigest().upper()
    return hmac.new(bytes.fromhex(key_hex), f"{user}:{pw_hash}".encode(), digest).hexdigest()


def hash_token(token: str, key_hex: str, alg: str) -> str:
    """HMAC(key, token), for refreshing or killing a token."""
    digest = hashlib.sha256 if alg.upper() == "SHA256" else hashlib.sha1
    return hmac.new(bytes.fromhex(key_hex), token.encode(), digest).hexdigest()


class Session:
    """AES session key for encrypted commands."""

    def __init__(self) -> None:
        self.key = os.urandom(32)
        self.iv = os.urandom(16)

    def exchange_command(self, public_key) -> str:
        session_key = f"{self.key.hex()}:{self.iv.hex()}".encode()
        cipher = public_key.encrypt(session_key, padding.PKCS1v15())
        return f"jdev/sys/keyexchange/{base64.b64encode(cipher).decode()}"

    def encrypt_command(self, command: str) -> str:
        """jdev/sys/enc/<cipher> with a random salt (AES-256-CBC, zero padding)."""
        plain = f"salt/{os.urandom(2).hex()}/{command}".encode()
        plain += b"\0" * (-len(plain) % 16)
        encryptor = Cipher(algorithms.AES(self.key), modes.CBC(self.iv)).encryptor()
        cipher = encryptor.update(plain) + encryptor.finalize()
        # URL-encode "+" and "=", keep "/" (as clients known to work with the Miniserver do).
        return "jdev/sys/enc/" + quote(base64.b64encode(cipher).decode())


class LoxoneWebsocket:
    """One live connection; reconnects by itself until stopped."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        port: int,
        username: str,
        password: str,
        verify_ssl: bool = True,
        on_values: Callable[[dict[str, Any]], None] | None = None,
        on_status: Callable[[str, str | None], None] | None = None,
    ) -> None:
        self._http = session
        self._base = base_url(host, port)
        self._user = username
        self._password = password
        self._ssl = bool(verify_ssl)
        self._on_values = on_values or (lambda values: None)
        self._on_status = on_status or (lambda status, detail: None)
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._responses: asyncio.Queue[str] = asyncio.Queue()
        self._command_lock = asyncio.Lock()  # one command at a time: answers come in order
        self._token: str | None = None
        self._stopped = False
        self.status = "disconnected"
        self.detail: str | None = None

    def _set_status(self, status: str, detail: str | None = None) -> None:
        self.status, self.detail = status, detail
        self._on_status(status, detail)

    async def run(self) -> None:
        """Connect, log in, receive states; on failure wait and try again."""
        delay = 5
        while not self._stopped:
            try:
                await self._connect_and_listen()
                delay = 5
            except InvalidAuth as err:
                self._set_status("login_refused", str(err))
                delay = 300  # do not hammer the Miniserver with a wrong login
            except (aiohttp.ClientError, asyncio.TimeoutError, LoxoneError, OSError, ValueError) as err:
                self._set_status("disconnected", f"{type(err).__name__}: {err}")
            if self._stopped:
                break
            await asyncio.sleep(delay)
            delay = min(delay * 2, 300)
        self._set_status("stopped")

    async def stop(self) -> None:
        """Log out (kill the token) and close."""
        self._stopped = True
        ws = self._ws
        if ws is not None and not ws.closed:
            try:
                if self._token:
                    key, _, alg = await self._getkey2()
                    await self._command(f"jdev/sys/killtoken/{hash_token(self._token, key, alg)}/{quote(self._user, safe='')}")
            except Exception:  # noqa: BLE001 - closing anyway
                pass
            await ws.close()

    async def _connect_and_listen(self) -> None:
        public_key = await self._public_key()
        parts = urlsplit(self._base)
        scheme = "wss" if parts.scheme == "https" else "ws"
        url = f"{scheme}://{parts.netloc}/ws/rfc6455"
        self._set_status("connecting")
        async with self._http.ws_connect(
            url, protocols=("remotecontrol",), ssl=self._ssl, max_msg_size=0,
        ) as ws:
            self._ws = ws
            self._responses = asyncio.Queue()
            reader = asyncio.create_task(self._read(ws))
            keepalive: asyncio.Task | None = None
            try:
                await self._login(public_key)
                code, _ = ll_value(await self._command("jdev/sps/enablebinstatusupdate"))
                if code != "200":
                    raise LoxoneError(f"Status updates refused (code {code})")
                self._set_status("connected")
                keepalive = asyncio.create_task(self._keepalive(ws))
                await reader
            finally:
                for task in (reader, keepalive):
                    if task is None:
                        continue
                    if not task.done():
                        task.cancel()
                    elif not task.cancelled():
                        task.exception()  # retrieved: the closed connection is expected here
                self._ws = None
                self._token = None

    async def _public_key(self):
        async with self._http.get(
            self._base + "/jdev/sys/getPublicKey", ssl=self._ssl,
            timeout=aiohttp.ClientTimeout(total=RESPONSE_TIMEOUT),
        ) as resp:
            if resp.status != 200:
                raise LoxoneError(f"HTTP {resp.status} for the public key")
            if str(resp.url).split("/jdev/")[0] != self._base:  # Cloud DNS redirects
                self._base = str(resp.url).split("/jdev/")[0]
            code, value = ll_value(await resp.text())
        if code != "200" or not value:
            raise LoxoneError("No public key")
        return load_public_key(str(value))

    async def _login(self, public_key) -> None:
        session = Session()
        code, _ = ll_value(await self._command(session.exchange_command(public_key)))
        if code != "200":
            raise LoxoneError(f"Key exchange refused (code {code})")
        key, salt, alg = await self._getkey2()
        credentials = hash_credentials(self._user, self._password, key, salt, alg)
        command = (
            f"jdev/sys/getjwt/{credentials}/{quote(self._user, safe='')}/{TOKEN_PERMISSION_WEB}/"
            f"{CLIENT_UUID}/{quote(CLIENT_NAME, safe='')}"
        )
        code, value = ll_value(await self._command(session.encrypt_command(command)))
        if code in ("401", "403", "400"):
            raise InvalidAuth(f"Login refused (code {code})")
        if code != "200" or not isinstance(value, dict) or "token" not in value:
            raise LoxoneError(f"No token (code {code})")
        self._token = value["token"]

    async def _getkey2(self) -> tuple[str, str, str]:
        code, value = ll_value(await self._command(f"jdev/sys/getkey2/{quote(self._user, safe='')}"))
        if code in ("401", "403", "400", "404"):
            raise InvalidAuth(f"User refused (code {code})")
        if code != "200" or not isinstance(value, dict):
            raise LoxoneError(f"getkey2 failed (code {code})")
        return value["key"], value.get("salt", ""), value.get("hashAlg", "SHA1")

    async def _command(self, command: str) -> str:
        """Send one text command and wait for its text answer."""
        async with self._command_lock:
            if self._ws is None:
                raise LoxoneError("Not connected")
            await self._ws.send_str(command)
            return await asyncio.wait_for(self._responses.get(), RESPONSE_TIMEOUT)

    async def send_io(self, target: str, value: str) -> None:
        """WRITE one value to a virtual input over the open connection.

        Only for the value sync (see the module docstring). Raises LoxoneError when not
        connected or when the Miniserver does not answer with code 200.
        """
        if self.status != "connected":
            raise LoxoneError(f"Live connection is {self.status}")
        try:
            answer = await self._command(f"jdev/sps/io/{quote(target, safe='')}/{quote(value, safe='')}")
        except (asyncio.TimeoutError, aiohttp.ClientError, ConnectionError) as err:
            raise LoxoneError(f"No answer: {err}") from err
        code, text = ll_value(answer)
        if code != "200":
            raise LoxoneError(f"Miniserver answered code {code or '?'}: {text or ''}")

    async def _keepalive(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        while not ws.closed:
            await asyncio.sleep(KEEPALIVE_SECONDS)
            await ws.send_str("keepalive")

    async def _read(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        """Header, then payload; text payloads are answers, binary ones events."""
        expected: int | None = None
        async for msg in ws:
            if msg.type == aiohttp.WSMsgType.BINARY:
                data: bytes = msg.data
                if len(data) == HEADER.size and data[0] == 0x03:
                    _, ident, info, _, _length = HEADER.unpack(data)
                    if info & FLAG_ESTIMATED:
                        continue  # the exact header follows
                    if ident == ID_OUT_OF_SERVICE:
                        raise LoxoneError("Miniserver is going out of service (restart or update)")
                    expected = None if ident == ID_KEEPALIVE else ident
                    continue
                if expected == ID_VALUES:
                    self._on_values(parse_values(data))
                elif expected == ID_TEXTS:
                    self._on_values(parse_texts(data))
                expected = None
            elif msg.type == aiohttp.WSMsgType.TEXT:
                expected = None
                await self._responses.put(msg.data)
            elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                break
        raise LoxoneError("Connection closed by the Miniserver")

