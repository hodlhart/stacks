# Citations

A citation is a document id and, when you need the passage itself, a chunk id.

```
doc:<12 hex>          e.g. doc:0099a5f9beff
chunk:<12 hex>:<3 digits>   e.g. chunk:0099a5f9beff:002
```

The document id is the first twelve hex characters of the sha256 of the bytes that were
ingested. Re-ingesting identical bytes therefore returns `status: duplicate` and the same
id; different bytes are a different document, even when the title is the same.

## What an id promises

- **It resolves while the document exists.** `lib open`, `GET /api/doc/<id>` and
  `get_document` all accept it.
- **It keeps resolving after a replacement.** `ingest --replace` stores the old → new
  mapping in `doc_alias`, and reads follow it (up to ten hops). The response carries
  `resolved_from`, `resolved_at` and `resolved_by` so a caller can tell the citation moved.
- **A chunk id is a pointer into a specific copy.** After a replacement the old chunk id
  resolves to the *document*, sets `passage_moved: true`, and returns whatever now sits at
  that ordinal. Ordinals do not survive a rewrite; re-run `search` and cite the new chunk
  if the exact wording matters.
- **A deletion is recorded, not hidden.** `rm` writes `meta/<id>.gone.json` and
  `/api/doc/<id>` answers **410** with `deleted_at` and `deleted_by`, rather than 404.
  Nothing restores a deleted document, and no id resolves to it.

The alias table is derived data. If the index is rebuilt from `originals/` and `meta/`,
run `lib reindex-aliases` afterwards: the documents return, but the old → new map has to be
rebuilt from the `replaces` field in each sidecar.

## Citing in an answer

Quote from the stored text, not from memory, and name the document and page:

> Schedule P, p.2 (`doc:0099a5f9beff`)

For PDFs the chunk carries `pages`; for web and text sources it is `null`. If `fetched_at`
is old for a fast-moving source, say so: the citation is a record of what was fetched,
not a claim about the world today.

## After a rebuild

`index/library.db` can be rebuilt from `originals/` and `meta/`. The alias table lives in
that database, so run `lib reindex-aliases` afterwards. It rebuilds the old to new mapping
from the `replaces` field in each sidecar. Tombstones survive a rebuild because they are
files in `meta/`.
