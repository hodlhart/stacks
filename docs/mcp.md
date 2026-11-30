# MCP server

Stacks serves MCP over Streamable HTTP at `/mcp`, on the same port and in the same process as the REST API.

## Hermes integration

Stacks exposes an MCP server over Streamable HTTP at `/mcp`. Hermes registers it as a
normal MCP server and gets eight tools.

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
`mcp__stacks__ingest_text`, `mcp__stacks__diff_document` and `mcp__stacks__verify_library`.
Note the **double underscores** — Hermes namespaces MCP tools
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
