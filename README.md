<img src="custom_components/loxone_block_builder/brand/icon.png" alt="" width="96" align="right">

# Loxone Block Builder for Home Assistant

Create Loxone function blocks (Room Comfort Controller, Wallbox) from a Home Assistant
dialog, wire them to Home Assistant entities, and see them in the Loxone app without
opening Loxone Config.

**Status: 0.7.0-pre.9.** Connects to your Miniserver with its own login. Shows
**Rooms**, **Categories** and **Wallbox blocks**, has a **Back up program** button, and the
**Add Loxone block** dialog generates the changed Loxone program as a **download** (a
`.Loxone` file for Loxone Config and the `sps_new.zip` archive) that you apply with Loxone
Config. Each block has a **Sync values to Loxone** switch (off by default) that sends the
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

## Add a Loxone block

**Settings → Devices & services → Loxone Block Builder → Add Loxone block.**

1. Block type, name, room and category (pick one, or type a new name).
2. The Home Assistant entity for each input. For a Wallbox: **Vc** vehicle connected
   (required), **Cac** charging active, **Cp** charging power in W or kW (required),
   **Mr** meter reading in Wh or kWh (fills the energy statistics), **SoC** state of charge.
3. Check the summary.
4. Choose whether to back up the current program first (recommended). If the backup
   fails, nothing is generated.
5. A **Working…** page is shown while the program is read from the Miniserver (read-only)
   and the block is added to a copy. The copy is made from your hand-built block of the
   same type (new IDs, new name, room and category) and checked: package, LoxCC checksum,
   XML, no duplicate IDs, every new reference resolves, and the file reads back identically.
6. The **result** page starts with ✅ or ❌ and lists what was done, step by step: program
   read, backup saved (with paths), objects added, checks passed or failed, and the
   download links (valid 30 minutes). It always says that nothing was written to the
   Miniserver, and what **Finish** will save.
7. **Finish** saves the draft as its own device with a **Status** sensor (`Draft`), also
   when generating failed. Edit it later with the block's **⋮ → Reconfigure**.

Each input you map becomes a **virtual input** in Loxone (hidden in the Loxone app),
connected to the new block through an input reference to its left.

**No hand-built block needed** for programs saved with Loxone Config 17 (object format
179): the Wallbox and its virtual inputs are built from blueprints that come with the
integration. The block goes on the page named like its room (else the page of an
existing Wallbox, else the first page), below everything already there.

For other program formats it falls back to copying: the program then needs one Wallbox
built by hand in Loxone Config (the template), plus one digital and one analog virtual
input as patterns (any name; for the digital one a switch type is preferred, then names
starting with "vi "). The result page says which way was used.

### Texts missing, a page blank, or field names like `backup_first`?

The Home Assistant app loads the dialog texts once and keeps them until the page reloads.
After an update that adds dialog pages, it may still use the old texts. Every page of the
dialog ends with a line like *Loxone Block Builder 0.7.0-pre.9*. If that line is missing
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
is reloaded. It only reads: no commands are sent over it in this version.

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
  cannot be changed in the app; `<block> Limit` feeds its power limit (valmode1, kW) from a
  sensor, number or input number in W or kW. Both are sent while the block's sync switch
  is on.

The mode names are set for blocks built from the blueprint; a block copied from a
hand-built one keeps that block's modes (a warning says so). The sensor's
`set_by_logic` attribute lists the modes the app cannot choose, once the app's structure
file knows the block (see below).

## Upload to the Miniserver

After the block dialog generated the changed program, its result page offers two choices:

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

  If any of steps 1 to 3 fails, nothing is uploaded. **The Loxone app shows the new block
  only after one save from Loxone Config**: the app reads `LoxAPP3.json`, which Loxone
  Config writes and the Miniserver does not rebuild. The block runs before that. The result page lists every step; on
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
