"""The "Loxone sync" dialog: virtual inputs for entities tagged "Loxone sync".

One per Miniserver. Page 1 lists the tagged entities, which input type each gets (and
which cannot be mapped), with a Loxone name per entity (the entity keeps its own
name). Then the same pages as the block dialog: summary, backup, generate, result and
the ONE writing page "Upload and restart the Miniserver now" (only with its box
ticked).
"""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import SubentryFlowResult
from homeassistant.helpers.selector import TextSelector

from .block_flow import CONF_NAME, STATUS_DRAFT, BlockSubentryFlow
from .generator import GenerateResult, TaggedInput, tag
from .tagged import (
    ANALOG,
    CONF_ITEMS,
    LABEL_NAME,
    SUBENTRY_TYPE,
    async_ensure_label,
    classify,
    current_entity_id,
    display_name,
    summary_rows,
    tagged_entities,
)

TITLE = "Loxone sync"
MAX_NAME = 63


class TaggedSubentryFlow(BlockSubentryFlow):
    """Create (or rename) virtual inputs for the tagged entities."""

    def __init__(self) -> None:
        super().__init__()
        self._pending: dict[str, dict[str, Any]] = {}  # registry ID -> item, before uuids

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        if any(s.subentry_type == SUBENTRY_TYPE for s in self._get_entry().subentries.values()):
            return self.async_abort(reason="already_configured")
        self._data = {CONF_NAME: TITLE, CONF_ITEMS: {}, "status": STATUS_DRAFT}
        return await self.async_step_entities()

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        self._data = dict(self._get_reconfigure_subentry().data)
        return await self.async_step_entities()

    # ---- page 1: tagged entities and their Loxone names -----------------

    def _scan(self) -> tuple[list[tuple[Any, str, str]], list[tuple[str, str]]]:
        """(mappable [(registry entry, kind, reason)], not mappable [(entity ID, reason)])."""
        mappable, not_mappable = [], []
        for entry in tagged_entities(self.hass):
            kind, reason = classify(self.hass.states.get(entry.entity_id), entry.entity_id)
            if kind is None:
                not_mappable.append((entry.entity_id, reason))
            else:
                mappable.append((entry, kind, reason))
        return mappable, not_mappable

    async def async_step_entities(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        await async_ensure_label(self.hass)
        mappable, not_mappable = self._scan()
        known = self._data.get(CONF_ITEMS) or {}
        if not mappable and not known:
            return self.async_abort(
                reason="no_tagged",
                description_placeholders={"label": LABEL_NAME, "skipped": _skipped(not_mappable)},
            )
        errors: dict[str, str] = {}
        if user_input is not None:
            names = {e.entity_id: (user_input.get(e.entity_id) or "").strip() for e, _, _ in mappable}
            seen: dict[str, str] = {}
            for entity_id, name in names.items():
                if not name or len(name) > MAX_NAME or "/" in name:
                    errors[entity_id] = "bad_name"
                elif name.casefold() in seen:
                    errors[entity_id] = "duplicate_name"
                seen.setdefault(name.casefold(), entity_id)
            if not errors:
                self._pending = {
                    e.id: {
                        "entity_id": e.entity_id,
                        "name": names[e.entity_id],
                        "kind": kind,
                        "uuid": (known.get(e.id) or {}).get("uuid")
                        if (known.get(e.id) or {}).get("kind") == kind else None,
                    }
                    for e, kind, _ in mappable
                }
                return await self.async_step_confirm()
        schema = vol.Schema({vol.Required(e.entity_id): TextSelector() for e, _, _ in mappable})
        suggested = user_input or {
            e.entity_id: (known.get(e.id) or {}).get("name") or display_name(self.hass, e)
            for e, _, _ in mappable
        }
        rows = [f"- `{e.entity_id}` → **{kind}** ({reason})" for e, kind, reason in mappable]
        dropped = [
            f"- `{current_entity_id(self.hass, rid, item.get('entity_id', ''))}` "
            f"(**{item['name']}**)"
            for rid, item in known.items() if rid not in {e.id for e, _, _ in mappable}
        ]
        return self.async_show_form(
            step_id="entities",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
            description_placeholders={
                "label": LABEL_NAME,
                "mapped": "\n".join(rows) or "- none",
                "skipped": _skipped(not_mappable),
                "dropped": (
                    "**No longer tagged** (no longer synced; their virtual inputs stay in "
                    "Loxone, delete them there if unused):\n" + "\n".join(dropped)
                    if dropped else ""
                ),
            },
        )

    # ---- hooks for the shared pages -------------------------------------

    def _summary(self) -> str:
        new = [i for i in self._pending.values() if not i.get("uuid")]
        return "\n".join([
            f"**{len(self._pending)} tagged entities → virtual inputs** in the Virtual Inputs "
            "list of the Miniserver program (on no page, nothing connected):",
            *summary_rows(self.hass, self._pending),
            "",
            f"{len(new)} new; the others exist already (renamed if their name changed).",
        ])

    async def _change(self, raw: bytes) -> GenerateResult:
        items = [
            TaggedInput(rid, item["name"], item["kind"] == ANALOG, item.get("uuid"))
            for rid, item in self._pending.items()
        ]
        result, uuids = await self.hass.async_add_executor_job(tag, raw, items)
        if result.ok or result.checks.get("nothing_to_change"):
            self._data[CONF_ITEMS] = {
                rid: {**item, "uuid": uuids.get(rid, item.get("uuid"))}
                for rid, item in self._pending.items()
            }
        return result

    def _nothing_to_change(self) -> tuple[str, str]:
        return (
            "Nothing to change: every tagged entity has its virtual input",
            "All virtual inputs exist with these names. There is nothing to upload.",
        )

    def _ready_headline(self) -> str:
        return "Changed program ready: virtual inputs for the tagged entities"

    def _app_note(self) -> str:
        return (
            "ℹ️ Turn on **Sync tagged entities to Loxone** (on the Loxone sync device) to "
            "send the values. The virtual inputs are on no page: use them in Loxone Config "
            "from the Virtual Inputs list."
        )


def _skipped(not_mappable: list[tuple[str, str]]) -> str:
    if not not_mappable:
        return ""
    return "**Tagged but cannot be mapped** (not synced):\n" + "\n".join(
        f"- `{entity_id}`: {reason}" for entity_id, reason in not_mappable
    )
