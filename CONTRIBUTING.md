# Contributing

Thanks for taking a look. This is a small project and it stays small on purpose:
standard library first, one core, three thin surfaces.

## Before you open a pull request

```bash
python3 -m unittest discover -s tests -v    # core behaviour
bash -n install.sh tests/smoke.sh           # shell syntax
python3 -m py_compile bin/*.py bin/lib bin/lib-remote bin/stacks-token
```

If your change touches the HTTP or MCP layer, also run the smoke test against a live
instance:

```bash
STACKS_URL=http://127.0.0.1:8765 STACKS_TOKEN_FILE=~/.stacks-token ./tests/smoke.sh
```

## Ground rules

- **One core.** Extraction, chunking, storage and search live in `libcore.py`. The CLI,
  the API and the MCP tools call it; they do not re-implement it.
- **No new services.** A pull request that adds Redis, Postgres, Elasticsearch or a
  message queue will be declined. SQLite is a feature.
- **No secrets, no personal paths.** Tokens come from `STACKS_TOKENS`; paths come from
  `LIBRARY_ROOT`. If you need a new setting, read it from the environment with a safe
  default.
- **Keep `lib-remote` dependency-free.** It must run on a bare Python 3 install.
- **Tests for behaviour, not coverage.** A test that proves a document survives ingest,
  search and delete is worth more than ten that assert a function exists.

## Commit messages

Short imperative subject, blank line, then why it changed. Reference an issue number
when there is one.

## Reporting bugs

Include the Stacks version (`lib stats` shows the library, not the build — use the git
tag), the surface you used (CLI, REST, MCP), and the exact request or command. Never
paste a token; rotate it with `stacks-token rotate <name>` if one leaked.
