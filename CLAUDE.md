# Rules for this repo

- Never write to, upload to, or restart the Loxone Miniserver without the owner's
  explicit approval for that specific change. Reading is fine.
- There is only one Miniserver (a live house, no test unit). Treat every write as
  production.
- The integration is standalone: it has its own Miniserver login in its config flow.
  No code may import, read or depend on PyLoxone or any other Loxone integration.
- Install path is HACS (public repo). Bump `version` in `manifest.json` for every change users
  should install; the Release workflow then creates the `vX.Y.Z` release HACS shows.
- Channels: `X.Y.Z-alpha.N` (current stage) and `X.Y.Z-beta.N` are pre-releases; plain
  `X.Y.Z` is stable. Only the owner decides when to move to beta or stable.
- Never commit credentials or anything that identifies the installation: no passwords,
  tokens, usernames, hosts, IPs, Cloud DNS addresses, serial numbers or MAC addresses.
  Logins are entered only in the Home Assistant setup dialog. Use placeholders in docs
  and tests.
