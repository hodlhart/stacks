# REST API

Every route authenticates with a bearer token and calls the same core the CLI does.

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
