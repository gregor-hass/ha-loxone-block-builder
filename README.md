# Loxone Block Builder for Home Assistant

Create Loxone function blocks (Room Comfort Controller, Wallbox) from a Home Assistant
dialog, wire them to Home Assistant entities, and see them in the Loxone app without
opening Loxone Config.

**Status: 0.3.2-alpha.1, read-only.** Connects to your Miniserver with its own login and shows
three sensors: **Rooms**, **Categories** and **Wallbox blocks** (count as state, the full
list in the `items` attribute; for Wallbox blocks each item also carries its full structure-file entry under `structure`). It never writes to or restarts the Miniserver. See [docs/architecture.md](docs/architecture.md) for the plan.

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

## Release channels

The project is in **alpha**. Versions look like `0.4.0-alpha.1` (alpha), `0.4.0-beta.1`
(beta) or `0.4.0` (stable). Alpha and beta are GitHub pre-releases, which HACS only offers
when pre-releases are switched on: **Settings → Devices & services → HACS → Loxone Block
Builder** (service) **→** switch **Pre-release** on.

## Update

Updating from 0.1.0 or 0.2.0: delete the old Loxone Block Builder entry under
**Settings → Devices & services** and add it again, because those versions had no login.


HACS shows a new version when the repo changes. Click **Update**, then restart
Home Assistant.

## Remove

**Settings → Devices & services → Loxone Block Builder → Delete**, then remove it in HACS
and restart.
