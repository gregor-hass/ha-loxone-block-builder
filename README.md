# Loxone Block Builder for Home Assistant

Create Loxone function blocks (Room Comfort Controller, Wallbox) from a Home Assistant
dialog, wire them to Home Assistant entities, and see them in the Loxone app without
opening Loxone Config.

**Status: 0.1.0, hello world.** The integration installs and shows one sensor,
`sensor.loxone_block_builder_hello`, with the state `Hello, world!`. It does not talk to
a Miniserver yet. See [docs/architecture.md](docs/architecture.md) for the plan.

## Install with HACS

1. In Home Assistant, open **HACS**.
2. Open the three-dot menu (top right) and choose **Custom repositories**.
3. Repository: `https://github.com/gregor-hass/ha-loxone-block-builder`, Type: **Integration**. Click **Add**.
4. Search HACS for **Loxone Block Builder**, open it, click **Download**.
5. Restart Home Assistant (**Settings → System → Restart**).
6. Go to **Settings → Devices & services → Add integration**, search for
   **Loxone Block Builder**, click **Submit**.

You now have a device called **Loxone Block Builder** with the sensor **Hello**.

## Update

HACS shows a new version when the repo changes. Click **Update**, then restart
Home Assistant.

## Remove

**Settings → Devices & services → Loxone Block Builder → Delete**, then remove it in HACS
and restart.
