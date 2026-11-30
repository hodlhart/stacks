# Security

## Reporting

Open a private security advisory on the repository, or contact the maintainer directly.
Please do not file a public issue for a vulnerability. Include the version, the surface
(CLI, REST, MCP) and a reproduction.

## Threat model

Stacks is designed for a **trusted local network**. The defaults assume that anyone who
can reach the port is either you or an agent you gave a token to.

- It binds `0.0.0.0` with **no TLS**. Tokens travel in the `Authorization` header in
  clear text. On a LAN that is a calculated risk; on the open internet it is not
  acceptable. Put it behind a reverse proxy with TLS if it must be reachable from
  outside.
- **No rate limiting.** A 48-character random token makes online guessing impractical,
  but nothing slows an attacker down beyond that.
- **Tokens are bearer credentials.** Store them like passwords, give each client its own,
  prefer `read` scope, and rotate with `stacks-token rotate NAME`. The server re-reads
  the token file on every request, so a revoked token stops working immediately.
- **Deletes are permanent.** There is no recycle bin. Back up `originals/` and `meta/`
  together.
- **The service user can rewrite the library.** It runs as `stacks` and owns
  `/var/lib/stacks`. systemd confines it with `ProtectSystem=strict`, `ProtectHome`,
  `PrivateDevices` and a read-write allowlist limited to the library and the log
  directory, but a compromise of the process still means a compromise of the documents.

## What Stacks does not do

It does not fetch URLs, crawl, scrape, bypass paywalls or DRM, or integrate with
indexers or trackers. There is no server-side URL ingestion, so the service cannot be
used as an SSRF pivot or as a downloader. Content only enters through a request that
carries the bytes.
