"""Surface tests: token scopes are enforced on both REST and MCP.

Run with:  python3 -m unittest discover -s tests -v
Requires the server dependencies (starlette, mcp) — see requirements.txt.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import libcore  # noqa: E402
import libserver  # noqa: E402


class SurfaceScopeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        libcore.set_root(self.root)
        self.tokens = self.root / "tokens.json"
        self.tokens.write_text(json.dumps({
            "reader": {"token": "read-token", "scopes": ["read"]},
            "writer": {"token": "write-token", "scopes": ["read", "write"]},
        }))
        libserver.TOKENS_FILE = self.tokens
        libserver.AUDIT_LOG = self.root / "audit.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def test_rest_ingest_refuses_read_only_token(self):
        from starlette.testclient import TestClient
        client = TestClient(libserver.app)
        res = client.post(
            "/api/ingest",
            json={"content": "read only", "filename": "x.md", "title": "x"},
            headers={"Authorization": "Bearer read-token"},
        )
        self.assertEqual(res.status_code, 403)
        self.assertIn("read-only", res.json()["error"])

    def test_rest_ingest_accepts_write_token(self):
        from starlette.testclient import TestClient
        client = TestClient(libserver.app)
        res = client.post(
            "/api/ingest",
            json={"content": "write body", "filename": "x.md", "title": "x"},
            headers={"Authorization": "Bearer write-token"},
        )
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json()["doc_id"].startswith("doc:"))

    def test_mcp_ingest_refuses_read_only_token(self):
        token = libserver.SCOPES.set(frozenset({"read"}))
        libserver.CLIENT.set("reader")
        try:
            res = libserver.ingest_text(content="probe", title="probe",
                                        domain="ops", source_url="internal:probe")
        finally:
            libserver.SCOPES.reset(token)
        self.assertEqual(res, {"error": "read-only token"})
        self.assertEqual(libcore.stats()["documents"], 0)

    def test_mcp_ingest_accepts_write_token(self):
        token = libserver.SCOPES.set(frozenset({"read", "write"}))
        libserver.CLIENT.set("writer")
        try:
            res = libserver.ingest_text(content="probe body", title="probe",
                                        domain="ops", source_url="internal:probe")
        finally:
            libserver.SCOPES.reset(token)
        self.assertTrue(res["doc_id"].startswith("doc:"))
        self.assertEqual(res["added_by"], "writer")

    def test_search_reports_relaxed(self):
        token = libserver.SCOPES.set(frozenset({"read", "write"}))
        libserver.CLIENT.set("writer")
        try:
            libserver.ingest_text(content="The allowed hosts list lives in stacks.env.",
                                  title="hosts", domain="ops",
                                  source_url="internal:hosts")
        finally:
            libserver.SCOPES.reset(token)
        res = libserver.search(query="how do I configure the allowed hosts")
        self.assertTrue(res["hits"])
        self.assertTrue(res["relaxed"])


if __name__ == "__main__":
    unittest.main()
