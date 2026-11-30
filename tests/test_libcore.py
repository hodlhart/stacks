"""Core behaviour tests: ingest, search, read, delete, domains, dedupe.

Run with:  python3 -m unittest discover -s tests -v
Only text inputs are used, so PyMuPDF is not required for this suite.
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import libcore  # noqa: E402


class CoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        libcore.set_root(self.tmp.name)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, text):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_round_trip(self):
        path = self.write("orchard.md", "# Orchard notes\n\nA late frost can damage the blossoms.\n")
        res = libcore.ingest(str(path), domain="garden", tags=["notes"], source_url="https://example.com/orchard")
        self.assertEqual(res["status"], "ok")
        self.assertGreaterEqual(res["chunks"], 1)

        hits = libcore.search("frost", domain="garden")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["doc_id"], f"doc:{res['id']}")
        self.assertEqual(hits[0]["source_url"], "https://example.com/orchard")

        meta = libcore.open_doc(res["id"])
        self.assertEqual(meta["domain"], "garden")
        body = libcore.read_chunk(f"doc:{res['id']}", full=True)
        self.assertIn("frost", body["text"].lower())

        out = libcore.delete_doc(res["id"])
        self.assertEqual(out["status"], "deleted")
        self.assertEqual(libcore.search("frost"), [])
        self.assertFalse((self.root / "originals" / "garden").exists()
                         and any((self.root / "originals" / "garden").iterdir()))

    def test_empty_file_rejected(self):
        path = self.write("empty.md", "")
        self.assertIsNone(libcore.ingest(str(path)))
        self.assertEqual(libcore.stats()["documents"], 0)

    def test_blank_whitespace_rejected(self):
        path = self.write("blank.md", "\n\n   \n")
        self.assertIsNone(libcore.ingest(str(path)))
        self.assertEqual(libcore.stats()["documents"], 0)

    def test_duplicate_is_idempotent(self):
        path = self.write("note.md", "One steady sentence about libraries.\n")
        first = libcore.ingest(str(path), domain="inbox")
        second = libcore.ingest(str(path), domain="inbox")
        self.assertEqual(first["status"], "ok")
        self.assertEqual(second["status"], "duplicate")
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(libcore.stats()["documents"], 1)

    def test_domain_filter(self):
        self.write("a.md", "alpha content about orchards")
        self.write("b.md", "beta content about orchards")
        libcore.ingest(str(self.root / "a.md"), domain="farm")
        libcore.ingest(str(self.root / "b.md"), domain="garden")
        self.assertEqual(len(libcore.search("orchards", domain="farm")), 1)
        self.assertEqual(len(libcore.search("orchards", domain="garden")), 1)
        self.assertEqual(libcore.search("orchards", domain="missing"), [])

    def test_unsupported_extension(self):
        path = self.write("binary.exe", "not really an executable")
        self.assertIsNone(libcore.ingest(str(path)))

    def test_delete_missing(self):
        self.assertEqual(libcore.delete_doc("deadbeef0000")["status"], "missing")

    def test_stats_shape(self):
        self.write("s.md", "words words words")
        libcore.ingest(str(self.root / "s.md"))
        s = libcore.stats()
        for key in ("documents", "chunks", "words", "bytes", "domains", "root"):
            self.assertIn(key, s)


if __name__ == "__main__":
    unittest.main()
