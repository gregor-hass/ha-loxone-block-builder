"""Upload a changed program to the Miniserver (FTPS).

Called only by apply.py, which runs only from the block dialog's explicit "Upload and
restart the Miniserver now" page after the owner ticked its confirmation box.

Method follows the smartmacherei Loxone-Integration (Apache-2.0, see NOTICE):
FTPS (FTP with TLS, which the Miniserver requires) to its local address, upload under a temporary name, read it
back and compare, rename to sps_new.zip, then GET /jdev/sps/restart and wait
until /jdev/sps/state reports 5 (running).
"""

from __future__ import annotations

import hashlib
import io

from .ftps import MiniserverFTPS, make_context

STATE_RUNNING = 5
# Documented /jdev/sps/state values (Loxone Web Services).
SPS_STATES = {
    0: "no status", 1: "booting", 2: "program loaded", 3: "PLC started",
    4: "Loxone Link started", 5: "running", 6: "change", 7: "error", 8: "update running",
}



def upload_program(
    host: str, username: str, password: str, archive: bytes, port: int = 21, verify_ssl: bool = True
) -> None:
    """Put the archive on the Miniserver as /prog/sps_new.zip, verified by read-back."""
    expected = hashlib.sha256(archive).hexdigest()
    temporary = f"sps_new_{expected[:8]}.tmp"
    with MiniserverFTPS(context=make_context(verify_ssl)) as ftp:  # the Miniserver requires TLS
        ftp.connect(host, port, timeout=30)
        ftp.auth()
        ftp.login(username, password)
        ftp.prot_p()
        ftp.cwd("/prog")
        if any(name.lower().startswith("sps_new.") for name in ftp.nlst()):
            raise RuntimeError("A pending sps_new file is already on the Miniserver")
        ftp.storbinary(f"STOR {temporary}", io.BytesIO(archive))
        received = bytearray()
        ftp.retrbinary(f"RETR {temporary}", received.extend)
        if hashlib.sha256(received).hexdigest() != expected:
            ftp.delete(temporary)
            raise RuntimeError("Uploaded file does not match; upload removed")
        ftp.rename(temporary, "sps_new.zip")
