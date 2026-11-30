# Changelog

All notable changes to Stacks. Dates are ISO 8601.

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
