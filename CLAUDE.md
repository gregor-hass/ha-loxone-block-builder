# Rules for this repo

- Never write to, upload to, or restart the Loxone Miniserver without the owner's
  explicit approval for that specific change. Reading is fine.
- There is only one Miniserver (a live house, no test unit). Treat every write as
  production.
- The Miniserver connection is reused from the PyLoxone integration (`hass.data["loxone"]`);
  do not ask for separate credentials.
- Install path is HACS (public repo). Keep `manifest.json` `version` in step with releases.
