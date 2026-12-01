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
  sidecar. Back up `originals/` and `meta/` together, because restoring originals alone loses
  every `source_url`.

## Backup and restore

```bash
sudo systemctl stop stacks.service
sudo tar -C /var/lib -czf stacks-$(date +%F).tar.gz stacks
sudo systemctl start stacks.service
```

Restore into a fresh install with the service stopped. `index/library.db` can be
rebuilt from `originals/` + `meta/` (`lib ingest originals/<domain>/`), but only the
sidecars restore provenance, so keep both. A rebuild recreates documents, not the old-id
map: run `lib reindex-aliases` afterwards so citations to replaced documents keep
resolving.

## Writes and concurrency

SQLite runs in WAL mode: reads are concurrent, writes are serialized. Many agents can
search at once, but only one ingest or delete commits at a time. The write lock is held
for the duration of a chunk insert, not the whole request, and a writer that cannot get it
within five seconds gets `503 library is writing; retry shortly`; retry, do not treat it
as a failure. Raising the busy timeout only replaces that answer with a longer wait.

If you need higher write throughput than one ingest at a time, batch sources into one
document or send them through a single agent rather than fighting the lock.

## Layout

```
/opt/stacks/bin        lib, lib-remote, libserver.py, libcore.py, stacks-token
/opt/stacks/venv       dependencies
/var/lib/stacks        originals/ text/ meta/ index/library.db
/etc/stacks            tokens.json, stacks.env
/var/log/stacks        ingest.jsonl
```
