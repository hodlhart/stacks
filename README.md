# Stacks

![Stacks](assets/banner.svg)

[![ci](https://github.com/hodlhart/stacks/actions/workflows/ci.yml/badge.svg)](https://github.com/hodlhart/stacks/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![MCP: streamable HTTP](https://img.shields.io/badge/MCP-streamable%20HTTP-6f42c1.svg)](#hermes-integration)
[![tag](https://img.shields.io/github/v/tag/hodlhart/stacks)](https://github.com/hodlhart/stacks/tags)

A small, self-hosted document library for people and the agents that work for them.

Drop in PDFs, Markdown, text and HTML. Stacks keeps the original untouched, extracts
the text beside it, and indexes ~650-word chunks in one SQLite database. Three surfaces
read the same index: a CLI, an HTTP API, and an MCP server — so a human at a terminal
and an agent in a chat see exactly the same library.

- **Originals are never modified.** `originals/` holds the file as it arrived; `text/`
  holds the extraction; `meta/` holds provenance (source URL, title, domain, tags).
- **One core, three surfaces.** `libcore.py` does extraction, chunking, storage and
  search. The CLI, the REST API and the MCP tools all import it, so behaviour cannot
  drift between them.
- **Built for agents.** Bearer tokens per client, read or write scope, an append-only
  audit line for every ingest and delete, and an MCP endpoint that any agent can use.
- **No services to run.** Python, SQLite, one systemd unit. No Elasticsearch, no
  Postgres, no Docker required.

## How it works

```text
   ingest                      extract                 provenance
  ────────                    ─────────               ───────────
  originals/<domain>/  ──►    text/<id>.md     ──►    meta/<id>.json
  file as it arrived          plain text              title · domain · source_url · tags
                                    │
                                    ▼
                        index/library.db  (SQLite FTS5, WAL)
                                    ▲
                 ┌──────────────────┼──────────────────┐
                 │                  │                  │
               lib                /api/*              /mcp
          local filesystem     bearer tokens      MCP tools for agents
```

## What it is not

Stacks is a filing cabinet with a search index. It does not download anything, crawl the
web, bypass paywalls or DRM, or talk to indexers, trackers or streaming services. There
is no `ingest_url` endpoint — content arrives because you or an agent handed it over.

What you store is your responsibility, the same as any folder on your disk. The
`source_url` field exists so you can record where a document came from, not to fetch it.

## Quick start

```bash
git clone https://github.com/<your-org>/stacks.git
cd stacks
sudo ./install.sh
```

The installer prints the URL and a first token. Then:

```bash
lib stats
lib ingest ~/papers/*.pdf --domain research --tags papers
lib search "attention is all you need"
```

Uninstall with `sudo ./install.sh --uninstall` (documents are kept) or add `--purge` to
remove everything.

### Requirements

Linux with systemd, Python 3.10+, and a package manager (apt, dnf, yum or zypper). The
installer handles the rest. Tested on Debian 13 and Ubuntu 26.04.

### What the installer does

1. Installs `python3` and `python3-venv` if missing.
2. Creates a `stacks` system user and the library tree (`/var/lib/stacks`).
3. Copies the code to `/opt/stacks`, builds a venv, installs the dependencies.
4. Generates the first API token in `/etc/stacks/tokens.json` (mode 600).
5. Installs `stacks.service`, starts it, and waits for `/healthz` to answer.
6. Puts `lib`, `lib-remote` and `stacks-token` in `/usr/local/bin`.

Re-running the installer upgrades the code in place: documents, tokens and
configuration are left alone.

## Commands

```
lib ingest FILE|DIR [--domain NAME] [--tags a,b] [--source-url URL] [--title TEXT]
lib search "query" [--limit 8] [--domain NAME] [--since YYYY-MM-DD] [--json]
lib open doc:ID          # metadata
lib ls --domain arr      # documents, newest first, with source URLs
lib read doc:ID          # full text
lib read chunk:ID:N      # one chunk
lib rm doc:ID            # delete document, text and original
lib diff doc:ID --file new.html   # what changed since this copy was stored
lib stats
```

Domains are free-form buckets (`research`, `work`, `personal`); they are how you keep
one library instead of five. `--source-url` is what makes a citation reproducible
later — pass it whenever the text came from the web.

Supported inputs: `.pdf`, `.md`, `.markdown`, `.txt`, `.html`, `.htm`, `.docx`.
An ingest that yields no text (empty file, scanned PDF with no text layer) is rejected
rather than stored: an empty document looks citable while holding nothing.

### Keeping sources current

`diff` compares a stored document against a newer copy of the same source and writes
nothing. The stored original is re-extracted before comparing, so chunk overlap can never
show up as a change.

```bash
lib diff doc:0099a5f9beff --file ~/Downloads/quality-profiles.html
lib diff doc:0099a5f9beff --text "$(curl -s https://example.com/page)"
lib diff doc:0099a5f9beff --file new.html --exit-code   # exit 1 when anything changed
```

It prints a unified diff plus a one-line summary: `+12 -3 lines, 2 hunks, 1841 -> 1869 words`.
`--ignore-whitespace` suppresses reformatting noise, and `--max-lines` caps how much diff
comes back (the summary still reflects the whole change).

Refreshing is deliberately two steps, because replacing a document changes what every
citation to it means:

```bash
lib diff doc:0099a5f9beff --file new.html --exit-code || {
  lib rm doc:0099a5f9beff
  lib ingest new.html --domain arr --source-url https://example.com/page --title "Quality profiles"
}
```

The same check is available to agents as `POST /api/doc/<id>/diff` and the
`diff_document` MCP tool. Stacks still never fetches a URL itself: the caller brings
the bytes.

## Hermes integration

Stacks exposes an MCP server over Streamable HTTP at `/mcp`. Hermes registers it as a
normal MCP server and gets seven tools.

### 1. Create a token for Hermes

```bash
sudo stacks-token add hermes --scopes read,write
```

It prints a 48-character token once. Give a research-only agent `--scopes read` instead;
it can search and read but not ingest or delete. Tokens are re-read on every request, so
new ones work immediately — no restart.

### 2. Register the server in `~/.hermes/config.yaml`

```yaml
mcp_servers:
  stacks:
    url: "http://stacks.lan:8765/mcp"
    headers:
      Authorization: "Bearer <token-from-step-1>"
    timeout: 60
    connect_timeout: 20
```

Use the same host name here that the server is configured to accept (see
[Allowed hosts](#allowed-hosts)). `127.0.0.1` works when Hermes runs on the same machine,
`stacks.lan` or the LAN IP when it does not.

### 3. Restart Hermes and check

```bash
sudo systemctl restart hermes-gateway     # or /restart in chat
journalctl -u hermes-gateway -n 100 | grep -i mcp
```

The tools appear as `mcp__stacks__search`, `mcp__stacks__get_document`,
`mcp__stacks__get_chunk`, `mcp__stacks__stats`, `mcp__stacks__list_documents`,
`mcp__stacks__ingest_text` and `mcp__stacks__diff_document`. Note the **double underscores** — Hermes namespaces MCP tools
as `mcp__<server>__<tool>`.

Ask the agent to call `mcp__stacks__stats`. A correct answer looks like
`{"documents": 25, "chunks": 87, ...}`.

If the tools do not appear:

| Symptom | Cause | Fix |
| --- | --- | --- |
| `421 Misdirected Request` in the Stacks log | Host header not allowed | add `host:port` to `STACKS_ALLOWED_HOSTS` |
| `401 Unauthorized` | wrong or missing token | `stacks-token rotate hermes`, update config |
| connection refused | service down or wrong port | `systemctl status stacks.service` |
| nothing in the log at all | Hermes cannot resolve the name | use the LAN IP, check DNS |

### 4. What the agent does with it

The tool descriptions carry the working rules; this is the short version:

- **Search before answering from memory.** `mcp__stacks__search` returns chunk ids,
  titles, headings and source URLs with BM25 scores.
- **Quote from `get_chunk` or `get_document`, not from the snippet.** Snippets are
  trimmed for ranking, not for quoting.
- **Cite the chunk id** (`chunk:<doc>:<ord>`) or the document id (`doc:<id>`).
- **Store what it relied on.** `mcp__stacks__ingest_text` takes `content`, `title`,
  `source_url`, `domain` and `tags`; passing `source_url` is what keeps the citation
  reproducible months later.
- `get_document` returns at most 20,000 characters by default and says
  `truncated: true` when it cut; pass `max_chars` for more.

### 5. Agents without MCP

Any agent that can run a command can use `lib-remote` (standard library only):

```bash
export STACKS_URL=http://stacks.lan:8765
export STACKS_TOKEN_FILE=~/.stacks-token     # or export STACKS_TOKEN=...
lib-remote search "renewal requirements" --limit 5 --json
echo "note body" | lib-remote ingest --domain inbox --title "Note"
```

`lib` is the local CLI (it reads the library directly, as the service user); `lib-remote`
speaks HTTP and needs no filesystem access to the library.

### 6. A read-only agent

```bash
sudo stacks-token add research --scopes read
```

A read-only token can call every read tool and gets
`403 read-only token` from `ingest_text` and `DELETE /api/doc/...`. That is the right
scope for an agent that summarises, compares or answers questions but should never
change the library.

## Other MCP clients

The endpoint is plain Streamable HTTP with a bearer token, so any MCP client that
supports HTTP transports works. Claude Desktop, for example:

```json
{
  "mcpServers": {
    "stacks": {
      "type": "http",
      "url": "http://stacks.lan:8765/mcp",
      "headers": { "Authorization": "Bearer <token>" }
    }
  }
}
```

## REST API

All endpoints except `/healthz` need `Authorization: Bearer <token>`.

| Method | Path | Scope | Purpose |
| --- | --- | --- | --- |
| GET | `/healthz` | none | liveness and counts |
| GET | `/api/stats` | read | documents, chunks, words, domains |
| GET | `/api/search?q=&limit=&domain=&since=&full=` | read | BM25 search |
| GET | `/api/docs?limit=&domain=` | read | recent documents |
| GET | `/api/doc/<id>?text=1` | read | metadata, optionally full text |
| GET | `/api/chunk/<doc>/<ord>` | read | one chunk |
| POST | `/api/ingest` | write | `{content}` or `{content_b64}` + filename, title, domain, source_url, tags |
| DELETE | `/api/doc/<id>` | write | remove document, text, sidecar and original |

```bash
TOKEN="<the token printed by stacks-token add>"
curl -H "Authorization: Bearer $TOKEN" "http://127.0.0.1:8765/api/search?q=kevin&limit=3"
```

Every ingest and delete appends a line to `/var/log/stacks/ingest.jsonl` with the client
name, document id, title, bytes and status.

## Configuration

Set these in `/etc/stacks/stacks.env` (read by the service) or in the environment.

| Variable | Default | Purpose |
| --- | --- | --- |
| `LIBRARY_ROOT` | `/var/lib/stacks` | library root |
| `STACKS_TOKENS` | `/etc/stacks/tokens.json` | token file |
| `STACKS_AUDIT` | `/var/log/stacks/ingest.jsonl` | audit log |
| `STACKS_PORT` | `8765` | port, used for host checks too |
| `STACKS_ALLOWED_HOSTS` | auto | comma-separated `host:port` values the MCP transport accepts |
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

## License

MIT. See [LICENSE](LICENSE).
