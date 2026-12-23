"""Upload readiness check: read-only, clear results (made-up hosts and logins)."""

from __future__ import annotations

import ftplib

import pytest

from custom_components.loxone_block_builder.preflight import (
    FAIL,
    OK,
    Preflight,
    address_check,
    ftp_checks,
    host_name,
    program_check,
    report,
    state_check,
)

READ_ONLY = {"connect", "auth", "login", "prot_p", "cwd", "nlst", "quit"}


class FakeFTP:
    """Records every call; anything that could write is not even defined."""

    calls: list[str] = []
    files = ["/prog/sps_0001_20260101120000.zip", "/prog/sps_0001_20260101120000.LoxCC"]
    refuse_login = False
    refuse_connect = False
    refuse_tls = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        FakeFTP.calls.append("quit")

    def connect(self, host, port, timeout):
        FakeFTP.calls.append("connect")
        if FakeFTP.refuse_connect:
            raise ConnectionRefusedError("refused")

    def auth(self):
        FakeFTP.calls.append("auth")
        if FakeFTP.refuse_tls:
            raise ftplib.error_perm("534 TLS not available")

    def prot_p(self):
        FakeFTP.calls.append("prot_p")

    def login(self, user, password):
        FakeFTP.calls.append("login")
        if FakeFTP.refuse_login:
            raise ftplib.error_perm("530 Login incorrect")

    def cwd(self, path):
        FakeFTP.calls.append("cwd")

    def nlst(self):
        FakeFTP.calls.append("nlst")
        return list(FakeFTP.files)


@pytest.fixture(autouse=True)
def _reset():
    FakeFTP.calls = []
    FakeFTP.files = list(FakeFTP.files[:2])
    FakeFTP.refuse_login = FakeFTP.refuse_connect = FakeFTP.refuse_tls = False


def _run():
    return ftp_checks("https://192.0.2.10:443", "user", "secret", ftp_class=FakeFTP)


def test_ftp_ready_and_read_only() -> None:
    checks = _run()
    assert [c.label for c in checks] == [
        "FTP reachable", "FTP encryption", "FTP login", "FTP /prog listing", "No pending upload"
    ]
    assert all(c.status == OK for c in checks)
    assert set(FakeFTP.calls) <= READ_ONLY
    # TLS comes before the login, so the password never goes over plain FTP.
    assert FakeFTP.calls.index("auth") < FakeFTP.calls.index("login") < FakeFTP.calls.index("prot_p")


def test_ftp_pending_upload_fails() -> None:
    FakeFTP.files = [*FakeFTP.files, "/prog/sps_new.zip"]
    checks = _run()
    assert checks[-1].label == "No pending upload" and checks[-1].status == FAIL


def test_ftp_off_is_explained() -> None:
    FakeFTP.refuse_connect = True
    (check,) = _run()
    assert check.status == FAIL and "16.1" in check.detail


def test_ftp_wrong_login() -> None:
    FakeFTP.refuse_login = True
    checks = _run()
    assert checks[-1].label == "FTP login" and checks[-1].status == FAIL


@pytest.mark.parametrize(
    ("host", "status"),
    [
        ("192.168.1.20", OK),
        ("https://10.0.0.5:443", OK),
        ("dns.loxonecloud.com/504F00000000", FAIL),
        ("8.8.8.8", FAIL),
    ],
)
def test_address(host: str, status: str) -> None:
    assert address_check(host).status == status


def test_address_resolves_names() -> None:
    fake = lambda name, port: [(0, 0, 0, "", ("192.168.1.20", 0))]  # noqa: E731
    assert address_check("miniserver.local", resolve=fake).status == OK
    # Loxone's local HTTPS name resolves to the local IP: local (made-up serial).
    local = "https://192-168-1-20.504f00000000.dyndns.loxonecloud.com"
    check = address_check(local, resolve=fake)
    assert check.status == OK and "192.168.1.20" in check.detail
    public = lambda name, port: [(0, 0, 0, "", ("8.8.8.8", 0))]  # noqa: E731
    assert address_check(local, resolve=public).status == FAIL
    assert host_name("https://miniserver.local:8443/") == "miniserver.local"


def test_state() -> None:
    assert state_check(b'{"LL": {"control": "dev/sps/state", "value": "5", "Code": "200"}}').status == OK
    bad = state_check(b'{"LL": {"control": "dev/sps/state", "value": "7", "Code": "200"}}')
    assert bad.status == FAIL and "error" in bad.detail
    assert state_check(b"<html>").status == FAIL


def test_program_and_report() -> None:
    check, name = program_check(b"-rw 123 Jan 01 12:00 sps_0001_20260101120000.zip\n")
    result = Preflight([check])
    assert check.status == OK and name
    text = report(result)
    assert "Ready" in text and "read-only" in text
    result.add("FTP reachable", FAIL, "off")
    assert "Not ready" in report(result)


def test_ftp_without_tls_is_refused_before_login() -> None:
    FakeFTP.refuse_tls = True
    checks = _run()
    assert checks[-1].label == "FTP encryption" and checks[-1].status == FAIL
    assert "login" not in FakeFTP.calls
