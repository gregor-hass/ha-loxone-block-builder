# Rules for this repo

- Never write to, upload to, or restart the Loxone Miniserver without the owner's
  explicit approval for that specific change. Reading is fine.
- The value sync is the one approved runtime write: values only, only to the virtual
  inputs the tool generated for a block, only while that block's "Sync values to Loxone"
  switch is on (off by default). The same holds for the "Loxone sync" (tagged
  entities): values only, only to the virtual inputs the tool created for tagged
  entities, only while "Sync tagged entities to Loxone" is on (approved by the owner).
  Do not widen it (other objects, programs, restarts) without new approval.
- The upload (FTPS `sps_new.zip` plus `/jdev/sps/restart`) runs only from the block or
  Loxone sync dialog's page "Upload and restart the Miniserver now", after the owner ticks its box.
  That tick is the owner's approval for that one upload. Claude never starts it, never
  ticks it, and never drives that page through the Home Assistant API. No other code
  may upload or restart.
- The live connection (websocket) may log in (short-lived web token), keep alive, receive
  states and log out. The value sync sends its values over it (`send_io`,
  jdev/sps/io/<uuid>/<value>; approved by the owner), within the sync rule above. Any
  other command over it needs the same approval as any other write.
- There is only one Miniserver (a live house, no test unit). Treat every write as
  production.
- The integration is standalone: it has its own Miniserver login in its config flow.
  No code may import, read or depend on PyLoxone or any other Loxone integration.
- Install path is HACS (public repo). Bump `version` in `manifest.json` for every change users
  should install; the Release workflow then creates the `vX.Y.Z` release HACS shows.
- Two channels: `X.Y.Z-pre.N` is a pre-release (current stage), plain `X.Y.Z` is a release.
  Only the owner decides when something becomes a release.
- Keep `N` in `-pre.N` at 9 or below: the Marketplace (HACS) compares it as text, so
  `pre.10` sorts before `pre.9` and is never offered. Bump the base version instead
  (e.g. `0.5.0-pre.9` -> `0.6.0-pre.1` or `0.5.1-pre.1`).
- Never commit credentials or anything that identifies the installation: no passwords,
  tokens, usernames, hosts, IPs, Cloud DNS addresses, serial numbers or MAC addresses.
  Logins are entered only in the Home Assistant setup dialog. Use placeholders in docs
  and tests.
- "Forward outputs" (off by default) only calls Home Assistant services on entities the
  owner wired in the block dialog; it never writes to the Miniserver.
