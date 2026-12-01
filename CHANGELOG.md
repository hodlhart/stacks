# Changelog

All notable changes to Stacks. Dates are ISO 8601.

## 0.2.1 — 2026-12-01

**Core**

- Documents record `added_by`: the name of the token that ingested them. It is written to
  the `docs` table and the `meta/<id>.json` sidecar, and inherits on a rebuild so a
  re-ingest from stored originals keeps the original contributor.
- `search(added_by=)` and `list_docs(added_by=)` filter on it; `unknown` matches documents
  stored before attribution existed. `stats()` reports a `contributors` count.
- Existing databases migrate on connect: the column is added if missing, no rebuild.

**Surfaces**

- `added_by` on `/api/doc/<id>`, `/api/docs` and `/api/search`, plus `added_by=` filters;
  it is taken from the bearer token, never the payload.
- MCP `search` and `list_documents` accept `added_by`.
- CLI `ls` and `search` accept `--added-by` and print the contributor; `ingest --added-by`
  names the contributor for a local ingest (remote ingests use the token).

## 0.2.0 — 2026-11-30

**Core**

- `ingest --replace doc:<id>`: one-step refresh. The new copy inherits title, domain,
  source URL and tags; the old row and files are removed only after the new one is
  stored, and the sidecar records `replaces`.
- `ingest --dry-run`: extract and chunk without writing, reporting chunks and words.
- `verify()`: FTS5 integrity check, missing text or originals, sha256 mismatches, and
  files that no row claims.
- `search --tag` and `ls --tag`: tags are queryable instead of write-only.
- `list_docs` returns `source_url` and `fetched_at`, so a refresher knows what to
  refetch and how old the copy is.
- `lib ls`: the local CLI had no listing verb at all.

**Surfaces**

- `POST /api/doc/<id>/diff`, `GET /api/verify`, and `replace` / `dry_run` on
  `/api/ingest`; `tag` on `/api/search` and `/api/docs`.
- MCP gains `diff_document` and `verify_library`, plus `replace_doc` on `ingest_text`
  and `tag` on `search`.

**Distribution**

- Dockerfile and compose file, tested end to end: health, first token, ingest, verify.
- README split into `docs/` (MCP, API, configuration, operations, Docker).
- README written as a product page: positioning, how it works, quick start, surfaces.

## 0.1.0 — 2026-11-30

First public release.

**Core**

- Ingest PDF, Markdown, plain text, HTML and DOCX; the original is stored untouched,
  extracted text beside it, and provenance in a sidecar.
- ~650-word chunks with 80-word overlap, indexed in SQLite FTS5 (WAL mode).
- BM25 search with domain and date filters, whole-document and per-chunk reads.
- Delete removes the index rows, extracted text, sidecar and original together.
- Diff compares a stored document with a newer copy of its source: unified output,
  added/removed/hunk counts, `--exit-code` for scripts, and no writes.
- Ingest is idempotent by content hash; a matching sidecar restores the original
  title, domain and source URL instead of collapsing it into `inbox`.
- Empty files and text-free scans are rejected rather than stored.

**Surfaces**

- `lib` — local CLI.
- `lib-remote` — same commands over HTTP, standard library only.
- REST API with bearer tokens scoped `read` or `write`, plus `DELETE /api/doc/<id>`.
- MCP server over Streamable HTTP with `search`, `get_document`, `get_chunk`,
  `diff_document`, `stats`, `list_documents` and `ingest_text`.
- Audit log at `/var/log/stacks/ingest.jsonl` for every ingest, diff and delete.

**Operations**

- One-step installer for Debian/Ubuntu and RHEL-family hosts: user, venv, systemd unit,
  first token, health check.
- systemd hardening (`ProtectSystem=strict`, `PrivateDevices`, `ProtectHome`, and
  read-write paths limited to the library and logs).
- `stacks-token` for adding, rotating and removing tokens; the server re-reads the
  token file per request, so changes apply without a restart.
- Weekly log rotation for the audit log.
