# Architecture plan

## Safety rule

Nothing is written to, uploaded to, or restarted on the Miniserver without the owner's
explicit approval of that specific change. There is one Miniserver (a Go Gen 2 in a lived-in
house) and no test unit, so every write is a production change. The apply step will always
show the dry-run diff and wait for a confirm.

## Connection: standalone

The integration has its own Miniserver login, entered in its setup dialog (host, port,
username, password, verify SSL), with a re-login dialog when the password changes. It does
not depend on PyLoxone or any other Loxone integration. Each Miniserver is one config entry.

## Mechanism: custom integration, installed through HACS

The tool is one Home Assistant custom integration, `loxone_block_builder`, in
`custom_components/`. HACS installs and updates it.

Why this and not an add-on:

| Need from the PRD | How the integration covers it |
| --- | --- |
| Works on every HA install type | Integrations run on HA OS, Supervised, Container and Core. Add-ons need HA OS or Supervised. |
| Connect to a Miniserver (host, user, password) | The config flow: one config entry per Miniserver. |
| Wizard: block type, room, name, page, entity mapping | Config subentries: each block is a subentry of the Miniserver entry, added with **Add Loxone block** and its own multi-step dialog with entity pickers. Edit mapping = reconfigure the subentry. |
| Apply now / Apply later | A step in the subentry dialog. Pending blocks are stored in the subentry; a button entity and an action (service) apply them in one upload and one restart. |
| Live sync HA to Loxone | A state listener per mapped entity pushes values to the block's virtual inputs over the Miniserver websocket. |
| Backup, dry run, rollback | Actions (services) on the Miniserver entry. |
| Survive restarts | Config entries, subentries and `homeassistant.helpers.storage`. |

An add-on (or a custom panel) is only needed if the spike shows the program file
cannot be generated or uploaded from plain Python. That is the main thing the spike
must settle.

## Code layout (target)

```
custom_components/loxone_block_builder/
  __init__.py        set up a Miniserver entry
  config_flow.py     Miniserver setup + "Add Loxone block" subentry wizard
  engine/            plain Python, no HA imports, so it can be tested alone
    project.py       download, parse, write the Loxone program
    generator.py     insert virtual inputs and the block from a definition
    deploy.py        backup, upload, restart, rollback
  blocks/            block definitions as data (wallbox.yaml, room_comfort.yaml)
  sync.py            push HA entity states to the virtual inputs
  sensor.py, button.py
```

## Steps

1. **Hello world** (this version): installable through HACS, one sensor.
2. **Connect** (0.3.0): setup dialog asks for the Miniserver login and reads
   `LoxAPP3.json`; sensors show rooms, categories and existing Wallbox blocks. Read-only.
3. **Wizard shell** (0.4.0): "Add Loxone block" subentry with block type, name, room,
   category and entity mapping, saved as a draft; nothing written to Loxone. Block types
   are data in `blocks.py`.
4. **Program read** (0.5.0): download the program archive (`/dev/fslist/prog`,
   `/dev/fsget/prog/…`), check it, back it up; diagnostics extract the hand-built Wallbox
   as a template. Read-only.
5. **Spike**: download the program, add one virtual input, upload, restart, on a test
   Miniserver.
6. **Engine**: Wallbox generation, backup and rollback.
7. **Sync**, then **Apply later**, then **Room Comfort Controller**.

## Generating the program (since 0.5.0-pre.2, download only)

`generator.py` copies the hand-built block of the same type plus the objects wired to it
through connectors (its virtual inputs), gives every copied UUID a new one (references
between the copies follow), swaps the template's room and category IDs for the draft's,
inserts the copies right after the originals (the rest of the XML stays byte for byte),
re-stamps the Document (Date, DateS, NumO) and LoxAPP3.json `lastModified`, then checks:
well-formed XML, no duplicate IDs, every new reference resolves, archive checks, LoxCC
round trip. The dialog offers the result as a download.

