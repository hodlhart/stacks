# REST API

Every route authenticates with a bearer token and calls the same core the CLI does.

All endpoints except `/healthz` need `Authorization: Bearer <token>`.

| Method | Path | Scope | Purpose |
| --- | --- | --- | --- |
| GET | `/healthz` | none | liveness and counts |
| GET | `/api/version` | none | `{name, version}` |
| GET | `/api/stats` | read | documents, chunks, words, domains, contributors |
| GET | `/api/domains` | read | active domains, with document and word counts |
| GET | `/api/search?q=&limit=&domain=&since=&tag=&added_by=&full=` | read | BM25 search |
| GET | `/api/docs?limit=&domain=&tag=&added_by=` | read | recent documents |
| GET | `/api/doc/<id>?text=1` | read | metadata, optionally full text |
| GET | `/api/chunk/<doc>/<ord>` | read | one chunk |
| POST | `/api/ingest` | write | `{content}` or `{content_b64}` + filename, title, domain, source_url, source_path, tags; attributed to the calling token |
| DELETE | `/api/doc/<id>` | write | remove document, text, sidecar and original; answers 410 on a later read |
| GET | `/api/verify` | read | index and files agree? |
| GET | `/api/activity?days=90` | read | documents and words added per day |
| GET | `/api/breakdown` | read | file types, tags, sizes, chunk shapes |
| GET | `/api/trends?days=90&limit=10` | read | top and zero-result search queries |
| GET | `/ui` | none | dashboard page; sign in with a read token |

```bash
TOKEN="<the token printed by stacks-token add>"
curl -H "Authorization: Bearer $TOKEN" "http://127.0.0.1:8765/api/search?q=kevin&limit=3"
```

Every ingest, delete and diff made through the API appends a line to
`/var/log/stacks/ingest.jsonl`: the client name, the action, the document id and the status.
An ingest line adds the title, bytes and source URL; a delete line adds the source URL and
how many files were removed. Local CLI writes are recorded in the document's sidecar
(`added_by`, `added_at`) rather than this log.

Attribution is recorded on the document itself. `added_by` comes from the bearer token,
never from the request body, so a client cannot claim to be another one. It is returned by
`/api/doc/<id>`, `/api/docs` and `/api/search`, and both list and search accept
`added_by=` as a filter (`unknown` matches documents stored before attribution existed).

A document's own dates: `added_at` is first seen, `fetched_at` is when this copy was
fetched, and `updated_at` / `updated_by` describe the last replacement (empty if never
replaced). A replaced document keeps its `added_by`: the contributor belongs to the
document, while `updated_by` names whoever changed it.

## Search behaviour

`/api/search` (and the `search` tool) runs the query as typed first. When that returns
fewer than `limit` hits, it retries the meaningful terms OR-joined and sets
`"relaxed": true` in the response — so a question like "how do I configure allowed
hosts" finds the passage that "allowed hosts" finds. `"parse_error"` is non-null when
FTS5 could not parse the query at all, which is different from a query that simply
matched nothing.

## Old ids

`GET /api/doc/<id>` resolves a replaced id to the current document and adds
`resolved_from`, `resolved_at` and `resolved_by`. A chunk reference that went through a
replacement also carries `passage_moved: true`, because ordinals do not survive a rewrite.
A deleted document answers **410** with `deleted_at` and `deleted_by`; an id that never
existed answers 404. See [citations](citations.md).
