<h1 align="center">
  <img src="assets/logo.jpg" width="420" alt="Stacks">
</h1>

<p align="center"><em>Documents your agents collect, and every agent can search.</em></p>

<p align="center">
  <a href="https://github.com/hodlhart/stacks/actions/workflows/ci.yml"><img src="https://github.com/hodlhart/stacks/actions/workflows/ci.yml/badge.svg" alt="ci"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT license"></a>
  <img src="https://img.shields.io/badge/python-3.10%2B-blue.svg" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/MCP-streamable%20HTTP-6f42c1.svg" alt="MCP over streamable HTTP">
  <a href="https://github.com/hodlhart/stacks/tags"><img src="https://img.shields.io/github/v/tag/hodlhart/stacks" alt="latest tag"></a>
</p>

Stacks is a shared library for your agents: one corpus of documents, guides and reports,
collected by the agents that use it.

Each agent adds what it finds. Stacks records where it came from, keeps the original
untouched, extracts the text, and indexes every chunk in one SQLite file. Any agent with a
token can search that index, read exact passages, and cite a `doc:` or `chunk:` id that
still resolves after the source changes. A read-only dashboard at `/ui` shows the same
library as topics, activity and search trends.

## How it works

```text
   ingest                      extract                 provenance
  ────────                    ─────────               ───────────
  originals/<domain>/  ──►    text/<id>.md     ──►    meta/<id>.json
  file as it arrived          plain text              title · domain · source_url
                                                      added_by · fetched_at · tags
                                    │
                                    ▼
                        index/library.db  (SQLite FTS5, WAL)
                                    ▲
                 ┌──────────────────┼──────────────────┐
                 │                  │                  │
               lib                /api/*              /mcp
          local filesystem     bearer tokens      tools for agents
                                   ▲
                                 /ui
                          browser dashboard (read-only)
```

Ingest hashes the bytes first, so ingesting the same file twice stores nothing new.
Extraction produces plain text, split into ~650-word chunks on headings and paragraph
breaks. The chunks go into an FTS5 table beside the document's metadata.

## Quick start

```bash
git clone https://github.com/hodlhart/stacks.git
cd stacks
sudo ./install.sh
```

The installer prints the URL and a token. Then:

```bash
lib ingest ~/papers/*.pdf --domain research --tags papers
lib ingest ~/Downloads/report.html --domain research --source-url https://example.com/report
lib search "attention is all you need"
lib stats
```

Uninstall with `sudo ./install.sh --uninstall` (documents are kept) or add `--purge` to
remove everything.

Or run it in a container, with no systemd and no host packages:

```bash
docker compose up -d --build
docker compose exec stacks stacks-token add admin --scopes read,write
```

See [Docker](docs/docker.md) for volumes, host names and the image-only form.

## Connect an agent

Give each agent its own token, named after the agent, so every document it adds carries
that name:

```bash
sudo stacks-token add my-agent --scopes read,write
```

Point the client at `/mcp`. The configuration is the same for any MCP client:

```json
{
  "mcpServers": {
    "stacks": {
      "type": "http",
      "url": "http://<host>:8765/mcp",
      "headers": { "Authorization": "Bearer <token>" }
    }
  }
}
```

Hermes uses the same values in `~/.hermes/config.yaml` under `mcp_servers`. Restart the
client and call `stats`. The agent can now search, read, list domains, ingest and verify,
and every document it adds is stamped with its token name. The MCP handshake and
`GET /api/version` report the same build. An agent that should only search and read gets
`--scopes read`; it is refused on ingest and delete.

[MCP server](docs/mcp.md) has the client-specific forms, the read-only walkthrough and the
failure table. An agent that cannot speak MCP can use `lib-remote` over the same HTTP API.

## Dashboard

`/ui` is a read-only view for the person who owns the library: totals, activity over
the last 90 days, topics, contributors, file types and chunk shape, search trends, the
recent documents, a search box and a document reader.

Open `http://<host>:8765/ui` and paste any token with read access. The token is kept in
an HttpOnly cookie and is accepted for safe requests only, so the dashboard can read the
library but can never ingest or delete. Search trends come from the `search_log` table
agents fill as they query; set `STACKS_SEARCH_LOG=0` to stop recording.

## Requirements

Linux with systemd, Python 3.10+, and a package manager (apt, dnf, yum or zypper). The
installer handles the rest. Tested on Debian 13 and Ubuntu 26.04.

## What the installer does

1. Installs `python3` and `python3-venv` if missing.
2. Creates a `stacks` system user and the library tree (`/var/lib/stacks`).
3. Copies the code to `/opt/stacks`, builds a venv, installs the dependencies.
4. Generates the first API token in `/etc/stacks/tokens.json` (mode 600).
5. Installs `stacks.service`, starts it, and waits for `/healthz` to answer.
6. Puts `lib`, `lib-remote` and `stacks-token` in `/usr/local/bin`.

Re-running the installer upgrades the code in place: documents, tokens and configuration
are left alone.

## Three surfaces, one index

Each operation is available from the CLI and the HTTP API. Most are MCP tools as well.

| Task | CLI | HTTP | MCP tool |
|---|---|---|---|
| Search | `lib search "retention"` | `GET /api/search?q=retention` | `search` |
| List domains | `lib domains` | `GET /api/domains` | `list_domains` |
| List | `lib ls --domain work` | `GET /api/docs` | `list_documents` |
| Who added it | `lib ls --added-by research` | `GET /api/docs?added_by=research` | `list_documents` |
| Read | `lib read doc:0099a5f9beff` | `GET /api/doc/{id}?text=1` | `get_document` |
| Store text | `lib ingest note.md` | `POST /api/ingest` | `ingest_text` |
| Compare | `lib diff doc:{id} --file new` | `POST /api/doc/{id}/diff` | `diff_document` |
| Check | `lib verify` | `GET /api/verify` | `verify_library` |
| Delete | `lib rm doc:{id}` | `DELETE /api/doc/{id}` | (deliberately absent) |

