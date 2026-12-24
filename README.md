<img src="custom_components/loxone_block_builder/brand/icon.png" alt="" width="96" align="right">

# Loxone Block Builder for Home Assistant

Feed Loxone function blocks (Wallbox) from Home Assistant: you build the block in Loxone
Config, and a Home Assistant dialog links it to Home Assistant entities through virtual
inputs, sets its charging modes and, after your explicit confirmation, uploads the
change to the Miniserver.

**Status: 0.8.0-pre.1.** Connects to your Miniserver with its own login. Shows
**Rooms**, **Categories** and **Wallbox blocks**, has a **Back up program** button, and the
**Link a Loxone block** dialog makes the changed Loxone program (also as a **download**: a
`.Loxone` file for Loxone Config and the `sps_new.zip` archive). Each block has a **Sync values to Loxone** switch (off by default) that sends the
mapped entities to the block's virtual inputs. A program is uploaded and the Miniserver
restarted **only** on the dialog's separate page **Upload and restart the Miniserver now**,
after you tick its box (see below). **Check upload readiness** shows (read-only) whether
an upload could work. See [docs/architecture.md](docs/architecture.md) for the plan.

## Install with HACS

1. In Home Assistant, open **HACS**.
2. Open the three-dot menu (top right) and choose **Custom repositories**.
3. Repository: `https://github.com/gregor-hass/ha-loxone-block-builder`, Type: **Integration**. Click **Add**.
4. Search HACS for **Loxone Block Builder**, open it, click **Download**.
5. Restart Home Assistant (**Settings → System → Restart**).
6. Go to **Settings → Devices & services → Add integration**, search for
   **Loxone Block Builder**, enter the Miniserver host, port, username and password,
   click **Submit**.

You now have a device called **Loxone Block Builder** with the three sensors.

To change the address, port, login or SSL setting later (for example from Cloud DNS to
the local address, which uploads need), use the entry's **⋮ → Reconfigure**. Your blocks
are kept; leave the password empty to keep the stored one. A local address is the IP (port 80) or
Loxone's local HTTPS name `https://<ip-with-dashes>.<serial>.dyndns.loxonecloud.com`
(port 443, valid certificate): it points to the local IP, so it counts as local. The Cloud
DNS address `dns.loxonecloud.com/<serial>` goes through the internet and does not.

## Link a Loxone block

First build the block in **Loxone Config** (name, room, category, its own settings) and
save the project to the Miniserver. Then:

**Settings → Devices & services → Loxone Block Builder → Link a Loxone block.**

1. Choose the block from the Wallbox blocks on the Miniserver. One block can be linked
   by one entry.
2. The Home Assistant entity for each input Home Assistant should feed. For a Wallbox:
   **Vc** vehicle connected (required), **Cac** charging active, **Cp** charging power in
   W or kW (required), **Mr** meter reading in Wh or kWh, **SoC** state of charge.
3. The charging mode (see below).
4. Check the summary.
5. Choose whether to back up the current program first (recommended).
6. The **result** page lists what was done and checked, and the download links. If an
   input you chose was already connected to something else in Loxone, it lists that
   input and what fed it: **the change disconnects it** (the old objects stay on the
   page, unconnected). Then choose **Finish** (save in Home Assistant only) or
   **Upload to the Miniserver…** (see below).

**Why blocks are no longer created from Home Assistant:** up to 0.7.0 the dialog built
the block itself. That worked on the Miniserver (it loaded and ran the block), but the
Loxone app did not show it. The app reads its interface from a separate structure file,
`LoxAPP3.json`, which only Loxone Config writes when it saves; the Miniserver never
rebuilds it, and we cannot rebuild it reliably from Home Assistant. A block built in
Loxone Config is in that file from the start, so linking to it keeps the app correct.

Each input you map gets a **virtual input** in Loxone named `<block> <input>` (hidden in
the Loxone app) and an input reference left of the block, level with the input. Only the
chosen inputs change; the rest of the block and the program stay as they are. Linking
again (after **⋮ → Reconfigure**) reuses those virtual inputs and only adds what is
missing; when nothing changes, there is nothing to upload.

### Texts missing, a page blank, or field names like `backup_first`?

The Home Assistant app loads the dialog texts once and keeps them until the page reloads.
After an update that adds dialog pages, it may still use the old texts. Every page of the
dialog ends with a line like *Loxone Block Builder 0.7.1*. If that line is missing
or shows an older version, the app is showing old texts:

- **Android/iOS app:** Settings → Companion app → Troubleshooting → **Reset frontend
  cache**, or close the app fully and open it again.
- **Browser:** reload the page (Ctrl+F5).

## Send values to Loxone (sync)

