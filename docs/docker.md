# Docker

The image is the same code the installer deploys: one process, one SQLite file, no
sidecars. Python 3.12 on `slim`, running as uid 10001 (`stacks`).

## Compose

```bash
docker compose up -d --build
docker compose exec stacks stacks-token add admin --scopes read,write
```

The second command prints a token once. Then:

```bash
curl -H "Authorization: Bearer <token>" http://localhost:8765/api/stats
```

Three volumes are declared: `stacks-data` (`/var/lib/stacks`), `stacks-config`
(`/etc/stacks`) and `stacks-logs` (`/var/log/stacks`). The config volume is where
`tokens.json` lives, so recreating the container does not lock your agents out.

## Image only

```bash
docker build -t stacks .
docker run -d --name stacks -p 8765:8765 \
  -v stacks-data:/var/lib/stacks \
  -v stacks-config:/etc/stacks \
  -v stacks-logs:/var/log/stacks \
  -e STACKS_ALLOWED_HOSTS=stacks.lan:8765,localhost:8765,127.0.0.1:8765 \
  stacks
```

## Notes

- **`STACKS_ALLOWED_HOSTS` must list every name clients use to reach `/mcp`.** The MCP
  transport rejects unknown `Host` headers with 421; `localhost` alone is not enough if
  agents connect by hostname.
- Bind mounts must be writable by uid 10001. Named volumes inherit the image's ownership;
  a host directory usually does not, so run `chown -R 10001:10001` on it first.
- The image has no TLS. Publish it behind a reverse proxy if it leaves the host.
- `docker compose exec stacks lib ...` runs the CLI against the same library the service
  is serving, which is the quickest way to check data from inside. `lib-remote` is on
  `PATH` too and reads `STACKS_TOKEN`, so
  `docker compose exec -e STACKS_TOKEN=<token> stacks lib-remote stats` goes through the
  HTTP API instead.
