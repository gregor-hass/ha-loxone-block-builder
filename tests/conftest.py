"""Shared fixtures. All data here is made up; no real installation details."""

from __future__ import annotations

from unittest.mock import patch

import pytest

STRUCTURE = {
    "msInfo": {"serialNr": "TEST0000SERIAL", "msName": "Test Miniserver"},
    "rooms": {
        "room-carport": {"name": "Carport", "uuid": "room-carport"},
        "room-garage": {"name": "Garage", "uuid": "room-garage"},
    },
    "cats": {"cat-energy": {"name": "Energy", "uuid": "cat-energy"}},
    "controls": {
        "aaaaaaaa-0000-0040-ffffffffffffffff": {"name": "Wallbox", "type": "Wallbox2", "room": "room-carport", "cat": "cat-energy"}
    },
}

LOGIN = {
    "host": "https://miniserver.example",
    "port": 443,
    "username": "user",
    "password": "secret",
    "verify_ssl": True,
}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Load custom_components/ in every test."""
    yield


@pytest.fixture
def mock_fetch():
    """Fake the only Miniserver request (GET LoxAPP3.json)."""
    with (
        patch(
            "custom_components.loxone_block_builder.coordinator.fetch_structure",
            return_value=STRUCTURE,
        ) as fetch,
        patch(
            "custom_components.loxone_block_builder.config_flow.fetch_structure",
            return_value=STRUCTURE,
        ),
        # No live connection in these tests (tests/test_loxws.py covers it).
        patch("custom_components.loxone_block_builder.loxws.LoxoneWebsocket.run", _no_run),
        patch("custom_components.loxone_block_builder.loxws.LoxoneWebsocket.stop", _no_run),
    ):
        yield fetch


async def _no_run(self) -> None:
    return None
