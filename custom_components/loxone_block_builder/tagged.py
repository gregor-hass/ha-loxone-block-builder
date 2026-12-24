"""Entities tagged "Loxone sync": which virtual input each gets, and its value.

Tag an entity with the Home Assistant label "Loxone sync" (the integration creates the
label). The "Loxone sync" dialog makes one virtual input per tagged entity in the
Virtual Inputs list (on no page), and its switch sends the entity's state there.

Only the entity's state is sent, never its attributes. Text states cannot be sent:
the Miniserver's virtual inputs take numbers (analog) or on/off (digital).
"""

from __future__ import annotations

from typing import Any

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import label_registry as lr

LABEL_NAME = "Loxone sync"
SUBENTRY_TYPE = "tagged"
CONF_ITEMS = "items"  # registry ID -> {"entity_id", "name", "kind", "uuid"}
DIGITAL = "digital"
ANALOG = "analog"

# Digital (on/off): the states sent as 1. Every other known state is sent as 0.
DIGITAL_ON: dict[str, set[str]] = {
    "binary_sensor": {"on"},
    "switch": {"on"},
    "input_boolean": {"on"},
    "light": {"on"},
    "fan": {"on"},
    "siren": {"on"},
    "humidifier": {"on"},
    "remote": {"on"},
    "automation": {"on"},
    "script": {"on"},
    "schedule": {"on"},
    "calendar": {"on"},
    "update": {"on"},
    "lock": {"locked"},
    "cover": {"open", "opening"},
    "valve": {"open", "opening"},
    "device_tracker": {"home"},
    "person": {"home"},
}

# Analog (numbers): the state, as a number, in the entity's own unit (no conversion).
ANALOG_DOMAINS = {"sensor", "number", "input_number", "counter", "zone", "todo"}

# Sensors whose state is a text, time or date.
TEXT_SENSOR_CLASSES = {"enum", "timestamp", "date"}

# Not mappable, and why (shown in the dialog).
NOT_MAPPABLE: dict[str, str] = {
    "select": "a choice (text)",
    "input_select": "a choice (text)",
    "text": "text",
    "input_text": "text",
    "climate": "its state is the HVAC mode (text); attributes are not sent",
    "water_heater": "its state is the operation mode (text)",
    "media_player": "its state is the playback state (text)",
    "alarm_control_panel": "its state is the alarm state (text)",
    "vacuum": "its state is text",
    "lawn_mower": "its state is text",
    "weather": "its state is the condition (text)",
    "sun": "its state is text",
    "timer": "its state is text",
    "date": "a date",
    "time": "a time",
    "datetime": "a date and time",
    "input_datetime": "a date or time",
    "button": "a button has no state to send",
    "input_button": "a button has no state to send",
    "event": "an event has no lasting state",
    "scene": "a scene has no state to send",
    "camera": "a picture",
    "image": "a picture",
    "tts": "no state to send",
    "stt": "no state to send",
    "conversation": "no state to send",
    "notify": "no state to send",
}


def classify(state: State | None, entity_id: str) -> tuple[str | None, str]:
    """(DIGITAL, ANALOG or None, a short reason) for one entity."""
    domain = entity_id.split(".", 1)[0]
    if domain in DIGITAL_ON:
        return DIGITAL, "on/off"
    if domain in ANALOG_DOMAINS:
        if domain == "sensor" and state is not None:
            device_class = state.attributes.get("device_class")
            if device_class in TEXT_SENSOR_CLASSES:
                return None, f"a {device_class} sensor (text)"
            numeric = _number(state.state) is not None
            if not numeric and not state.attributes.get("unit_of_measurement") \
                    and not state.attributes.get("state_class") \
                    and state.state not in (STATE_UNKNOWN, STATE_UNAVAILABLE):
                return None, "its state is text"
        unit = state.attributes.get("unit_of_measurement") if state is not None else None
        return ANALOG, f"number{f' ({unit})' if unit else ''}"
    return None, NOT_MAPPABLE.get(domain, "this kind of entity is not supported")


def _number(text: str) -> float | None:
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def value_of(kind: str, state: State | None) -> float | None:
    """The value sent for a state, or None (unknown, unavailable, not usable)."""
    if state is None or state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE, ""):
        return None
    if kind == DIGITAL:
        domain = state.entity_id.split(".", 1)[0]
        return 1.0 if state.state in DIGITAL_ON.get(domain, {"on"}) else 0.0
    return _number(state.state)


async def async_ensure_label(hass: HomeAssistant) -> str:
    """The "Loxone sync" label's ID; created when it does not exist yet."""
    registry = lr.async_get(hass)
    for label in registry.async_list_labels():
        if label.name.casefold() == LABEL_NAME.casefold():
            return label.label_id
    return registry.async_create(
        LABEL_NAME, icon="mdi:sync",
        description="Loxone Block Builder sends these entities to virtual inputs on the Miniserver",
    ).label_id


def label_id(hass: HomeAssistant) -> str | None:
    for label in lr.async_get(hass).async_list_labels():
        if label.name.casefold() == LABEL_NAME.casefold():
            return label.label_id
    return None


def tagged_entities(hass: HomeAssistant) -> list[er.RegistryEntry]:
    """Registry entries carrying the label, by entity ID."""
    lid = label_id(hass)
    if lid is None:
        return []
    return sorted(er.async_entries_for_label(er.async_get(hass), lid), key=lambda e: e.entity_id)


def display_name(hass: HomeAssistant, entry: er.RegistryEntry) -> str:
    state = hass.states.get(entry.entity_id)
    name = state.attributes.get("friendly_name") if state is not None else None
    return (name or entry.name or entry.original_name or entry.entity_id).strip()


def current_entity_id(hass: HomeAssistant, registry_id: str, fallback: str = "") -> str:
    """The entity ID today (it can be renamed; the registry ID stays)."""
    entry = er.async_get(hass).async_get(registry_id)
    return entry.entity_id if entry is not None else fallback


def summary_rows(hass: HomeAssistant, items: dict[str, Any]) -> list[str]:
    rows = []
    for registry_id, item in items.items():
        entity_id = current_entity_id(hass, registry_id, item.get("entity_id", ""))
        rows.append(f"- `{entity_id}` → **{item['name']}** ({item['kind']})")
    return rows
