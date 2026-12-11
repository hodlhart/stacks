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

    def test_ui_page_serves_html(self):
        from starlette.testclient import TestClient
        res = TestClient(libserver.app).get("/ui")
        self.assertEqual(res.status_code, 200)
        self.assertIn("Stacks", res.text)
        self.assertIn("Search trends", res.text)

    def test_cookie_login_reads_but_cannot_write(self):
        from starlette.testclient import TestClient
        client = TestClient(libserver.app)
        login = client.post("/ui/login", json={"token": "read-token"})
        self.assertEqual(login.status_code, 200)
        self.assertIn("stacks_session", login.cookies)
        self.assertEqual(client.get("/api/stats").status_code, 200)
        # The cookie is accepted for safe requests only.
        write = client.post("/api/ingest", json={"content": "x", "filename": "x.md",
                                                 "title": "x"})
        self.assertEqual(write.status_code, 401)

    def test_ui_login_rejects_an_unknown_token(self):
        from starlette.testclient import TestClient
        res = TestClient(libserver.app).post("/ui/login", json={"token": "nope"})
        self.assertEqual(res.status_code, 401)

    def test_activity_and_breakdown_endpoints(self):
        from starlette.testclient import TestClient
        client = TestClient(libserver.app)
        headers = {"Authorization": "Bearer write-token"}
        client.post("/api/ingest", json={"content": "activity body", "filename": "a.md",
                                         "title": "activity", "domain": "ops"},
                    headers=headers)
        activity = client.get("/api/activity?days=30", headers=headers).json()
        self.assertGreaterEqual(sum(a["documents"] for a in activity["activity"]), 1)
        breakdown = client.get("/api/breakdown", headers=headers).json()
        self.assertIn("md", breakdown["kinds"])
        self.assertGreaterEqual(breakdown["chunk_words"]["max"], 1)

    def test_search_is_logged_for_trends(self):
        from starlette.testclient import TestClient
        client = TestClient(libserver.app)
        headers = {"Authorization": "Bearer write-token"}
        client.post("/api/ingest", json={"content": "trend body about caves",
                                         "filename": "t.md", "title": "trend",
                                         "domain": "ops"}, headers=headers)
        client.get("/api/search?q=caves", headers=headers)
        client.get("/api/search?q=notfoundanywhere", headers=headers)
        trends = client.get("/api/trends?days=90", headers=headers).json()
        self.assertGreaterEqual(trends["total"], 2)
        queries = {row["query"] for row in trends["top"]}
        self.assertIn("caves", queries)
        zero = {row["query"] for row in trends["zero_result"]}
        self.assertIn("notfoundanywhere", zero)

    def test_rest_parity_tools_exist(self):
        names = {tool.name for tool in libserver.mcp._tool_manager.list_tools()}
        self.assertTrue({"version", "activity", "breakdown", "search_trends",
                         "delete_document"} <= names)

    def test_tool_annotations_mark_reads_and_destructive_writes(self):
        tools = {tool.name: tool for tool in libserver.mcp._tool_manager.list_tools()}
        self.assertTrue(tools["search"].annotations.read_only_hint)
        self.assertTrue(tools["version"].annotations.read_only_hint)
        self.assertTrue(tools["delete_document"].annotations.destructive_hint)
        self.assertFalse(tools["ingest_text"].annotations.destructive_hint)

    def test_delete_tool_requires_write_scope(self):
        token = libserver.SCOPES.set(frozenset({"read"}))
        libserver.CLIENT.set("reader")
        try:
            res = libserver.delete_document("doc:whatever")
        finally:
            libserver.SCOPES.reset(token)
        self.assertEqual(res, {"error": "read-only token"})

    def test_delete_tool_removes_a_document(self):
        token = libserver.SCOPES.set(frozenset({"read", "write"}))
        libserver.CLIENT.set("writer")
        try:
            made = libserver.ingest_text(content="delete me", title="gone", domain="ops",
                                         source_url="internal:gone")
            res = libserver.delete_document(made["doc_id"])
            after = libserver.get_document(made["doc_id"])
        finally:
            libserver.SCOPES.reset(token)
        self.assertEqual(res["status"], "deleted")
        self.assertIn("error", after)

    def test_version_and_metric_tools(self):
        self.assertEqual(libserver.version()["version"], libcore.VERSION)
        self.assertIn("activity", libserver.activity(30))
        self.assertIn("kinds", libserver.breakdown())
        self.assertIn("top", libserver.search_trends(30))


if __name__ == "__main__":
    unittest.main()
