"""FTP over TLS (explicit FTPS, "AUTH TLS") to the Miniserver.

The Miniserver refuses plain FTP ("421 ... Please reconnect using TLS"). The control
connection is secured with AUTH TLS before the login, the data connection with
PROT P. Servers like this one usually require the data connection to reuse the TLS
session of the control connection, which Python's ftplib does not do by itself.
"""

from __future__ import annotations

import ftplib
import ssl


def make_context(verify_ssl: bool) -> ssl.SSLContext:
    """TLS settings: verify the certificate unless the user switched that off."""
    context = ssl.create_default_context()
    if not verify_ssl:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    return context


class MiniserverFTPS(ftplib.FTP_TLS):
    """FTP_TLS whose data connections reuse the control connection's TLS session."""

    def ntransfercmd(self, cmd, rest=None):  # noqa: D102 - ftplib API
        conn, size = ftplib.FTP.ntransfercmd(self, cmd, rest)
        if self._prot_p:
            conn = self.context.wrap_socket(
                conn, server_hostname=self.host, session=self.sock.session
            )
        return conn, size
