"""The "Add Loxone block" dialog (a config subentry flow).

Stores the block as a subentry of the Miniserver entry. Every page reads only, except
ONE: "Upload and restart the Miniserver now" (step apply). It is reached only by
choosing it explicitly on the result page, and runs only when its confirmation box
is ticked.
"""

from __future__ import annotations

import asyncio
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

from .blocks import (
    BLOCK_TYPES,
    CONF_CHARGING,
    CONTROL_HA,
    CONTROL_LOXONE,
    HA_LIMIT,
    HA_MODE_NAME,
    KINDS,
    MAX_MODES,
    BlockDefinition,
    feeds,
    mode_names,
)
from .const import VERSION
from .downloads import async_add_download
from .apply import Generated, async_apply
from .generator import ValueInput, generate
from .miniserver import CannotConnect, InvalidAuth, named_items
from .program import ProgramError, sha256
from .program_access import async_check_program, backup_folder
from .program import backup as save_backup

CONF_BLOCK_TYPE = "block_type"
CONF_NAME = "name"
CONF_ROOM = "room"
CONF_CATEGORY = "category"
CONF_INPUTS = "inputs"
CONF_BACKUP_FIRST = "backup_first"
CONF_CONFIRM_UPLOAD = "upload_and_restart"
STATUS_DRAFT = "draft"
STATUS_APPLIED = "applied"


