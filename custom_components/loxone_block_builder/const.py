"""Constants for Loxone Block Builder."""

import json
from datetime import timedelta
from pathlib import Path

DOMAIN = "loxone_block_builder"

DEFAULT_PORT = 443

STRUCTURE_FILE_PATH = "/data/LoxAPP3.json"

# The structure file only changes when a new program is uploaded.
UPDATE_INTERVAL = timedelta(minutes=10)

# Shown at the bottom of every dialog page (filled in by code, not by the texts), so a
# missing or old version line shows that the app is still using texts it loaded earlier.
VERSION: str = json.loads((Path(__file__).parent / "manifest.json").read_text())["version"]
