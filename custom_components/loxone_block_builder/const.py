"""Constants for Loxone Block Builder."""

from datetime import timedelta

DOMAIN = "loxone_block_builder"

DEFAULT_PORT = 443

STRUCTURE_FILE_PATH = "/data/LoxAPP3.json"

# The structure file only changes when a new program is uploaded.
UPDATE_INTERVAL = timedelta(minutes=10)
