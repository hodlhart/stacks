<h1 align="center">
  <img src="assets/logo.jpg" width="420" alt="Stacks">
</h1>

<p align="center"><em>A small, self-hosted document library for you and the agents that work for you.</em></p>

<p align="center">
  <a href="https://github.com/hodlhart/stacks/actions/workflows/ci.yml"><img src="https://github.com/hodlhart/stacks/actions/workflows/ci.yml/badge.svg" alt="ci"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT license"></a>
  <img src="https://img.shields.io/badge/python-3.10%2B-blue.svg" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/MCP-streamable%20HTTP-6f42c1.svg" alt="MCP over streamable HTTP">
  <a href="https://github.com/hodlhart/stacks/tags"><img src="https://img.shields.io/github/v/tag/hodlhart/stacks" alt="latest tag"></a>
</p>

## Why

Files are easy to keep and hard to find. The usual answers are a hosted service that
wants your documents, or Elasticsearch, Postgres and a queue to keep alive. Stacks is
the third one: a folder of originals, a text copy of each, and a single SQLite file with
a full-text index.

You and your agents can share it. A person runs `lib search`; an agent calls the same
query over MCP or HTTP. One index, one set of citations, many readers at once — SQLite
in WAL mode, writes serialised. Each agent gets its own token and scope, and every write
carries the name of the client that made it.

## What you get

- **The original is never touched.** `originals/` keeps the file exactly as it arrived,
  `text/` holds the extraction, `meta/` holds provenance — title, domain, source URL,
  tags, fetch time.
- **One core, three surfaces.** `libcore.py` handles extraction, chunking, storage and
  search. The CLI, the REST API and the MCP tools all import it, so they cannot drift
  apart.
- **Agents are first-class.** A token per client, read or write scope, an audit line for
  every write, and an MCP endpoint any number of agents can query at once.
- **Sources change; the record says so.** `lib diff` shows what changed in a document you
  already stored; `ingest --replace` swaps in the new copy without losing its provenance.
- **Nothing else to operate.** Python, SQLite, one systemd unit. No search cluster, no
  queue, no Postgres, no Docker required.
- **Small enough to audit.** About 3,000 lines, installer, tests and docs included.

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
          local filesystem     bearer tokens      tools for agents