After you applied the generated program (open the `.Loxone` file in Loxone Config and
**Save in Miniserver**), turn on the block's **Sync values to Loxone** switch
(**Settings → Devices & services → Loxone Block Builder → the block's device**).

- It first reads the program running on the Miniserver and looks up the block's virtual
  inputs by name (`<block name> Vc`, `<block name> Cp`, …). Inputs it cannot find get a
  notification and nothing is sent to them; it looks again every 5 minutes.
- Then it sends every mapped value, and each change after that, converted to the unit
  the block expects (W → kW, Wh → kWh, on/off → 1/0). Unknown or unavailable states are
  not sent.
- Values go over the live connection (the websocket below), not as separate web
  requests. While it is down, values wait; once it is back, all are sent again.
- Every 5 minutes it sends all values again, because virtual inputs start at 0 after a
  Miniserver restart.
- The switch's attributes show per input the last value sent, when, and the last error.
- It only writes values to these virtual inputs: never the program, never a restart.
  Turning the switch off stops sending; the inputs keep their last value. The switch
  remembers its state across Home Assistant restarts.

## Live connection and charging mode

The integration keeps a live connection to the Miniserver (its websocket, like the
Loxone app) and receives every state change as it happens. It logs in with your login as
a short-lived web token and logs out again when Home Assistant stops or the integration
is reloaded. Both directions use it: it receives the states, and the value sync sends
its values over it (only values, only to the block's generated virtual inputs, only
while the sync switch is on).

- **Live connection** (Miniserver device, diagnostic): Connected, Connecting,
  Disconnected or Login refused; the attribute `detail` says why. After a wrong login it
  waits 5 minutes before trying again.
- **Charging mode** (each Wallbox block device): the block's current mode as named in
  Loxone (for example *Max. Ladeleistung*; *Manual* for the fixed setpoint mode), with
  the attributes `mode_id`, `modes` (all mode names) and `limit_kw`. It is unavailable
  until the block's program runs on the Miniserver and the live connection is up.

## Check upload readiness

**Check upload readiness** (on the Miniserver device) shows in a notification whether
an upload from Home Assistant could work, without writing anything: local address (not
Cloud DNS), Miniserver state and firmware, current program, FTP reachable and login
accepted over TLS (FTPS: the Miniserver refuses plain FTP; FTP is off by default since
firmware 16.1), `/prog` listing, and no pending
`sps_new` file. With a Cloud DNS address FTP is not checked (it needs the local
address).

## Charging mode (Wallbox)

Step 3 of the block dialog asks who chooses the charging mode:

- **Loxone control**: name up to five modes (in order); they are written into the block
  and chosen in the Loxone app. Leave them empty to keep the block's modes. You also name
  the Home Assistant sensor that shows the current mode.
- **Home Assistant control**: the block gets one mode, **Home Assistant**. A virtual input
  `<block> HA mode` (always 1) keeps its input setmode1 on, so the mode is set by logic and
  cannot be changed in the app. Its power limit (valmode1) comes from an entity you
  choose (sensor, number or input number in W or kW), or, if you leave that empty, from a
  **Charging limit** number on the block's device in Home Assistant (kW, **11 kW** until
  you change it; kept across restarts). The number's range is the block's own power
  range from Loxone Config (for example 4.16 to 11 kW), and every limit sent, also from a
  chosen entity, is kept inside it. It is sent through `<block> Limit`. Both are sent while the block's sync
  switch is on; a changed limit is sent at once.

The mode names are written into the block (Home Assistant control replaces modes 1-5
with the one mode). Its manual mode stays. The sensor's `set_by_logic` attribute lists the
modes the app cannot choose, as the app's structure file reports them (updated by the
next save from Loxone Config).

## Block outputs (Wallbox)

Each Wallbox block reports its outputs as its own read-only entities on the block's
device, live from the Miniserver:

| Entity | Block state | Type |
|---|---|---|
| Charging allowed | `enabled` | binary sensor |
| Power setpoint | `limit` | sensor, kW |
| Phase switching | `phaseSwitching` | binary sensor |
| Load shedding | `loadshed` | binary sensor |
| Temporary limitation | `temporaryLimitation` | binary sensor |
| Priority | `priority` | sensor |

Optionally, the block dialog's page **Block outputs** wires any of them to an existing
entity: on/off outputs to a switch or input boolean, numbers to a number or input number
(a power setpoint target needs W or kW and is converted). Leave a field empty to keep the
output as its own entity only. A block with wired outputs gets a **Forward outputs**
switch (off by default); while it is on, each wired output is copied to its entity when
it changes. Forwarding only sets Home Assistant entities and sends nothing to the
Miniserver; nothing here is specific to a charger make.

## Loxone sync: any entity, by tag

Tag any entity with the Home Assistant label **Loxone sync** (the integration creates
the label; each entity's settings → Labels). Then add **Set up Loxone sync (tagged
entities)** on the Miniserver entry (one per Miniserver; open it again with
Reconfigure after tagging more entities).

