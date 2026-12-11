# Changelog

All notable changes to Stacks. Dates are ISO 8601.

## 0.5.0 (2026-12-11)

- MCP now covers the full authenticated API. Added `version`, `activity`, `breakdown`,
  `search_trends` and `delete_document`; fourteen tools total. `delete_document`
  requires write scope, leaves the same tombstone as the REST delete, and is audited.
- Tool annotations: reads carry `readOnlyHint`, `ingest_text` is additive and
  idempotent, `delete_document` is destructive, so a client can tell them apart
  without parsing the description.

## 0.4.1 (2026-12-11)

- The dashboard's activity chart now draws the whole selected window, with empty days
  at zero height, instead of plotting only the days that had documents. It also shows
  the window total and the busiest day, so a sparse library still reads correctly.

## 0.4.0 (2026-12-11)

- Human dashboard at `/ui`: overview cards, activity chart, topics, contributors,
  file-type and chunk-shape breakdowns, search trends, recent documents, a search box
  and a document reader. It signs in with any token that has read access, kept in an
  HttpOnly cookie; the cookie is accepted for safe requests only, so a page can read
  the library but never write to it.
- New read endpoints: `/api/activity`, `/api/breakdown`, `/api/trends`.
- Searches are recorded (query, hit count, relaxed flag, client) in a `search_log`
  table so the dashboard can show what agents ask for and what they ask for and do
  not find. `STACKS_SEARCH_LOG=0` turns it off; entries older than 180 days are pruned.

## 0.3.4 (2026-12-11)

- `lib reindex-chunks` re-extracts a document's stored original and rebuilds its chunk
  rows and FTS entries in place, so a chunker change reaches the documents already in
  the library without changing ids, provenance, tags or citation aliases. It targets
  documents holding a chunk over the target size, supports `--doc`, `--dry-run` and
  `--all`, and reports the largest chunk before and after.

## 0.3.3 (2026-12-11)

- MCP tools now enforce token scopes. `ingest_text` refuses a token without `write`;
  before, the MCP middleware checked only that the token existed, so a read-only token
  could store documents while every REST write route refused it.
- Search falls back to an OR pass over the meaningful terms when the strict query comes
  up short, and reports `relaxed: true`. Natural-language questions such as "how do I
  configure allowed hosts" now find the passage that "allowed hosts" finds, instead of
  returning zero hits.
- A query FTS5 cannot parse is reported as `parse_error` rather than turning into an
  empty, indistinguishable result.
- Blocks larger than the chunk target are hard-split on sentence boundaries before
  chunking. One long PDF page or scraped article can no longer become a single
  thousands-of-words chunk.
- Tests: surface tests for scope enforcement on REST and MCP, relaxed-search reporting,
  parse errors, and chunk splitting. CI installs the server dependencies before running
  the suite so the surface tests can import the app.

## 0.3.2 (2026-12-01)

- Docker: `lib-remote` is on `PATH` inside the image, matching the installer, and compose
  reads `STACKS_ALLOWED_HOSTS` from the environment so a first run does not need the file
  edited to reach `/mcp` by IP.
- `lib-remote` reads its token from `STACKS_TOKEN` when set, as its help text already said;
  before, it only read the token file.

## 0.3.1 (2026-12-01)

- Delete audit lines carry `source_url`, and `/api/ingest` accepts `source_path`, so a
  remote ingest records the file it came from instead of only `api:<token>`. `lib-remote`
  sends it.
- The MCP instructions state that `ingest_text` requires `source_url`, matching what the
  tool already enforces.
- Docs: the audit line's fields are documented per action, and rebuilding the index from
  `originals/` now says to run `lib reindex-aliases` afterwards.

## 0.3.0 (2026-12-01)

**Citation lifetime**

- Old document ids resolve after a replacement: `doc_alias(old_id, new_id, at, by)` is
  written in the same transaction as the insert, and `open_doc` / `read_chunk` follow it
  (ten hops, cycle-safe), returning `resolved_from`, `resolved_at` and `resolved_by`.
- `chunk:<old>:<n>` resolves to the replacement document and sets `passage_moved: true`.
  Ordinals do not survive a rewrite, so the caller is told rather than handed a different
  paragraph as if it were the one it asked for.
- Delete writes `meta/<id>.gone.json` with who and when, and `/api/doc` answers 410 with
  that record instead of 404. `verify` does not count tombstones as orphans.
- `lib reindex-aliases` rebuilds the alias table from the `replaces` field in each sidecar.

**Dates and attribution**

- Replace keeps `added_at` (first seen) and `added_by` (the document's contributor) and
  records `updated_at` / `updated_by` for the replacement; `fetched_at` is the current
  copy's fetch time.
- `verify` reports `provenance.missing_source` and `provenance.unknown_contributor` without
  failing, so legacy gaps are visible instead of implied away.

**Identity**

- `VERSION` in `libcore`, `GET /api/version`, `lib --version`, `stats.version` and the MCP
  handshake carry the same string. A test fails when the changelog's top version and
  `VERSION` disagree.

**Enforcement**

- MCP `ingest_text` requires `source_url` (http, https, internal or file) unless the caller
  passes `allow_no_source=True`. Local file ingests are unaffected: they record
  `source_path`, and the HTTP ingest route still accepts files.

## 0.2.2 (2026-12-01)

**Core**

- `domains()`: active domains with document count, word count and last-added time, ordered
  by size. Built from a `group by` over the docs table, so a domain with no documents
  never appears.

**Surfaces**

- `GET /api/domains`, MCP `list_domains`, and `lib domains`. The MCP instructions tell an
  agent to call `list_domains` before choosing a domain for `ingest_text`, so filing reuses
  an existing name instead of inventing a near-duplicate.

## 0.2.1 (2026-12-01)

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

## 0.2.0 (2026-11-30)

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

## 0.1.0 (2026-11-30)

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

- `lib`: local CLI.
- `lib-remote`: same commands over HTTP, standard library only.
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
