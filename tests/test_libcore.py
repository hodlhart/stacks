"""Core behavior tests: ingest, search, read, delete, domains, dedupe.

Run with:  python3 -m unittest discover -s tests -v
Only text inputs are used, so PyMuPDF is not required for this suite.
"""
import json
import re
import sqlite3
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

    def test_diff_identical(self):
        self.write("a.md", "line one\nline two\n")
        res = libcore.ingest(str(self.root / "a.md"), domain="garden")
        out = libcore.diff_doc(res["id"], "line one\nline two\n")
        self.assertFalse(out["changed"])
        self.assertEqual(out["added"], 0)
        self.assertEqual(out["removed"], 0)

    def test_diff_reports_change(self):
        self.write("b.md", "alpha\nbeta\ngamma\n")
        res = libcore.ingest(str(self.root / "b.md"), domain="garden")
        out = libcore.diff_doc(res["id"], "alpha\nBETA\ngamma\ndelta\n")
        self.assertTrue(out["changed"])
        self.assertEqual(out["added"], 2)
        self.assertEqual(out["removed"], 1)
        self.assertIn("+BETA", out["diff"])
        self.assertIn("@@", out["diff"])

    def test_diff_unknown_document(self):
        self.assertIsNone(libcore.diff_doc("deadbeef0000", "anything"))

    def test_diff_truncates(self):
        self.write("c.md", "\n".join(f"line {i}" for i in range(300)))
        res = libcore.ingest(str(self.root / "c.md"), domain="garden")
        candidate = "\n".join(f"other {i}" for i in range(300))
        out = libcore.diff_doc(res["id"], candidate, max_lines=10)
        self.assertTrue(out["truncated"])
        self.assertEqual(len(out["diff"].splitlines()), 10)

    def test_diff_from_file(self):
        self.write("d.md", "first\nsecond\n")
        res = libcore.ingest(str(self.root / "d.md"), domain="garden")
        candidate = self.write("d-v2.md", "first\nsecond\nthird\n")
        out = libcore.diff_bytes(res["id"], candidate.read_bytes(), candidate.name)
        self.assertTrue(out["changed"])
        self.assertEqual(out["added"], 1)

    def test_replace_keeps_provenance(self):
        first = self.write("first.md", "old content about orchards\n")
        res = libcore.ingest(str(first), domain="garden", tags=["fruit"],
                             source_url="https://example.com/x", title="Orchard notes")
        second = self.write("second.md", "new content about orchards and frost\n")
        out = libcore.ingest(str(second), replace=res["id"])
        self.assertEqual(out["status"], "ok")
        self.assertEqual(out["replaced"], f"doc:{res['id']}")
        self.assertNotEqual(out["id"], res["id"])
        meta = libcore.open_doc(out["id"])
        self.assertEqual(meta["title"], "Orchard notes")
        self.assertEqual(meta["domain"], "garden")
        self.assertEqual(meta["source_url"], "https://example.com/x")
        # The old id keeps resolving instead of going dark.
        old = libcore.open_doc(res["id"])
        self.assertIsNotNone(old)
        self.assertEqual(old["doc_id"], f"doc:{out['id']}")
        self.assertEqual(old["resolved_from"], f"doc:{res['id']}")
        self.assertEqual(libcore.stats()["documents"], 1)

    def test_replace_missing_document(self):
        path = self.write("x.md", "anything\n")
        out = libcore.ingest(str(path), replace="deadbeef0000")
        self.assertEqual(out["status"], "error")

    def test_dry_run_writes_nothing(self):
        path = self.write("dry.md", "dry run body\n")
        out = libcore.ingest(str(path), domain="garden", dry_run=True)
        self.assertEqual(out["status"], "dry-run")
        self.assertEqual(out["chunks"], 1)
        self.assertEqual(libcore.stats()["documents"], 0)
        self.assertFalse((self.root / "originals" / "garden").exists())

    def test_tag_filter(self):
        p1 = self.write("t1.md", "shared word alpha")
        p2 = self.write("t2.md", "shared word beta")
        libcore.ingest(str(p1), domain="garden", tags=["fruit"])
        libcore.ingest(str(p2), domain="garden", tags=["tools"])
        self.assertEqual(len(libcore.search("shared", tag="fruit")), 1)
        self.assertEqual(len(libcore.list_docs(tag="fruit")), 1)
        self.assertEqual(len(libcore.list_docs(tag="nope")), 0)

    def test_domains_lists_only_active_domains(self):
        a = self.write("a.md", "orchard frost notes\n")
        b = self.write("b.md", "orchard pruning notes\n")
        c = self.write("c.md", "unrelated inbox note\n")
        libcore.ingest(str(a), domain="garden")
        libcore.ingest(str(b), domain="garden")
        libcore.ingest(str(c))
        rows = libcore.domains()
        self.assertEqual([r["name"] for r in rows], ["garden", "inbox"])
        self.assertEqual(rows[0]["documents"], 2)
        self.assertGreater(rows[0]["words"], 0)
        self.assertTrue(rows[0]["last_added"])
        inbox = libcore.list_docs(domain="inbox")[0]["doc_id"]
        libcore.delete_doc(inbox)
        self.assertEqual([r["name"] for r in libcore.domains()], ["garden"])

    def test_replace_preserves_first_seen_and_attribution(self):
        first = self.write("first.md", "old body about quinces\n")
        res = libcore.ingest(str(first), domain="garden", added_by="research",
                             source_url="https://example.com/q")
        before = libcore.open_doc(res["id"])
        second = self.write("second.md", "new body about quinces and rot\n")
        out = libcore.ingest(str(second), replace=res["id"], added_by="archivist")
        meta = libcore.open_doc(out["id"])
        self.assertEqual(meta["added_at"], before["added_at"])
        self.assertEqual(meta["added_by"], "research")
        self.assertEqual(meta["updated_by"], "archivist")
        self.assertTrue(meta["updated_at"])

    def test_deleted_document_leaves_a_tombstone(self):
        path = self.write("gone.md", "temporary document\n")
        res = libcore.ingest(str(path), domain="garden", added_by="research",
                             source_url="https://example.com/gone")
        deleted = libcore.delete_doc(res["id"], actor="archivist")
        self.assertEqual(deleted["source_url"], "https://example.com/gone")
        self.assertIsNone(libcore.open_doc(res["id"]))
        gone = libcore.tombstone(res["id"])
        self.assertIsNotNone(gone)
        self.assertEqual(gone["deleted_by"], "archivist")
        self.assertTrue(gone["deleted_at"])
        self.assertTrue(libcore.verify()["ok"])  # the tombstone is not an orphan

    def test_old_chunk_ref_resolves_and_says_the_passage_moved(self):
        first = self.write("c1.md", "# Heading\n\nold paragraph about medlars\n")
        res = libcore.ingest(str(first), domain="garden")
        second = self.write("c2.md", "# Heading\n\nnew paragraph about medlars\n")
        out = libcore.ingest(str(second), replace=res["id"])
        chunk = libcore.read_chunk(f"chunk:{res['id']}:000", full=True)
        self.assertEqual(chunk["doc_id"], f"doc:{out['id']}")
        self.assertTrue(chunk["passage_moved"])
        self.assertIn("new paragraph", chunk["text"])

    def test_reindex_aliases_rebuilds_from_sidecars(self):
        first = self.write("r1.md", "first revision\n")
        res = libcore.ingest(str(first), domain="garden")
        second = self.write("r2.md", "second revision\n")
        out = libcore.ingest(str(second), replace=res["id"])
        db = libcore.connect()
        db.execute("delete from doc_alias")
        db.commit()
        db.close()
        self.assertIsNone(libcore.open_doc(res["id"]))
        self.assertEqual(libcore.reindex_aliases()["aliases"], 1)
        again = libcore.open_doc(res["id"])
        self.assertEqual(again["doc_id"], f"doc:{out['id']}")

    def test_verify_reports_provenance_without_failing(self):
        res = libcore.ingest_bytes(b"legacy body without source\n", "legacy.md",
                                   domain="garden", added_by="")
        self.assertEqual(res["status"], "ok")
        out = libcore.verify()
        self.assertEqual(out["provenance"]["missing_source"], 1)
        self.assertEqual(out["provenance"]["unknown_contributor"], 1)
        self.assertTrue(out["ok"])

    def test_version_matches_the_changelog(self):
        changelog = (Path(__file__).resolve().parents[1] / "CHANGELOG.md").read_text()
        top = ""
        for line in changelog.splitlines():
            match = re.match(r"##\s+(\d+\.\d+\.\d+)", line)
            if match:
                top = match.group(1)
                break
        self.assertEqual(top, libcore.VERSION)

    def test_verify_clean_then_broken(self):
        p = self.write("v.md", "verify body\n")
        res = libcore.ingest(str(p), domain="garden")
        self.assertTrue(libcore.verify()["ok"])
        (self.root / "text" / f"{res['id']}.md").unlink()
        out = libcore.verify()
        self.assertFalse(out["ok"])
        self.assertIn(res["id"], out["problems"]["missing_text"])

    def test_attribution_survives_every_surface(self):
        p = self.write("a.md", "attribution body alpha\n")
        res = libcore.ingest(str(p), domain="garden", added_by="research")
        self.assertEqual(res["added_by"], "research")
        self.assertEqual(libcore.open_doc(res["id"])["added_by"], "research")
        self.assertEqual(libcore.search("attribution")[0]["added_by"], "research")
        self.assertEqual(len(libcore.list_docs(added_by="research")), 1)
        self.assertEqual(len(libcore.list_docs(added_by="other")), 0)
        self.assertEqual(libcore.stats()["contributors"], {"research": 1})
        sidecar = json.loads((self.root / "meta" / f"{res['id']}.json").read_text())
        self.assertEqual(sidecar["added_by"], "research")

    def test_attribution_defaults_to_local_account(self):
        p = self.write("b.md", "attribution body beta\n")
        res = libcore.ingest(str(p))
        self.assertTrue(res["added_by"].startswith("local:"))

    def test_attribution_migrates_an_old_database(self):
        (self.root / "index").mkdir()
        db = sqlite3.connect(self.root / "index" / "library.db")
        db.execute("create table docs(id text primary key, path text, title text,"
                   " domain text, kind text, source_url text, fetched_at text,"
                   " added_at text, pages int, words int, size int, sha256 text,"
                   " tags text)")
        db.execute("insert into docs values('old000000000','x','t','d','md','','','',"
                   "null,1,1,'s','')")
        db.commit()
        db.close()
        p = self.write("c.md", "attribution body gamma\n")
        res = libcore.ingest(str(p), added_by="research")
        self.assertEqual(res["status"], "ok")
        self.assertIsNone(libcore.open_doc("old000000000")["added_by"])
        self.assertEqual(libcore.open_doc(res["id"])["added_by"], "research")

    def test_rebuild_keeps_the_original_contributor(self):
        p = self.write("d.md", "attribution body delta\n")
        first = libcore.ingest(str(p), added_by="research")
        (self.root / "index" / "library.db").unlink()
        again = libcore.ingest(str(p), added_by="someone-else")
        self.assertEqual(again["id"], first["id"])
        self.assertEqual(again["added_by"], "research")

    def test_natural_language_query_is_relaxed_and_reported(self):
        p = self.write("hosts.md", "The allowed hosts list is set in stacks.env.\n")
        libcore.ingest(str(p), domain="ops")
        meta = {}
        hits = libcore.search("how do I configure the allowed hosts", meta=meta)
        self.assertTrue(hits)
        self.assertTrue(meta["relaxed"])
        self.assertIsNone(meta["parse_error"])
        self.assertIn("allowed", meta["terms"])

    def test_keyword_query_is_not_relaxed(self):
        p = self.write("hosts.md", "The allowed hosts list is set in stacks.env.\n")
        libcore.ingest(str(p), domain="ops")
        meta = {}
        hits = libcore.search("allowed hosts", meta=meta)
        self.assertTrue(hits)
        self.assertFalse(meta["relaxed"])

    def test_unparseable_query_reports_an_error(self):
        p = self.write("hosts.md", "The allowed hosts list is set in stacks.env.\n")
        libcore.ingest(str(p), domain="ops")
        meta = {}
        libcore.search("(", meta=meta)
        self.assertTrue(meta["parse_error"])

    def test_long_block_is_split_before_chunking(self):
        text = " ".join(["word"] * (libcore.CHUNK_WORDS * 3))
        pieces = libcore.split_oversized(text)
        self.assertGreater(len(pieces), 1)
        self.assertTrue(all(len(p.split()) <= libcore.CHUNK_WORDS for p in pieces))
        chunks = libcore.chunk_blocks([{"heading": "big", "text": text, "page": None}])
        self.assertLessEqual(max(len(c["text"].split()) for c in chunks),
                             libcore.CHUNK_WORDS + libcore.OVERLAP_WORDS)

    def test_split_keeps_sentences_together(self):
        sentence = "This is a sentence about caves. "
        text = sentence * 400
        pieces = libcore.split_oversized(text)
        for piece in pieces[:-1]:
            self.assertTrue(piece.rstrip().endswith("."))

    def test_reindex_chunks_rewrites_a_legacy_oversized_chunk(self):
        body = " ".join(["legacy"] * 3000)
        p = self.write("legacy.md", body + "\n")
        res = libcore.ingest(str(p), domain="ops")
        db = sqlite3.connect(self.root / "index" / "library.db")
        db.execute("delete from chunks where doc_id=?", (res["id"],))
        db.execute("insert into chunks(doc_id,ord,heading,text,page_from,page_to)"
                   " values(?,?,?,?,?,?)", (res["id"], 0, "", body, None, None))
        db.execute("insert into chunks_fts(chunks_fts) values('rebuild')")
        db.commit()
        db.close()

        dry = libcore.reindex_chunks(doc_id=res["id"], dry_run=True)
        self.assertEqual(dry["rewritten"], 1)
        db = sqlite3.connect(self.root / "index" / "library.db")
        sizes = [len(t.split()) for (t,) in db.execute(
            "select text from chunks where doc_id=?", (res["id"],))]
        db.close()
        self.assertEqual(max(sizes), 3000)  # dry run wrote nothing

        out = libcore.reindex_chunks(doc_id=res["id"])
        self.assertEqual(out["rewritten"], 1)
        db = sqlite3.connect(self.root / "index" / "library.db")
        sizes = [len(t.split()) for (t,) in db.execute(
            "select text from chunks where doc_id=?", (res["id"],))]
        db.close()
        self.assertGreater(len(sizes), 1)
        self.assertLessEqual(max(sizes), libcore.CHUNK_WORDS + libcore.OVERLAP_WORDS)
        self.assertIn("legacy", libcore.search("legacy")[0]["snippet"])


if __name__ == "__main__":
    unittest.main()
