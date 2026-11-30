#!/usr/bin/env bash
# Smoke test against a running Stacks server.
#
#   STACKS_URL=http://127.0.0.1:8765 STACKS_TOKEN_FILE=~/.stacks-token ./tests/smoke.sh
set -euo pipefail

BASE=${STACKS_URL:-http://127.0.0.1:8765}
TOKEN=${STACKS_TOKEN:-$(cat "${STACKS_TOKEN_FILE:-$HOME/.stacks-token}")}
say() { printf '%-30s %s\n' "$1" "${2:-}"; }
fail() { echo "FAIL: $1" >&2; exit 1; }

code=$(curl -s -o /dev/null -w '%{http_code}' "$BASE/healthz")
[ "$code" = 200 ] || fail "healthz returned $code"
say healthz ok

code=$(curl -s -o /dev/null -w '%{http_code}' "$BASE/api/stats")
[ "$code" = 401 ] || fail "stats without a token returned $code, expected 401"
say "auth rejects missing token"

stats=$(curl -sS -H "Authorization: Bearer $TOKEN" "$BASE/api/stats")
echo "$stats" | grep -q '"documents"' || fail "stats did not return JSON counts"
say "stats $stats"

body=$(printf 'Smoke test %s for stacks.\n' "$(date +%s)")
created=$(curl -sS -X POST -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
    -d "{\"content\":\"$body\",\"filename\":\"smoke.md\",\"title\":\"Smoke test\",\"domain\":\"smoke\"}" \
    "$BASE/api/ingest")
doc=$(echo "$created" | sed -n 's/.*"doc_id":"\(doc:[^"]*\)".*/\1/p')
[ -n "$doc" ] || fail "ingest returned no doc_id: $created"
say "ingest $doc"

hits=$(curl -sS -H "Authorization: Bearer $TOKEN" "$BASE/api/search?q=Smoke")
echo "$hits" | grep -q 'smoke' || fail "search found nothing"
say "search ok"

text=$(curl -sS -H "Authorization: Bearer $TOKEN" "$BASE/api/doc/$doc?text=1")
echo "$text" | grep -q 'Smoke test' || fail "document text missing"
say "read ok"

deleted=$(curl -sS -X DELETE -H "Authorization: Bearer $TOKEN" "$BASE/api/doc/$doc")
echo "$deleted" | grep -q '"status":"deleted"' || fail "delete failed: $deleted"
say "delete ok"

after=$(curl -sS -H "Authorization: Bearer $TOKEN" "$BASE/api/search?q=Smoke")
echo "$after" | grep -q "$doc" && fail "document still searchable after delete"
say "cleanup ok"

echo
echo "all checks passed"