- Page 1 lists every tagged entity with the input type it gets, and those that cannot
  be mapped. Each gets a **Loxone name**: by default the entity's name, changed there
  as you like. Only the virtual input gets that name; the Home Assistant entity keeps
  its own.
- The virtual inputs are created in the program's **Virtual Inputs** list only: on no
  page, connected to nothing. Use them in Loxone Config from there.
- They are tracked by their Loxone ID, so renaming them in Loxone Config, renaming them
  again in the dialog, or renaming the Home Assistant entity keeps the sync working.
- The same pages as the block dialog follow (backup, result, and the separate upload
  page that only runs when you tick its box). Nothing is uploaded otherwise.
- **Sync tagged entities to Loxone** (on the Loxone sync device, off by default) sends
  the states over the live connection, like a block's sync. The **Status** sensor lists
  what is synced, tagged entities not set up yet, those that cannot be mapped, and set-up
  entities that are no longer tagged.
- An entity whose tag is removed stops being synced after the next run of the dialog;
  its virtual input stays in Loxone (delete it there if unused).

### What maps to which input type

Only the entity's state is sent, never its attributes.

| Entities | Virtual input | Value sent |
|---|---|---|
| `binary_sensor`, `switch`, `input_boolean`, `light`, `fan`, `siren`, `humidifier`, `remote`, `automation`, `script`, `schedule`, `calendar`, `update` | digital | on = 1, off = 0 |
| `lock` | digital | locked = 1, else 0 |
| `cover`, `valve` | digital | open or opening = 1, else 0 |
| `person`, `device_tracker` | digital | home = 1, else 0 |
| `sensor` with a number state | analog | the number, in the entity's own unit (no conversion) |
| `number`, `input_number`, `counter`, `zone` (people in it), `todo` (open items) | analog | the number |

Unknown or unavailable states are not sent.

### What cannot be mapped

Virtual inputs take numbers or on/off, not text, so these are listed as not mappable:

- sensors with a text state, and `enum`, `timestamp` or `date` sensors
- `select`, `input_select`, `text`, `input_text`
- `climate`, `water_heater` (their state is the mode; temperatures are attributes)
- `media_player`, `alarm_control_panel`, `vacuum`, `lawn_mower`, `weather`, `sun`, `timer`
- `date`, `time`, `datetime`, `input_datetime`
- `button`, `input_button`, `event`, `scene` (no lasting state)
- `camera`, `image`, `tts`, `stt`, `conversation`, `notify`
- any other kind not in the table above

## Upload to the Miniserver

After the dialog made the changed program, its result page offers two choices:

- **Finish** saves the block in Home Assistant only. Nothing is uploaded.
- **Upload to the Miniserver…** opens a separate page, **⚠️ Upload and restart the
  Miniserver now**. It is the only place that writes the program. It runs only when you
  tick **Yes, upload this program to the Miniserver and restart it now** and press Submit:

  1. readiness checks again (read-only)
  2. drift check: the Miniserver must still run the program the change was made from,
     so changes made meanwhile in Loxone Config or the app are not lost (read-only)
  3. backup of that program to `/config/loxone_block_builder/backups/`, read back
  4. **upload** over FTPS as `/prog/sps_new.zip`, read back and compared
  5. **restart** of the Miniserver's program, which loads it (the house logic stops briefly)
  6. wait until it runs again, then check it runs exactly the uploaded program

  The page also lists every input the change disconnects. If any of steps 1 to 3 fails,
  nothing is uploaded. The result page lists every step; on
  success the block's status becomes **On the Miniserver**. To go back, open the backup's
  `.Loxone` file in Loxone Config and save it to the Miniserver.

Uploading needs the program's full ZIP package on the Miniserver. If its newest program is
a plain `.LoxCC` file, only the download is offered: save the project once from Loxone
Config to the Miniserver, then generate again.

## Back up the Miniserver program

**Settings → Devices & services → Loxone Block Builder → device → Back up program.**
Downloads the current program, checks it (ZIP, LoxCC checksum, XML, program format) and
saves it in `/config/loxone_block_builder/backups/`: the original `.zip` and a `.Loxone`
file you can open in Loxone Config and use **Save in Miniserver** to restore. A notification
shows the result. These files contain your Loxone users and passwords: keep them private.

## Release channels

There are two channels. **Pre-release** versions look like `0.4.0-pre.1`; **release**
versions look like `0.4.0`. 0.6.0 is the first release. HACS only offers
pre-releases when they are switched on: **Settings → Devices & services → HACS → Loxone
Block Builder** (service) **→** switch **Pre-release** on.

## Update

Updating from 0.1.0 or 0.2.0: delete the old Loxone Block Builder entry under
**Settings → Devices & services** and add it again, because those versions had no login.


HACS shows a new version when the repo changes. Click **Update**, then restart
Home Assistant.

## Remove

**Settings → Devices & services → Loxone Block Builder → Delete**, then remove it in HACS
and restart.