```

Ingest hashes the bytes first, so dropping the same file twice does nothing. Extraction
produces plain text, which is split into ~650-word chunks on headings and paragraph
breaks; the chunks land in an FTS5 table next to the document's metadata.

## Quick start

```bash
git clone https://github.com/hodlhart/stacks.git
cd stacks
sudo ./install.sh
```

The installer prints the URL and a token. Then:

```bash
lib ingest ~/papers/*.pdf --domain research --tags papers
lib search "attention is all you need"
lib stats
```

Uninstall with `sudo ./install.sh --uninstall` (documents are kept) or add `--purge` to
remove everything.

Or run it in a container — no systemd, no host packages:

```bash
docker compose up -d --build
docker compose exec stacks stacks-token add admin --scopes read,write
```

See [Docker](docs/docker.md) for volumes, host names and the image-only form.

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

Re-running the installer upgrades the code in place: documents, tokens and configuration
are left alone.

## Three surfaces, one index

Every row below is one operation, reachable three ways.

| Task | CLI | HTTP | MCP tool |
|---|---|---|---|
| Search | `lib search "retention"` | `GET /api/search?q=retention` | `search` |
| List | `lib ls --domain work` | `GET /api/docs` | `list_documents` |
| Read | `lib read doc:0099a5f9beff` | `GET /api/doc/{id}?text=1` | `get_document` |
| Store text | `lib ingest note.md` | `POST /api/ingest` | `ingest_text` |
| Compare | `lib diff doc:{id} --file new` | `POST /api/doc/{id}/diff` | `diff_document` |
| Check | `lib verify` | `GET /api/verify` | `verify_library` |
| Delete | `lib rm doc:{id}` | `DELETE /api/doc/{id}` | — deliberately absent |

Domains are free-form buckets (`research`, `work`, `personal`); they are how you keep one
library instead of five. `--source-url` is what makes a citation reproducible later, so
pass it whenever the text came from the web.

Supported inputs: `.pdf`, `.md`, `.markdown`, `.txt`, `.html`, `.htm`, `.docx`. An ingest
that yields no text (empty file, scanned PDF with no text layer) is rejected rather than
stored: an empty document looks citable while holding nothing.

## Commands

```
lib ingest FILE|DIR [--domain NAME] [--tags a,b] [--source-url URL] [--title TEXT]
                    [--replace doc:ID] [--dry-run]
lib search "query" [--limit 8] [--domain NAME] [--since YYYY-MM-DD] [--tag NAME] [--json]
lib open doc:ID          # metadata
lib ls [--domain NAME] [--tag NAME]   # documents, newest first, with source URLs
lib read doc:ID          # full text
lib read chunk:ID:N      # one chunk
lib rm doc:ID            # delete document, text and original
lib diff doc:ID --file new.html   # what changed since this copy was stored
lib verify               # index and files agree?
lib stats
```

Every command takes `--json`, because half the callers are programs.

## Keeping a source current

`diff` re-extracts the stored original and compares it with a newer copy of the same
source. It writes nothing, so it is safe to point at a page you have not decided to take
yet.

```bash
lib diff doc:0099a5f9beff --file new.html              # unified diff + summary
lib diff doc:0099a5f9beff --file new.html --exit-code  # exit 1 when anything changed
```

It prints `+12 -3 lines, 2 hunks, 1841 -> 1869 words`. `--ignore-whitespace` suppresses
reformatting noise; `--max-lines` caps how much diff comes back, while the summary still
describes the whole change.

Replacing is one step. The new copy inherits the old document's title, domain, source URL
and tags; the old row and files go only after the new one is stored; the sidecar records
what it replaced.

```bash
lib diff doc:0099a5f9beff --file new.html --exit-code || \
  lib ingest new.html --replace doc:0099a5f9beff
```

`ingest --dry-run` reports chunks and words without writing. `lib verify` checks the
index against the files on disk — FTS integrity, missing originals or text, sha256
mismatches, and files no row claims — and exits non-zero when something is wrong.

Stacks never fetches a URL itself. The caller brings the bytes; `diff` and `ingest` only
record where they came from.

## Security posture

- **LAN-first.** Binds `0.0.0.0` with no TLS and no rate limiting — deliberately, for a
  trusted network. Put a reverse proxy in front before it leaves one.
- **Tokens, not accounts.** A bearer token per client with `read` or `write` scope. They
  live in one file, mode 600, re-read on every request, so rotation needs no restart.
- **Writes leave a trail.** Every ingest and delete appends a JSON line — client, time,
  document id, source URL. Deletes are permanent; there is no trash can.

The full threat model is in [SECURITY.md](SECURITY.md).

## What it is not

Stacks is a filing cabinet with a search index. It does not download, crawl, bypass
paywalls or DRM, or talk to indexers, trackers or streaming services. There is no
`ingest_url` endpoint: content arrives because you or an agent handed it over.

What you store is your responsibility, the same as any folder on your disk. The
`source_url` field exists so you can record where a document came from, not to fetch it.

## Documentation

| Page | What is in it |
|---|---|
| [MCP server](docs/mcp.md) | Endpoint, tokens, client config, read-only agents |
| [REST API](docs/api.md) | Endpoints, scopes, status codes |
| [Configuration](docs/configuration.md) | Environment variables, allowed hosts |
| [Operations](docs/operations.md) | Security posture, backup and restore, on-disk layout |
| [Docker](docs/docker.md) | Image, compose file, first token |
| [Changelog](CHANGELOG.md) | What changed, and when |

## Legal

Stacks is MIT-licensed software. It ships no content and no index; everything in a
library was put there by whoever runs it. Indexing does not grant rights — you need to be
allowed to hold the copy you give Stacks, and to keep the text it extracts. The intended
use is private search of material you lawfully have; redistributing the text or the index
is not something this project does or helps you do.

The name belongs to this project alone. It is not affiliated with any other product of the
same name.

## License

MIT. See [LICENSE](LICENSE).