Domains are free-form buckets (`research`, `work`, `personal`); they are how you keep one
library instead of five. `lib domains` lists the active ones before an ingest invents a
near-duplicate. `--source-url` is what keeps a citation reproducible months later, so pass
it whenever the text came from the web; `ingest_text` requires it unless the caller passes
`allow_no_source`.

Every document records who added it: the token name for an agent, `local:<user>` for the
CLI. Documents stored before attribution existed count as `unknown`. `lib ls --added-by
my-agent` shows one agent's contribution, `lib search --added-by my-agent` restricts a
query to it, and `lib stats` counts contributors.

Supported inputs: `.pdf`, `.md`, `.markdown`, `.txt`, `.html`, `.htm`, `.docx`. An ingest
that yields no text (empty file, scanned PDF with no text layer) is rejected rather than
stored: an empty document looks citable while holding nothing.

## Commands

```
lib ingest FILE|DIR [--domain NAME] [--tags a,b] [--source-url URL] [--title TEXT]
                    [--replace doc:ID] [--dry-run] [--added-by NAME]
lib search "query" [--limit 8] [--domain NAME] [--since YYYY-MM-DD] [--tag NAME]
                    [--added-by NAME] [--json]
lib open doc:ID          # metadata
lib domains              # active domains, with counts and last activity
lib ls [--domain NAME] [--tag NAME] [--added-by NAME]   # newest first, with source URLs
lib read doc:ID          # full text
lib read chunk:ID:N      # one chunk
lib rm doc:ID            # delete document, text and original
lib diff doc:ID --file new.html   # what changed since this copy was stored
lib verify               # index and files agree?
lib reindex-aliases      # rebuild old-id aliases from the sidecars
lib stats
```

Every command takes `--json`, because half the callers are programs.

## Keeping a source current

`diff` re-extracts the stored original and compares it with a newer copy of the same
source. It writes nothing, so it is safe to point at a page you have not decided to keep
yet.

```bash
lib diff doc:0099a5f9beff --file new.html              # unified diff + summary
lib diff doc:0099a5f9beff --file new.html --exit-code  # exit 1 when anything changed
```

It prints `+12 -3 lines, 2 hunks, 1841 -> 1869 words`. `--ignore-whitespace` suppresses
reformatting noise; `--max-lines` caps how much diff comes back, while the summary still
describes the whole change.

Replacing is one step. The new copy inherits the old title, domain, source URL and tags.
The old row and files go only after the new one is stored, and the sidecar records what
it replaced.

```bash
lib diff doc:0099a5f9beff --file new.html --exit-code || \
  lib ingest new.html --replace doc:0099a5f9beff
```

Old ids keep resolving. A replaced `doc:` id answers with `resolved_from`, `resolved_at`
and `resolved_by`. A `chunk:` id from before the replace returns that ordinal from the
replacement and sets `passage_moved: true`, so the caller re-searches instead of quoting a
paragraph that moved. A deleted document answers `410` with `deleted_at` and `deleted_by`
instead of disappearing.

`ingest --dry-run` reports chunks and words without writing. `lib verify` checks the index
against the files on disk: FTS integrity, missing originals or text, sha256 mismatches, and
files no row claims. It also reports documents with no recorded source and contributors it
cannot name, without failing on them. It exits non-zero when the index and the files
disagree.

Stacks never fetches a URL itself. The caller brings the bytes; `diff` and `ingest` only
record where they came from.

## Security posture

- **LAN-first.** It binds `0.0.0.0` with no TLS and no rate limiting, which is deliberate
  for a trusted network. Put a reverse proxy in front before it leaves that network.
- **Tokens, not accounts.** Each client gets a bearer token with `read` or `write` scope.
  Tokens live in one file, mode 600, re-read on every request, so rotation needs no
  restart.
- **Writes leave a trail.** Every ingest and delete through the API appends a JSON line:
  client, time, action, document id and source URL. Command-line writes record the
  contributor in each document's sidecar instead. Deletes are permanent; there is no trash
  can.

The full threat model is in [SECURITY.md](SECURITY.md).

## What it is not

Stacks is a filing cabinet with a search index. It does not download, crawl, bypass
paywalls or DRM, or talk to indexers, trackers or streaming services. There is no
`ingest_url` endpoint: content arrives because you or an agent handed it over.

What you store is your responsibility, the same as any folder on your disk. The
`source_url` field records where a document came from; it does not fetch anything.

## Documentation

| Page | What is in it |
|---|---|
| [MCP server](docs/mcp.md) | Endpoint, tokens, client config, read-only agents |
| [REST API](docs/api.md) | Endpoints, scopes, status codes |
| [Citations](docs/citations.md) | Id format, lifetime, what happens after a replace or delete |
| [Configuration](docs/configuration.md) | Environment variables, allowed hosts |
| [Operations](docs/operations.md) | Security posture, backup and restore, on-disk layout |
| [Docker](docs/docker.md) | Image, compose file, first token |
| [Changelog](CHANGELOG.md) | What changed, and when |

## Legal

Stacks is MIT-licensed software. It ships no content and no index; everything in a
library was put there by whoever runs it. Indexing does not grant rights: you need to be
allowed to hold the copy you give Stacks and to keep the text it extracts. The intended
use is private search of material you lawfully have; redistributing the text or the index
is not something this project does or helps you do.

The name refers to this project. It is not affiliated with any other project called
Stacks.

## License

MIT. See [LICENSE](LICENSE).