class BlockSubentryFlow(ConfigSubentryFlow):
    """Add or edit a Loxone block: type, placement, inputs, confirm."""

    def __init__(self) -> None:
        """Initialize."""
        self._data: dict[str, Any] = {}
        self._report: str = ""
        self._backup_first: bool = True
        self._task: asyncio.Task[str] | None = None
        self._result_shown = False
        self._generated: Generated | None = None
        self._apply_task: asyncio.Task | None = None
        self._applied_report: str = ""

    # ---- every page carries the version line ----------------------------

    def async_show_form(self, **kwargs: Any) -> SubentryFlowResult:
        """Show a form; adds the version placeholder used by every page."""
        kwargs["description_placeholders"] = {
            **(kwargs.get("description_placeholders") or {}), "version": VERSION
        }
        return super().async_show_form(**kwargs)

    def async_show_progress(self, **kwargs: Any) -> SubentryFlowResult:
        """Show a progress page; adds the version placeholder."""
        kwargs["description_placeholders"] = {
            **(kwargs.get("description_placeholders") or {}), "version": VERSION
        }
        return super().async_show_progress(**kwargs)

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
        return await self.async_step_edit()

    async def async_step_edit(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Same form as adding, with its own title and texts."""
        return await self.async_step_block(user_input)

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
            step_id="edit" if self.source == "reconfigure" else "block",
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
                return await self.async_step_charging()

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

    # ---- step 3: charging modes ---------------------------------------

    async def async_step_charging(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Who controls the charging mode: Loxone (the app) or Home Assistant."""
        current = self._data.get(CONF_CHARGING) or {}
        if user_input is not None:
            control = user_input["control"]
            self._data[CONF_CHARGING] = {**current, "control": control}
            if control == CONTROL_HA:
                return await self.async_step_charging_ha()
            return await self.async_step_charging_loxone()
        schema = vol.Schema({
            vol.Required("control", default=current.get("control", CONTROL_LOXONE)): SelectSelector(
                SelectSelectorConfig(
                    options=[CONTROL_LOXONE, CONTROL_HA],
                    mode=SelectSelectorMode.LIST,
                    translation_key="charging_control",
                )
            ),
        })
        return self.async_show_form(step_id="charging", data_schema=schema)

    async def async_step_charging_loxone(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Loxone control: names of modes 1-5 and the name of the mode sensor."""
        current = self._data.get(CONF_CHARGING) or {}
        keys = [f"mode_{n}" for n in range(1, MAX_MODES + 1)]
        errors: dict[str, str] = {}
        if user_input is not None:
            names = [(user_input.get(k) or "").strip() for k in keys]
            while names and not names[-1]:
                names.pop()
            if any(not n for n in names):
                errors["base"] = "mode_gap"
            elif len({n.casefold() for n in names}) != len(names):
                errors["base"] = "mode_duplicate"
            else:
                self._data[CONF_CHARGING] = {
                    "control": CONTROL_LOXONE,
                    "modes": names,
                    "sensor_name": (user_input.get("sensor_name") or "").strip(),
                }
                return await self.async_step_confirm()
        schema = vol.Schema({
            **{vol.Optional(k): TextSelector() for k in keys},
            vol.Required("sensor_name"): TextSelector(),
        })
        suggested = user_input or {
            **{k: n for k, n in zip(keys, current.get("modes") or [])},
            "sensor_name": current.get("sensor_name") or f"{self._data[CONF_NAME]} charging mode",
        }
        return self.async_show_form(
            step_id="charging_loxone",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
        )

    async def async_step_charging_ha(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Home Assistant control: one mode set by logic, power limit from an entity."""
        current = self._data.get(CONF_CHARGING) or {}
        kind = KINDS[HA_LIMIT.kind]
        errors: dict[str, str] = {}
        if user_input is not None:
            state = self.hass.states.get(user_input["limit"])
            if state is None:
                errors["limit"] = "entity_not_found"
            elif state.attributes.get("unit_of_measurement") not in kind["units"]:
                errors["limit"] = "wrong_unit"
            else:
                self._data[CONF_CHARGING] = {
                    "control": CONTROL_HA,
                    "limit": user_input["limit"],
                    "sensor_name": (user_input.get("sensor_name") or "").strip(),
                }
                return await self.async_step_confirm()
        schema = vol.Schema({
            vol.Required("limit"): EntitySelector(EntitySelectorConfig(domain=kind["domains"])),
            vol.Required("sensor_name"): TextSelector(),
        })
        suggested = user_input or {
            "limit": current.get("limit"),
            "sensor_name": current.get("sensor_name") or f"{self._data[CONF_NAME]} charging mode",
        }
        return self.async_show_form(
            step_id="charging_ha",
            data_schema=self.add_suggested_values_to_schema(
                schema, {k: v for k, v in suggested.items() if v}
            ),
            errors=errors,
            description_placeholders={"mode": HA_MODE_NAME},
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
            self._backup_first = user_input[CONF_BACKUP_FIRST]
            self._result_shown = False
            self._generated = None
            return await self.async_step_generate()
        return self.async_show_form(
            step_id="backup",
            data_schema=vol.Schema({vol.Required(CONF_BACKUP_FIRST, default=True): bool}),
        )

    async def async_step_generate(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Read, back up and change the program while a progress page is shown."""
        if self._task is None:
            self._task = self.hass.async_create_task(self._generate(self._backup_first))
        if not self._task.done():
            return self.async_show_progress(
                step_id="generate",
                progress_action="generate",
                progress_task=self._task,
            )
        try:
            self._report = self._task.result()
        except Exception as err:  # noqa: BLE001 - shown to the user, never raised
            self._report = f"❌ Something went wrong while generating: {err}"
        self._task = None
        return self.async_show_progress_done(next_step_id="result")

    def _finish(self) -> SubentryFlowResult:
        if self.source == "reconfigure":
            return self.async_update_and_abort(
                self._get_entry(),
                self._get_reconfigure_subentry(),
                title=self._data[CONF_NAME],
                data=self._data,
            )
        return self.async_create_entry(title=self._data[CONF_NAME], data=self._data)

    async def async_step_result(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Show checks and download links.

        With an uploadable package: a menu, "save the draft only" or "go to the upload
        page". Nothing is uploaded from here.
        """
        if self._generated is not None:
            return self.async_show_menu(
                step_id="result",
                menu_options=["finish", "apply"],
                description_placeholders={"report": self._report, "version": VERSION},
            )
        # Only a submit of this page finishes: when generation ends at once, Home
        # Assistant passes the backup page's answer on to here.
        if user_input is not None and self._result_shown:
            return self._finish()
        self._result_shown = True
        return self.async_show_form(
            step_id="result",
            data_schema=vol.Schema({}),
            description_placeholders={"report": self._report},
        )

    async def async_step_finish(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Save the draft in Home Assistant. Nothing is uploaded."""
        return self._finish()

    # ---- the ONE step that writes to the Miniserver --------------------

    async def async_step_apply(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Upload and restart the Miniserver now: only with the box ticked."""
        if self._generated is None:
            return self._finish()
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get(CONF_CONFIRM_UPLOAD) is True:
                return await self.async_step_applying()
            errors["base"] = "not_confirmed"
        return self.async_show_form(
            step_id="apply",
            data_schema=vol.Schema({vol.Required(CONF_CONFIRM_UPLOAD, default=False): bool}),
            errors=errors,
            description_placeholders={
                "block": self._data[CONF_NAME],
                "program": self._generated.base_name,
            },
        )

    async def async_step_applying(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Run the upload while a progress page is shown."""
        if self._apply_task is None:
            generated, self._generated = self._generated, None  # one upload per generation
            self._apply_task = self.hass.async_create_task(
                async_apply(self.hass, dict(self._get_entry().data), generated)
            )
        if not self._apply_task.done():
            return self.async_show_progress(
                step_id="applying", progress_action="apply", progress_task=self._apply_task
            )
        try:
            outcome = self._apply_task.result()
            lines, ok, written = outcome.lines, outcome.ok, outcome.written
        except Exception as err:  # noqa: BLE001 - shown to the user, never raised
            lines, ok, written = [f"❌ Unexpected error: {err}"], False, True
        self._apply_task = None
        if ok:
            self._data["status"] = STATUS_APPLIED
            head = f"## ✅ Uploaded and running: {self._data[CONF_NAME]} is on the Miniserver"
        elif written:
            head = "## ❌ Upload or restart did not finish"
        else:
            head = "## ❌ Nothing uploaded"
        tail = (
            "🔒 Nothing was written to the Miniserver and it was not restarted."
            if not written else ""
        )
        app_note = (
            "⚠️ **The Loxone app does not show the new block yet.** The app (and Home "
            "Assistant's structure sensors) read a separate structure file, LoxAPP3.json, "
            "which only Loxone Config writes when it saves; the Miniserver does not rebuild "
            "it. The block already runs. To show it in the app: open the project in Loxone "
            "Config (load it from the Miniserver) and save it to the Miniserver once."
            if ok else ""
        )
        self._applied_report = "\n\n".join(
            [head, "**What was done:**", *lines, *([app_note] if app_note else []),
             *([tail] if tail else []),
             "Press **Submit** to save the block in Home Assistant."]
        )
        return self.async_show_progress_done(next_step_id="applied")

    async def async_step_applied(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Show what the upload did; Submit saves the block."""
        if user_input is not None:
            return self._finish()
        return self.async_show_form(
            step_id="applied",
            data_schema=vol.Schema({}),
            description_placeholders={"report": self._applied_report},
        )

    async def _generate(self, backup_first: bool) -> str:
        """Read, optionally back up, generate and check. Returns a markdown report.

        The report always says what was done, what failed and what happens next.
        """
        entry = self._get_entry()
        definition = self._definition()
        block = self._data[CONF_NAME]
        done: list[str] = []
        finish = (
            f"Press **Finish** to save the changes to the draft **{block}** in Home Assistant."
            if self.source == "reconfigure"
            else f"Press **Finish** to save **{block}** as a draft in Home Assistant."
        )
        untouched = "🔒 Nothing was written to the Miniserver and it was not restarted."

        def report(ok: bool, headline: str, *extra: str) -> str:
            parts = [f"## {'✅' if ok else '❌'} {headline}", "**What was done:**", *done, *extra]
            parts += [untouched, finish]
            return "\n\n".join(parts)

        # 1. Read the program (read-only).
        try:
            name, raw, check, xml = await async_check_program(self.hass, dict(entry.data))
        except (CannotConnect, InvalidAuth, ProgramError) as err:
            done.append(f"❌ Reading the program from the Miniserver failed: {err}")
            return report(False, "Program not generated",
                          "Check the connection and try again (Edit the block, then Next).")
        if check.ok:
            done.append(
                f"✅ Read the current program `{name}` from the Miniserver "
                f"({check.size:,} bytes, format {check.format or '?'}, Config version "
                f"{check.config_version or '?'}, {check.objects:,} objects)."
            )
        else:
            done.append(f"❌ Read `{name}` from the Miniserver, but it failed a check:")
            done += [f"- {p}" for p in check.problems]
            done.append("⏭️ No backup and no change were made.")
            return report(False, "Program not generated",
                          "If the newest program is incomplete, open the project in Loxone "
                          "Config and save it to the Miniserver once, then try again.")

        # 2. Back up (optional).
        if backup_first:
            try:
                files = await self.hass.async_add_executor_job(
                    save_backup, backup_folder(self.hass), name, raw, xml
                )
            except (OSError, ProgramError) as err:
                done.append(f"❌ Backup failed: {err}")
                done.append("⏭️ No change was generated, because you asked for a backup first.")
                return report(False, "Program not generated")
            done.append(
                f"✅ Backup saved and read back: `{files['project']}` (open in Loxone Config) "
                f"and `{files['zip']}`."
            )
        else:
            done.append("⚠️ No backup made (you chose to skip it).")

        # 3. Generate and check the changed program (in memory).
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
                control_type=definition.program_type,
                template_uuid=template[0],
                template_room=template[1].get("room"),
                template_cat=template[1].get("cat"),
                name=block,
                room_uuid=room.get("uuid"),
                cat_uuid=cat.get("uuid"),
                value_inputs=[
                    ValueInput(i.connector, i.loxone, analog=i.kind not in ("binary", "constant"))
                    for i, _ in feeds(definition, self._data)
                ],
                modes=mode_names(self._data),
            )
        )
        if result.added:
            done.append(f"✅ Added {len(result.added)} objects: " + ", ".join(result.added))
        passed = [label for label, ok in result.checks.items() if ok]
        failed = [label for label, ok in result.checks.items() if not ok]
        if passed:
            done.append(f"✅ {len(passed)} checks passed: " + ", ".join(passed))
        if failed:
            done.append(f"❌ {len(failed)} checks failed: " + ", ".join(failed))
        done += [f"⚠️ {w}" for w in result.warnings]
        if not result.ok:
            done += [f"❌ {p}" for p in result.problems]
            return report(False, "Program not generated",
                          "No file was made. Your draft is kept.")

        # 4. Offer the files.
        safe = "".join(ch if ch.isalnum() else "_" for ch in block)
        links = [f"[{safe}.Loxone]({async_add_download(self.hass, f'{safe}.Loxone', result.project)}) "
                 "(open in Loxone Config to review)"]
        if result.archive is not None:
            url = async_add_download(self.hass, f"{safe}_sps_new.zip", result.archive)
            links.append(f"[{safe}_sps_new.zip]({url}) (program package)")
            self._generated = Generated(name, sha256(raw), result.archive)
            nxt = (
                "**Next, choose below:**\n"
                "- **Finish**: saves the block in Home Assistant only. Nothing is uploaded; "
                "you can review the .Loxone file in Loxone Config first.\n"
                "- **Upload to the Miniserver**: opens a separate confirmation page. Only "
                "that page uploads the program and restarts the Miniserver, and only when "
                "you tick its box."
            )
        else:
            nxt = (
                f"**Next:** open the .Loxone file in Loxone Config and check the block. "
                f"Uploading from Home Assistant is not possible for this program: the "
                f"Miniserver's current program `{name}` is a plain LoxCC file, not the full "
                "ZIP package an upload needs. Save the project once from Loxone Config to "
                "the Miniserver, then generate again."
            )
        return report(
            True,
            f"Changed program ready: {block} added",
            "**Download (links work for 30 minutes):** " + " · ".join(links),
            "⚠️ The files contain your Loxone users and passwords: keep them private.",
            nxt,
        )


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
    charging = data.get(CONF_CHARGING) or {}
    if charging.get("control") == CONTROL_HA:
        lines += [
            "",
            f"**Charging mode: Home Assistant control.** One mode, \"{HA_MODE_NAME}\", kept on "
            "by logic (input setmode1), so the app cannot choose another one.",
            f"- Power limit (valmode1, kW): `{charging.get('limit')}`",
        ]
    elif charging.get("control") == CONTROL_LOXONE:
        names = charging.get("modes") or []
        lines += [
            "",
            "**Charging mode: Loxone control** (chosen in the Loxone app).",
            "- Modes: " + (", ".join(f"{i}: {n}" for i, n in enumerate(names, 1)) or "kept as built"),
        ]
    if charging.get("sensor_name"):
        lines.append(f"- Home Assistant sensor for the current mode: **{charging['sensor_name']}**")
    return "\n".join(lines)