Which file is read: `/dev/fslist/prog` lists each saved program as
`sps_<n>_<timestamp>.zip` and often also as `sps_<n>_<timestamp>.LoxCC`. The newest
timestamp wins; of that program the ZIP is preferred (an upload needs the whole package),
else the plain LoxCC is read, which gives the .Loxone download only. A file that is
neither is reported with its size and first bytes. (Up to 0.5.0-pre.3 a non-ZIP could be
picked, giving "Not a valid ZIP archive".)
Downloads are read to the end and checked against the announced length. Up to
0.5.0-pre.4 only the first chunk was read (16 KB of a ZIP), which also gave that error.

Dialog: the backup page leads to a progress page (`async_show_progress`) while the
program is read and changed, then to the result page. The result report always lists
what was done (✅/⚠️/❌ per step), states that nothing was written to the Miniserver and
what Finish saves. Every page ends with the integration version from a placeholder; if
it is missing, the app is showing translations it loaded before an update.

Program format: every `<C>` object carries `V` (the object format, e.g. 174–179); the
Document object's `V` is the Loxone Config version. An untested format is a warning while
the tool only offers downloads; the upload step will require a tested format.

Type names differ between the app and the program: the Loxone app's `Wallbox2` control is
a `<C Type="Wallbox">` object in the program (as in the smartmacherei block table). Each
block type therefore has a `control_type` and a `program_type`. The template is found by
the control's UUID first, then by `program_type`.

Confirmed on a real program (0.5.0-pre.7 run, read-only): a block input is wired as
`<Co K="power"><In Input="<output Co U of the source>"/></Co>`; the Wallbox's virtual
inputs are `PushButton` (Q) and `PushDimmer` (AQ) objects; rooms are `Place` objects inside
the `PlaceCaption` list, categories `Category` inside `CategoryCaption`; `IoData Pr` is
the room and `Cr` the category; each block lists its status IDs in `SpStates`.
Since 0.5.0-pre.8 only connector links count as wires (pre.7 also copied the room and
category lists), status IDs get new IDs like everything else, and the copies are placed
below the lowest object on the template's page (`Py`/`Py2`, since 0.6.0-pre.4; before, just below
the originals, where they could overlap other objects). `tests/test_generator_real_shape.py` covers this layout.

