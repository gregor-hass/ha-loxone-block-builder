"""The "Add Loxone block" dialog (a config subentry flow).

Stores the block as a draft subentry of the Miniserver entry. Nothing is written
to the Miniserver here.
"""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntryState,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)

from .blocks import BLOCK_TYPES, KINDS, BlockDefinition
from .downloads import async_add_download
from .generator import generate
from .miniserver import CannotConnect, InvalidAuth, named_items
from .program import ProgramError
from .program_access import async_check_program, backup_folder
from .program import backup as save_backup

CONF_BLOCK_TYPE = "block_type"
CONF_NAME = "name"
CONF_ROOM = "room"
CONF_CATEGORY = "category"
CONF_INPUTS = "inputs"
CONF_BACKUP_FIRST = "backup_first"
STATUS_DRAFT = "draft"


class BlockSubentryFlow(ConfigSubentryFlow):
    """Add or edit a Loxone block: type, placement, inputs, confirm."""

    def __init__(self) -> None:
        """Initialize."""
        self._data: dict[str, Any] = {}
        self._report: str = ""

    # ---- helpers -------------------------------------------------------

    def _structure(self) -> dict[str, Any] | None:
        entry = self._get_entry()
        if entry.state is not ConfigEntryState.LOADED:
            return None
        coordinator = getattr(entry, "runtime_data", None)
        return getattr(coordinator, "data", None)

    def _definition(self) -> BlockDefinition:
        return BLOCK_TYPES[self._data[CONF_BLOCK_TYPE]]

    @staticmethod
    def _pick(items: list[dict[str, str]], value: str | None) -> dict[str, Any] | None:
        """Turn a select value (a name) into {uuid, name}. Unknown text is a new name."""
        if not value or not value.strip():
            return None
        value = value.strip()
        for item in items:
            if value in (item["name"], item["uuid"]):
                return {"uuid": item["uuid"], "name": item["name"]}
        return {"uuid": None, "name": value}

    def _name_taken(self, name: str) -> bool:
        own_id = (
            self._get_reconfigure_subentry().subentry_id if self.source == "reconfigure" else None
        )
        return any(
            sub.title.casefold() == name.casefold() and sub.subentry_id != own_id
            for sub in self._get_entry().subentries.values()
        )

    # ---- entry points --------------------------------------------------

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Start adding a block."""
        return await self.async_step_block(user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Edit an existing block."""
        self._data = dict(self._get_reconfigure_subentry().data)
        return await self.async_step_block()

    # ---- step 1: type and placement -----------------------------------

    async def async_step_block(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Choose block type, name, room and category."""
        structure = self._structure()
        if structure is None:
            return self.async_abort(reason="not_loaded")
        rooms = named_items(structure, "rooms")
        cats = named_items(structure, "cats")

        errors: dict[str, str] = {}
        if user_input is not None:
            name = user_input[CONF_NAME].strip()
            if not name:
                errors[CONF_NAME] = "name_empty"
            elif self._name_taken(name):
                errors[CONF_NAME] = "name_exists"
            else:
                self._data.update(
                    {
                        CONF_BLOCK_TYPE: user_input[CONF_BLOCK_TYPE],
                        CONF_NAME: name,
                        CONF_ROOM: self._pick(rooms, user_input.get(CONF_ROOM)),
                        CONF_CATEGORY: self._pick(cats, user_input.get(CONF_CATEGORY)),
                    }
                )
                return await self.async_step_inputs()

        def options(items: list[dict[str, str]]) -> list[SelectOptionDict]:
            # The value is the name: a list that accepts typed values shows the
            # value, not the label, so a UUID value would show as a UUID.
            names = dict.fromkeys(i["name"] for i in items if i["name"])
            return [SelectOptionDict(value=n, label=n) for n in names]

        def select(items: list[dict[str, str]]) -> SelectSelector:
            return SelectSelector(
                SelectSelectorConfig(
                    options=options(items), custom_value=True, mode=SelectSelectorMode.DROPDOWN
                )
            )

        type_selector = SelectSelector(
            SelectSelectorConfig(
                options=[SelectOptionDict(value=k, label=d.label) for k, d in BLOCK_TYPES.items()],
                mode=SelectSelectorMode.LIST,
            )
        )
        schema = vol.Schema(
            {
                vol.Required(CONF_BLOCK_TYPE, default="wallbox"): type_selector,
                vol.Required(CONF_NAME): TextSelector(),
                vol.Required(CONF_ROOM): select(rooms),
                vol.Optional(CONF_CATEGORY): select(cats),
            }
        )
        suggested = user_input or {
            CONF_BLOCK_TYPE: self._data.get(CONF_BLOCK_TYPE, "wallbox"),
            CONF_NAME: self._data.get(CONF_NAME, ""),
            CONF_ROOM: _value_of(self._data.get(CONF_ROOM)),
            CONF_CATEGORY: _value_of(self._data.get(CONF_CATEGORY)),
        }
        return self.async_show_form(
            step_id="block",
            data_schema=self.add_suggested_values_to_schema(
                schema, {k: v for k, v in suggested.items() if v}
            ),
            errors=errors,
        )

    # ---- step 2: map inputs to entities --------------------------------

    async def async_step_inputs(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Pick a Home Assistant entity for each block input."""
        definition = self._definition()
        errors: dict[str, str] = {}

        if user_input is not None:
            for block_input in definition.inputs:
                entity_id = user_input.get(block_input.key)
                if not entity_id:
                    continue
                state = self.hass.states.get(entity_id)
                units = KINDS[block_input.kind]["units"]
                if state is None:
                    errors[block_input.key] = "entity_not_found"
                elif units and state.attributes.get("unit_of_measurement") not in units:
                    errors[block_input.key] = "wrong_unit"
            if not errors:
                self._data[CONF_INPUTS] = {
                    i.key: user_input[i.key] for i in definition.inputs if user_input.get(i.key)
                }
                return await self.async_step_confirm()

        fields: dict[Any, Any] = {}
        for block_input in definition.inputs:
            kind = KINDS[block_input.kind]
            config = EntitySelectorConfig(domain=kind["domains"])
            if kind["device_class"]:
                config = EntitySelectorConfig(
                    domain=kind["domains"], device_class=kind["device_class"]
                )
            marker = vol.Required if block_input.required else vol.Optional
            fields[marker(block_input.key)] = EntitySelector(config)
        schema = vol.Schema(fields)
        suggested = user_input or self._data.get(CONF_INPUTS, {})
        return self.async_show_form(
            step_id="inputs",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
            description_placeholders={"block": definition.label},
        )

    # ---- step 3: confirm ----------------------------------------------

    async def async_step_confirm(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Show the draft. Next: generate the changed program as a download."""
        if user_input is not None:
            self._data["status"] = STATUS_DRAFT
            return await self.async_step_backup()
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({}),
            description_placeholders={"summary": summary(self.hass, self._data)},
        )

    async def async_step_backup(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Ask whether to back up the program before generating the change."""
        if user_input is not None:
            self._report = await self._generate(user_input[CONF_BACKUP_FIRST])
            return await self.async_step_result()
        return self.async_show_form(
            step_id="backup",
            data_schema=vol.Schema({vol.Required(CONF_BACKUP_FIRST, default=True): bool}),
        )

    async def async_step_result(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Show checks and download links; finishing saves the draft."""
        if user_input is not None:
            if self.source == "reconfigure":
                return self.async_update_and_abort(
                    self._get_entry(),
                    self._get_reconfigure_subentry(),
                    title=self._data[CONF_NAME],
                    data=self._data,
                )
            return self.async_create_entry(title=self._data[CONF_NAME], data=self._data)
        return self.async_show_form(
            step_id="result",
            data_schema=vol.Schema({}),
            description_placeholders={"report": self._report},
        )

    async def _generate(self, backup_first: bool) -> str:
        """Download, optionally back up, generate and check. Returns markdown."""
        entry = self._get_entry()
        definition = self._definition()
        lines: list[str] = []
        try:
            name, raw, check, xml = await async_check_program(self.hass, dict(entry.data))
        except (CannotConnect, InvalidAuth, ProgramError) as err:
            return f"❌ Could not read the program from the Miniserver: {err}"
        if backup_first:
            if xml is None or not check.ok:
                return "❌ The current program failed a check, so no backup and no change:\n" + "\n".join(
                    f"- {p}" for p in check.problems
                )
            files = await self.hass.async_add_executor_job(
                save_backup, backup_folder(self.hass), name, raw, xml
            )
            lines.append(f"✅ Backup saved: `{files['project']}`")
        else:
            lines.append("⚠️ No backup made.")

        structure = self._structure() or {}
        template = next(
            (
                (uuid, c)
                for uuid, c in (structure.get("controls") or {}).items()
                if c.get("type") == definition.control_type
            ),
            (None, {}),
        )
        room = self._data.get(CONF_ROOM) or {}
        cat = self._data.get(CONF_CATEGORY) or {}
        result = await self.hass.async_add_executor_job(
            lambda: generate(
                raw,
                control_type=definition.control_type,
                template_uuid=template[0],
                template_room=template[1].get("room"),
                template_cat=template[1].get("cat"),
                name=self._data[CONF_NAME],
                room_uuid=room.get("uuid"),
                cat_uuid=cat.get("uuid"),
            )
        )
        if result.added:
            lines.append("**Added:** " + ", ".join(result.added))
        lines.append("**Checks:** " + " ".join(
            f"{'✅' if ok else '❌'} {label}" for label, ok in result.checks.items()
        ))
        lines += [f"⚠️ {w}" for w in result.warnings]
        if not result.ok:
            lines += [f"❌ {p}" for p in result.problems]
            lines.append("\nNo program was generated. The draft is still saved when you finish.")
            return "\n\n".join(lines)
        safe = "".join(ch if ch.isalnum() else "_" for ch in self._data[CONF_NAME])
        project_url = async_add_download(self.hass, f"{safe}.Loxone", result.project)
        archive_url = async_add_download(self.hass, f"{safe}_sps_new.zip", result.archive)
        lines.append(
            f"**Download:** [{safe}.Loxone]({project_url}) (open in Loxone Config) · "
            f"[{safe}_sps_new.zip]({archive_url}) (archive). Links work for 30 minutes."
        )
        lines.append(
            "Nothing was sent to the Miniserver. The files contain your Loxone users and "
            "passwords: keep them private."
        )
        return "\n\n".join(lines)


def _value_of(item: dict[str, Any] | None) -> str | None:
    if not item:
        return None
    return item.get("name")


def summary(hass, data: dict[str, Any]) -> str:
    """Markdown summary of a block draft, with unit conversions."""
    definition = BLOCK_TYPES[data[CONF_BLOCK_TYPE]]
    room = (data.get(CONF_ROOM) or {}).get("name", "-")
    if data.get(CONF_ROOM) and not data[CONF_ROOM].get("uuid"):
        room += " (new room)"
    cat = (data.get(CONF_CATEGORY) or {}).get("name", "-")
    lines = [
        f"**{definition.label}: {data[CONF_NAME]}**",
        f"Room: {room} · Category: {cat}",
        "",
    ]
    for block_input in definition.inputs:
        entity_id = data.get(CONF_INPUTS, {}).get(block_input.key)
        if not entity_id:
            lines.append(f"- {block_input.loxone} ({block_input.label}): not used")
            continue
        kind = KINDS[block_input.kind]
        unit = ""
        state = hass.states.get(entity_id)
        source_unit = state.attributes.get("unit_of_measurement") if state else None
        if kind["target_unit"] and source_unit:
            unit = (
                f", {source_unit}"
                if source_unit == kind["target_unit"]
                else f", {source_unit} → {kind['target_unit']}"
            )
        lines.append(f"- {block_input.loxone} ({block_input.label}): `{entity_id}`{unit}")
    return "\n".join(lines)
