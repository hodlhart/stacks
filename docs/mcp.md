# MCP server

Stacks serves MCP over Streamable HTTP at `/mcp`, on the same port and in the same process
as the REST API, and reports the same version in the handshake as `GET /api/version`. The
server exposes fourteen tools: `search`, `list_domains`, `list_documents`, `get_document`,
`get_chunk`, `diff_document`, `verify_library`, `stats`, `version`, `activity`,
`breakdown`, `search_trends`, `ingest_text` and `delete_document`.

## 1. Create a token

```bash
sudo stacks-token add agent --scopes read,write
```

It prints a 48-character token once. Give an agent that only reads a `--scopes read`
token instead; it can search and read but not ingest or delete. Tokens are re-read on
every request, so a new one works immediately without a restart.

Give each agent its own token rather than sharing one. Nothing limits how many agents
use the server at once: reads are concurrent, writes are serialized by SQLite, and the
token name is stamped on every document that agent stores, so the library itself says who
added what. `search` and `list_documents` take `added_by` to filter on it.

## 2. Point a client at it

The endpoint is plain Streamable HTTP with a bearer token, so any MCP client that supports
HTTP transports works. The shape is the same everywhere; only the file name differs.

```json
{
  "mcpServers": {
    "stacks": {
      "type": "http",
      "url": "http://stacks.lan:8765/mcp",
      "headers": { "Authorization": "Bearer <token-from-step-1>" }
    }
  }
}
```

A client that configures servers in YAML instead:

```yaml
mcp_servers:
  stacks:
    url: "http://stacks.lan:8765/mcp"
    headers:
      Authorization: "Bearer <token-from-step-1>"
    timeout: 60
    connect_timeout: 20
```

Use the host name here that the server is configured to accept (see
[Allowed hosts](configuration.md)). `127.0.0.1` works when the client runs on the same
machine; a LAN name or address when it does not.

## 3. Check it

Ask the client to list tools, then call `stats`. A correct answer looks like
`{"documents": 25, "chunks": 87, ...}`. Some clients namespace tools as
`<server>__<tool>` (for example `stacks__search` or `stacks__get_document`), and some use a
`mcp__<server>__<tool>` form. Either way, the names are the fourteen listed above.

If the tools do not appear:

| Symptom | Cause | Fix |
| --- | --- | --- |
| `421 Misdirected Request` in the Stacks log | `Host` header not allowed | add `host:port` to `STACKS_ALLOWED_HOSTS` |
| `401 Unauthorized` | wrong or missing token | `stacks-token rotate agent`, update the client |
| connection refused | service down or wrong port | `systemctl status stacks.service` |
| nothing in the log at all | the client cannot resolve the name | use the LAN address, check DNS |

## 4. What an agent should do with it

The tool descriptions carry the working rules; this is the short version.

- **Search before answering from memory.** `search` returns chunk ids, titles, headings
  and source URLs with BM25 scores.
- **Quote from `get_chunk` or `get_document`, not from the snippet.** Snippets are
  trimmed for ranking, not for quoting.
- **Cite the chunk id** (`chunk:<doc>:<ord>`) or the document id (`doc:<id>`).
- **Store what it relied on.** `ingest_text` takes `content`, `title`, `source_url`,
  `domain` and `tags`. `source_url` is required and must be `http`, `https`, `internal` or
  `file`; for material with no linkable source, pass `allow_no_source: true` deliberately.
  That is what keeps the citation reproducible months later.
- **Call `list_domains` before choosing a domain.** Reusing an existing name keeps the
  corpus from growing both `research` and `research-notes`.
- **Old ids still resolve.** A replaced `doc:` id returns `resolved_from`; a moved chunk
  returns `passage_moved: true`, so re-search instead of quoting the wrong paragraph.
- **Check before trusting.** `diff_document` shows what changed in a source;
  `verify_library` checks the index against the files on disk.
- `get_document` returns at most 20,000 characters by default and says `truncated: true`
  when it cut; pass `max_chars` for more.

## 5. Agents without MCP

Any tool that can run a command can use `lib-remote`, which is standard library only:

```bash
export STACKS_URL=http://stacks.lan:8765
export STACKS_TOKEN_FILE=~/.stacks-token     # or export STACKS_TOKEN=...
lib-remote search "renewal requirements" --limit 5 --json
echo "note body" | lib-remote ingest --domain inbox --title "Note"
```

`lib` is the local CLI: it reads the library directly, as the service user. `lib-remote`
speaks HTTP and needs no filesystem access to the library.

## 6. A read-only agent

```bash
sudo stacks-token add research --scopes read
```

A read-only token can call every read tool and gets `403 read-only token` from
`ingest_text`, `delete_document` and `DELETE /api/doc/...`. That is the right scope for an agent that
summarizes, compares or answers questions but should never change the library.