Virtual inputs (direction chosen by the owner: values only, no app controls): Loxone
Config 17 keeps a virtual input in the Periphery tree (`VirtualInCaption`); on the page an
`InputRef` (`Ref` = the input's U, `LinkRefType="71"`) reads its `AQ`/`Q` through `AI`/`I`,
and the block input reads the InputRef's output. Since 0.5.0-pre.9 the copy also gets its
own virtual input (objects an InputRef points to are copied), and diagnostics show the
virtual input under `referenced_objects`.

Since 0.6.0-pre.1 (code first tagged 0.5.0-pre.10, which the Marketplace did not offer) the dialog uses "values mode": only the block is copied, its old input
wiring is dropped, and every mapped input gets a new virtual input (digital for on/off,
analog for kW/kWh/%) plus an InputRef left of the block. A real virtual input has outputs
`Q` and `Qm` and a short name `IName="VI<n>"`; the InputRef reads `AI`<-`Q`, `I`<-`Qm`,
and the block input reads the InputRef's `AQ` (also for digital values). New virtual
inputs are copies of one in the program of the same kind (for digital values a switch,
`Display Type="1"`, first; then "vi ..." names),
with a new `VI<n>`, `Visu="false"` (no control in the app), the block's room and
category, and for analog values `MinVal`/`MaxVal` of +-1e9. The input references are placed in the block's
input order, one row (192) apart, level with the first input they feed (a block's first
input row is 288 below its top) and 960 left of the block, as measured on hand-placed ones. Diagnostics list all virtual
inputs (`virtual_inputs`).

Not known yet, to verify with Loxone Config on the downloaded file: whether copied
virtual inputs need new names/addresses for the Loxone app, whether objects need new
page positions, and whether the Miniserver rebuilds LoxAPP3.json itself.

## Writing the program (prepared in deploy.py, disabled)

Following the method of the smartmacherei Loxone-Integration (Apache 2.0, see NOTICE):
decode `sps0.LoxCC` from the archive, add the block and its virtual inputs from a template
taken from a hand-built block, re-stamp the Document (Date, DateS, NumO), check (XML,
duplicate IDs, references, LoxCC CRC, ZIP), upload over FTPS (port 21, explicit TLS: the Miniserver refuses plain FTP; local address) as
`sps_new.zip` with read-back check, then `/jdev/sps/restart` and wait for
`/jdev/sps/state` = 5. The dialog asks whether to back up first and confirms again before
the upload and restart.

## Value sync (since 0.6.0)

`sync.py` and `switch.py`. One **Sync values to Loxone** switch per block, off by
default; turning it on is the owner's approval for these value writes. When on: download
the running program (read), find each mapped input's `VirtualIn` by title
`<block name> <suffix>` (must be unique), then `GET /jdev/sps/io/<uuid>/<value>` for every
value, on each state change (unchanged values are skipped) and all again every 5 minutes
(virtual inputs start at 0 after a Miniserver restart). Units are converted per input kind
(`KINDS` in `blocks.py`); states without a usable value are not sent. A non-200 answer is
an error on that input (attribute and log), never retried in a loop. Missing inputs get a
notification and are looked up again every 5 minutes.

## Upload readiness (since 0.6.0)

`preflight.py`, button **Check upload readiness**. Read-only: address is local (not
`*.loxonecloud.com`, private or link-local IP), `/jdev/sps/state` is 5, `/jdev/cfg/version`,
newest program in `/dev/fslist/prog`, FTP port 21 answers, login works, `/prog` lists
(only USER, PASS, CWD, NLST, QUIT), and no `sps_new*` is pending. Ideas from the `lox` CLI
to add to the real upload: refuse when the running program changed since generating, and
download again after the restart to confirm the Miniserver runs exactly the uploaded file.

## Live connection (since 0.7.0-pre.1)

`loxws.py` (written for this project from Loxone's protocol description; PyLoxone's
library is AGPL and is not used or copied) and `live.py`. Public key over HTTP, websocket
`/ws/rfc6455` (subprotocol `remotecontrol`), RSA key exchange of an AES-256 session key,
`getkey2`, AES-encrypted `getjwt` with permission 2 (short-lived web token), then
`enablebinstatusupdate`; value and text event tables update `LiveStates.values`
(state UUID -> value), keepalive every 60 s, reconnect with backoff (5 min after a
refused login), `killtoken` on unload. Read-only: no `jdev/sps/io` commands. Entities:
**Live connection** (hub) and **Charging mode** per Wallbox block (structure control
found by block name; `mode`, `modes`, `limit` states).

Next: send the sync's values over this connection (HTTP as fallback); the charging
control choice in the dialog (Home Assistant control: one mode set by logic, power limit
from an entity; Loxone control: mode names from the dialog, current mode to a named
sensor).

## Blueprints (since 0.7.0-pre.2)

`blueprints.py`: the Wallbox block (62 connectors, 15 status IDs, modes, statistics
groups, size 2688 x 2040, power 4.16-11 kW) and a digital and an analog virtual input, as
Loxone Config 17 writes them (object format 179), taken from a hand-built block and
cleaned (made-up placeholder IDs, unwired, no room, category or favourite). When the
program's object format is in `blueprints.FORMATS` and the block is fed by value inputs,
`add_block` builds the block from the blueprint (`_add_from_blueprint`): every ID new,
title, room and category from the dialog, placed at x 4032 below the lowest object of the
chosen page (named like the room, else the page of a block of that type, else the first
page), new virtual inputs from the blueprints as last children of `VirtualInCaption`.
Otherwise the copy of a hand-built block is used, as before. A new Loxone Config version
needs a new blueprint (and its format added to `FORMATS`).

FTP is FTPS since 0.7.0-pre.7 (`ftps.py`): the Miniserver answers plain FTP with "421 ...
Please reconnect using TLS". AUTH TLS before the login, PROT P for data, and data
connections reuse the control connection's TLS session. The certificate is checked unless
SSL verification is off for the entry.

## Apply (0.7.0-pre.8)

`apply.py` runs only from the block dialog's page "Upload and restart the Miniserver now"
(step `apply`, reached from the result menu, needs the `upload_and_restart` box). Order:
readiness (preflight) → drift check (name and SHA-256 of the newest program equal the
generation base) → mandatory backup → FTPS upload (temporary name, read-back, rename to
`sps_new.zip`) → `GET /jdev/sps/restart` → wait until state 5 and a new newest program
file (as lox does: loading renames `sps_new.zip`) → download and compare the program XML
with the uploaded package. A failure before the upload writes nothing. One upload per
generation. Upload needs a ZIP base; a plain LoxCC base gives only the download.

## Charging mode (0.7.0-pre.9)

Stored as `charging` in the block subentry: `{control: loxone, modes: [...], sensor_name}`
or `{control: home_assistant, limit: entity, sensor_name}`. `blocks.feeds()` lists every
fed input; Home Assistant control adds `Limit` (valmode1, kind power_limit) and `HA mode`
(setmode1, kind constant: the sync always sends 1). `generator.set_modes()` names the
blueprint's Mode slots 1-5 (Ix="99" is the manual mode, kept). Assumption to verify on
the Miniserver: a mode whose setmode input is driven by logic is reported with
`setByLogic: true` in LoxAPP3 (shown as the sensor's `set_by_logic`).

LoxAPP3.json: the Miniserver serves it from the program package as it is and does not
rebuild it (the lox tool documents this; smartmacherei only stamps `lastModified`, its
objects are not app controls). After an upload the app shows a new block only after a
save from Loxone Config. Writing the Wallbox2 entry ourselves is a possible next step.

## Link instead of create (0.7.1-pre.1)

Blocks are built in Loxone Config. The dialog links an existing block (picked from the
structure's controls of the type; `uuidAction` is the block's `U` in the program) and
`generator.link()` feeds the chosen inputs: per input a VirtualIn `<block> <suffix>`
(blueprint pattern for format 179, else a program VI), an InputRef left of the block
level with the input, and `<In Input=ref.AQ>` on the connector. Whatever fed that
connector before is removed and reported (`result.disconnected`), shown on the result and
upload pages. Existing `<block> <suffix>` VIs and refs are reused; an unchanged link gives
no package. Only the block element is re-serialized (ElementTree writes ` />` like
Loxone Config); everything else is kept byte for byte. The create-a-block code (copy and
blueprint) was removed; `blueprints.WALLBOX` remains as a realistic block for tests.

Charging limit (0.7.1-pre.2): with Home Assistant control the block's device has a
`number` "Charging limit" (RestoreNumber, kW, 0-22, default 11). The sync switch looks
it up by unique ID (`<subentry>_charging_limit`) and sends it to `<block> Limit`. Block
devices are created in `async_setup_entry` before the platforms, so every block entity
ID carries the block name.

Since 0.7.1-pre.3 the limit entity is optional: `charging.limit` (a chosen entity) wins; without it the block gets the Charging limit number (`blocks.own_limit`).

Block outputs (0.7.1-pre.7): `outputs.py` lists the Wallbox outputs (structure state names).
`output_entities.BlockOutputEntity` reads them from the live states (binary sensors and
sensors on the block device). `CONF_OUTPUTS` in the subentry maps an output to an
entity; `switch.ForwardSwitch` (off by default) copies changes there with Home Assistant
service calls (turn_on/turn_off, set_value; kW converted to W where the target uses W).

Sync over the websocket (0.7.1-pre.8): `switch.send_value` calls
`LoxoneWebsocket.send_io` (jdev/sps/io over the open, token-authenticated connection;
code 200 expected). Commands are serialized by a lock so answers match. While the
connection is down the sync sends nothing; on reconnect it sends all values again. The
HTTP write (`miniserver.send_value`) was removed; HTTP is used only for reads.

Loxone sync, tagged entities (0.8.0-pre.1): `tagged.py` maps entities with the label
"Loxone sync" to digital or analog virtual inputs (state only). `tagged_flow.TaggedSubentryFlow`
(subentry type `tagged`, one per entry) reuses the block dialog's pages through hooks
(`_summary`, `_change`, `_nothing_to_change`, `_ready_headline`, `_app_note`).
`generator.tag_virtual_inputs` adds virtual inputs to the Virtual Inputs list only (no
page, no InputRef), finds earlier ones by ID and renames them when the name changed.
Items are stored by entity registry ID with the virtual input's ID;
`sync.TaggedSync` resolves by ID, so renames on either side keep working.

