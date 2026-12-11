# Configuration

Everything is read from the environment, so a systemd unit, a container and a shell can share one binary.

Set these in `/etc/stacks/stacks.env` (read by the service) or in the environment.

| Variable | Default | Purpose |
| --- | --- | --- |
| `LIBRARY_ROOT` | `/var/lib/stacks` | library root |
| `STACKS_TOKENS` | `/etc/stacks/tokens.json` | token file |
| `STACKS_AUDIT` | `/var/log/stacks/ingest.jsonl` | audit log |
| `STACKS_PORT` | `8765` | port, used for host checks too |
| `STACKS_ALLOWED_HOSTS` | auto | comma-separated `host:port` values the MCP transport accepts |
| `STACKS_SEARCH_LOG` | `1` | record searches for the dashboard's trend panels; `0` disables |
| `STACKS_ALLOWED_ORIGINS` | localhost | comma-separated origins for browser clients |
| `STACKS_MAX_BODY` | `26214400` | largest accepted ingest body, bytes |

### Allowed hosts

The MCP transport validates the `Host` header (DNS-rebinding protection). By default it
accepts `localhost`, `127.0.0.1`, the machine's hostname and its IP addresses, with and
without the port. If you reach Stacks through a DNS name or a reverse proxy, list it:

```bash
echo 'STACKS_ALLOWED_HOSTS=stacks.lan:8765,stacks.lan,docs.example.com' | sudo tee -a /etc/stacks/stacks.env
sudo systemctl restart stacks.service
```
