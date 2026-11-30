# Operations

Security posture, backup and restore, and what lives on disk.

## Security

- **LAN-first.** The service binds `0.0.0.0` with no TLS and no rate limiting. Put it
  behind a reverse proxy with TLS before exposing it beyond a trusted network.
- **Tokens are bearer credentials.** Treat them like passwords: one per client, `read`
  only where possible, rotated with `stacks-token rotate NAME`.
- **The token file is 600** and owned by the service user. The server re-reads it per
  request, so revoking a token takes effect immediately.
- **Deletes are permanent.** `lib rm` removes the original, the extracted text and the
  sidecar. Back up `originals/` and `meta/` together — restoring originals alone loses
  every `source_url`.

## Backup and restore

```bash
sudo systemctl stop stacks.service
sudo tar -C /var/lib -czf stacks-$(date +%F).tar.gz stacks
sudo systemctl start stacks.service
```

Restore into a fresh install with the service stopped. `index/library.db` can be
rebuilt from `originals/` + `meta/` (`lib ingest originals/<domain>/`), but only the
sidecars restore provenance, so keep both.

## Layout

```
/opt/stacks/bin        lib, lib-remote, libserver.py, libcore.py, stacks-token
/opt/stacks/venv       dependencies
/var/lib/stacks        originals/ text/ meta/ index/library.db
/etc/stacks            tokens.json, stacks.env
/var/log/stacks        ingest.jsonl
```
