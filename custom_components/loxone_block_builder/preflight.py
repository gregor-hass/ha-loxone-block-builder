"""Upload readiness check (preflight). READ-ONLY.

Answers "could an upload work right now?" without writing anything:

- the address is on the local network (FTP does not go through Cloud DNS),
- the Miniserver answers and reports its state (/jdev/sps/state) and firmware,
- FTP is reachable, the login works and /prog can be listed (USER, PASS, CWD, NLST, QUIT
  only; FTP is off by default since firmware 16.1),
- no pending sps_new file is waiting there,
- which program is current (an upload must later refuse if it changed since generating).
"""

from __future__ import annotations

import ftplib
import ipaddress
import json
import socket
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from .deploy import SPS_STATES, STATE_RUNNING
from .program import ProgramError, newest_archive

FTP_PORT = 21
# Loxone's Cloud DNS redirect service (dns.loxonecloud.com/<serial>) goes through the
# internet. Names like <ip-with-dashes>.<serial>.dyndns.loxonecloud.com are different:
# they resolve to the local IP (for a valid HTTPS certificate), so they are looked up.
CLOUD_HOSTS = ("dns.loxonecloud.com",)

OK, WARN, FAIL = "ok", "warn", "fail"


@dataclass
class Check:
    """One line of the report."""

    label: str
    status: str  # OK, WARN or FAIL
    detail: str


@dataclass
class Preflight:
    """The result: ready only if no check failed."""

    checks: list[Check] = field(default_factory=list)
    program: str | None = None

    @property
    def ready(self) -> bool:
        return bool(self.checks) and all(c.status != FAIL for c in self.checks)

    def add(self, label: str, status: str, detail: str) -> None:
        self.checks.append(Check(label, status, detail))


def host_name(host: str) -> str:
    """The bare host name or IP from what the user entered (scheme and port removed)."""
    host = host.strip()
    if "://" not in host:
        host = "//" + host
    return urlsplit(host).hostname or ""


def address_check(host: str, resolve=socket.getaddrinfo) -> Check:
    """Local network or not. Blocking (may resolve a name): run in an executor."""
    label = "Local address"
    name = host_name(host)
    if not name:
        return Check(label, FAIL, "No host configured")
    if name.lower().rstrip(".") in CLOUD_HOSTS:
        return Check(label, FAIL, "The address is Loxone Cloud DNS; an upload needs the local address")
    try:
        addresses = [ipaddress.ip_address(name)]
    except ValueError:
        try:
            addresses = [ipaddress.ip_address(info[4][0]) for info in resolve(name, None)]
        except (OSError, ValueError) as err:
            return Check(label, FAIL, f"The name does not resolve: {err}")
    if addresses and all(a.is_private or a.is_link_local for a in addresses):
        shown = ", ".join(sorted({str(a) for a in addresses}))
        detail = "The Miniserver is on the local network" + (f" ({name} → {shown})" if shown != name else "")
        return Check(label, OK, detail)
    return Check(label, FAIL, "The address is not on the local network; an upload needs the local address")


def jdev_value(raw: bytes) -> str:
    """The value of a /jdev/... answer ({"LL": {"value": ..., "Code": "200"}})."""
    data: Any = json.loads(raw.decode("utf-8", "replace"))
    ll = data.get("LL", {}) if isinstance(data, dict) else {}
    code = str(ll.get("Code", ll.get("code", "")))
    if code and code != "200":
        raise ValueError(f"Miniserver answered code {code}")
    if "value" not in ll:
        raise ValueError("No value in the answer")
    return str(ll["value"])


def state_check(raw: bytes) -> Check:
    """Miniserver state from /jdev/sps/state; it must be running (5)."""
    label = "Miniserver state"
    try:
        state = int(float(jdev_value(raw)))
    except (ValueError, TypeError) as err:
        return Check(label, FAIL, f"Unreadable answer: {err}")
    text = SPS_STATES.get(state, f"unknown ({state})")
    if state == STATE_RUNNING:
        return Check(label, OK, f"{state} = {text}")
    return Check(label, FAIL, f"{state} = {text}; an upload needs state 5 (running)")


def ftp_checks(host: str, username: str, password: str, port: int = FTP_PORT, ftp_class=None) -> list[Check]:
    """Log in over FTP and list /prog. Only USER, PASS, CWD, NLST, QUIT. Blocking."""
    checks: list[Check] = []
    name = host_name(host)
    try:
        with (ftp_class or ftplib.FTP)() as ftp:
            ftp.connect(name, port, timeout=15)
            checks.append(Check("FTP reachable", OK, f"Port {port} answers"))
            ftp.login(username, password)
            checks.append(Check("FTP login", OK, "Accepted"))
            ftp.cwd("/prog")
            files = ftp.nlst()
    except ftplib.error_perm as err:
        if not checks or checks[-1].label != "FTP login":
            checks.append(Check("FTP login", FAIL, f"Refused: {err}"))
        else:
            checks.append(Check("FTP /prog listing", FAIL, f"Refused: {err}"))
        return checks
    except (OSError, EOFError, ftplib.Error) as err:
        if not checks:
            checks.append(Check(
                "FTP reachable", FAIL,
                f"No FTP on port {port} ({err}). Since firmware 16.1 FTP is off by default; "
                "switch it on in Loxone Config (Miniserver settings) if uploads should work.",
            ))
        else:
            checks.append(Check("FTP", FAIL, f"Connection broke off: {err}"))
        return checks
    names = [f.rsplit("/", 1)[-1] for f in files]
    checks.append(Check("FTP /prog listing", OK, f"{len(names)} files"))
    pending = [n for n in names if n.lower().startswith("sps_new")]
    if pending:
        checks.append(Check(
            "No pending upload", FAIL,
            f"{', '.join(pending)} is waiting in /prog; the Miniserver loads it at its next restart",
        ))
    else:
        checks.append(Check("No pending upload", OK, "No sps_new file in /prog"))
    return checks


def program_check(listing: bytes) -> tuple[Check, str | None]:
    """The current program from /dev/fslist/prog."""
    try:
        name = newest_archive(listing.decode("utf-8", "replace"))
    except ProgramError as err:
        return Check("Current program", FAIL, str(err)), None
    return Check("Current program", OK, f"{name}; an upload will refuse if this changes after generating"), name


def report(result: Preflight) -> str:
    """Markdown for the notification."""
    icon = {OK: "✅", WARN: "⚠️", FAIL: "❌"}
    head = (
        "## ✅ Ready for an upload" if result.ready else "## ❌ Not ready for an upload"
    )
    lines = [head, ""]
    lines += [f"- {icon[c.status]} **{c.label}**: {c.detail}" for c in result.checks]
    lines += [
        "",
        "🔒 This was a read-only check: nothing was written to the Miniserver and it was "
        "not restarted. Uploading is still switched off in this version.",
        "",
        "Note: FTP sends the login unencrypted; use it only on your local network.",
    ]
    return "\n".join(lines)
