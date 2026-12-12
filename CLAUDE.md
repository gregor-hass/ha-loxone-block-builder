# Rules for this repo

- Never write to, upload to, or restart the Loxone Miniserver without the owner's
  explicit approval for that specific change. Reading is fine.
- There is only one Miniserver (a live house, no test unit). Treat every write as
  production.
- The integration is standalone: it has its own Miniserver login in its config flow.
  No code may import, read or depend on PyLoxone or any other Loxone integration.
- Install path is HACS (public repo). Bump `version` in `manifest.json` for every change users
  should install; the Release workflow then creates the `vX.Y.Z` release HACS shows.
- Two channels: `X.Y.Z-pre.N` is a pre-release (current stage), plain `X.Y.Z` is a release.
  Only the owner decides when something becomes a release.
- Never commit credentials or anything that identifies the installation: no passwords,
  tokens, usernames, hosts, IPs, Cloud DNS addresses, serial numbers or MAC addresses.
  Logins are entered only in the Home Assistant setup dialog. Use placeholders in docs
  and tests.
