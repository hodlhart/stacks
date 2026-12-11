#!/usr/bin/env python3
"""libcore - storage and search core for the Stacks document library.

Everything the CLI does lives here so that other surfaces (HTTP, MCP) can
import the same code instead of re-implementing it. Set the root with
LIBRARY_ROOT or by calling set_root().
"""
import hashlib
import getpass
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import textwrap
import zipfile
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

try:
    import difflib
except ImportError:  # pragma: no cover - stdlib always present
    difflib = None

CHUNK_WORDS = 650
OVERLAP_WORDS = 80
VERSION = "0.5.0"

# Words that carry no signal in an FTS query. Used only by the relaxed second pass,
# never to rewrite a strict query the caller typed on purpose.
STOPWORDS = frozenset("""
a an and are as at be been but by can could did do does for from had has have how i if
in into is it its me my of on or our shall should so than that the their them then
there these they this to us was we were what when where which who why will with would
you your
""".split())

_root = Path(os.environ.get("LIBRARY_ROOT", Path.home() / "library"))


def set_root(path):
    global _root
    _root = Path(path).expanduser()


def root():
    return _root


def orig_dir():
    return _root / "originals"


def text_dir():
    return _root / "text"


def meta_dir():
    return _root / "meta"


def db_path():
    return _root / "index" / "library.db"


# ---------------------------------------------------------------- extraction
def extract_pdf(path):
    import pymupdf
    doc = pymupdf.open(path)
    blocks = []
    for i, page in enumerate(doc, 1):
        txt = page.get_text("text").strip()
        if txt:
            blocks.append({"text": txt, "page": i})
    doc.close()
    return blocks


def extract_text(_path):
    return [{"text": Path(_path).read_text(errors="ignore"), "page": None}]


class _HTMLText(HTMLParser):
    SKIP = {"script", "style", "head", "noscript"}

    def __init__(self):
        super().__init__()
        self.out, self._skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        elif tag in ("p", "div", "br", "li", "h1", "h2", "h3", "h4", "tr"):
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        elif tag in ("td", "th"):
            # keep table cells apart; TRaSH-style docs are mostly tables
            self.out.append(" | ")
        elif tag == "tr":
            self.out.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.out.append(data)


def extract_html(path):
    p = _HTMLText()
    p.feed(Path(path).read_text(errors="ignore"))
    return [{"text": re.sub(r"\n{3,}", "\n\n", "".join(p.out)).strip(), "page": None}]


def extract_docx(path):
    from xml.etree import ElementTree as ET
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml").decode("utf-8", "ignore")
    xml = re.sub(r"</w:p>", "\n\n", xml)
    text = "".join(ET.fromstring(xml).itertext())
    return [{"text": re.sub(r"\n{3,}", "\n\n", text).strip(), "page": None}]


EXTRACTORS = {
    ".pdf": extract_pdf, ".txt": extract_text, ".md": extract_text,
    ".markdown": extract_text, ".html": extract_html, ".htm": extract_html,
    ".docx": extract_docx,
}


# ---------------------------------------------------------------- chunking
def split_blocks(text):
    """Split into (heading, paragraph) blocks, tracking markdown headings."""
    heading = ""
    out = []
    for raw in re.split(r"\n\s*\n", text):
        block = raw.strip()
        if not block:
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", block)
        if m and "\n" not in block:
            heading = m.group(2).strip()
            out.append({"heading": heading, "text": heading, "kind": "heading"})
            continue
        out.append({"heading": heading, "text": block, "kind": "para"})
    return out


_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+")


def split_oversized(text, limit=CHUNK_WORDS):
    """Split one block into pieces of at most `limit` words.

    `split_blocks` keeps a paragraph intact, and a PDF page or a scraped article can
    be one block of several thousand words. `chunk_blocks` only flushes *between*
    blocks, so without this a single block became a single enormous chunk: bad for
    BM25, unusable through `get_chunk`, and hostile to an agent's context window.
    Sentence boundaries are preferred; a single sentence over the limit is split on
    word count.
    """
    if len(text.split()) <= limit:
        return [text]
    pieces, cur, cur_words = [], [], 0
    for sentence in _SENTENCE_BREAK.split(text):
        words = sentence.split()
        if not words:
            continue
        if len(words) > limit:  # one runaway sentence: split by words
            if cur:
                pieces.append(" ".join(cur))
                cur, cur_words = [], 0
            for i in range(0, len(words), limit):
                pieces.append(" ".join(words[i:i + limit]))
            continue
        if cur_words + len(words) > limit and cur:
            pieces.append(" ".join(cur))
            cur, cur_words = [], 0
        cur.append(sentence.strip())
        cur_words += len(words)
    if cur:
        pieces.append(" ".join(cur))
    return [p for p in pieces if p.strip()]


def chunk_blocks(blocks):
    """Accumulate blocks into ~CHUNK_WORDS chunks with a little overlap."""
    chunks, cur, cur_words, cur_page = [], [], 0, None

    def flush():
        nonlocal cur, cur_words, cur_page
        if not cur:
            return
        text = "\n\n".join(b["text"] for b in cur).strip()
        if text:
            chunks.append({
                "heading": cur[0]["heading"],
                "text": text,
                "page_from": cur_page,
                "page_to": cur[-1].get("page") or cur_page,
            })
        tail = text.split()[-OVERLAP_WORDS:]
        cur = [{"text": " ".join(tail), "heading": cur[-1]["heading"],
                "page": cur[-1].get("page")}] if tail else []
        cur_words = len(tail)
        cur_page = cur[-1].get("page") if cur else None

    for b in blocks:
        for piece in split_oversized(b["text"]):
            words = len(piece.split())
            if cur_page is None:
                cur_page = b.get("page")
            if cur_words + words > CHUNK_WORDS and cur:
                flush()
            cur.append({"text": piece, "heading": b.get("heading", ""),
                        "page": b.get("page")})
            cur_words += words
            if cur_words >= CHUNK_WORDS:
                flush()
    if cur:
        text = "\n\n".join(b["text"] for b in cur).strip()
        if text:
            chunks.append({"heading": cur[0]["heading"], "text": text,
                           "page_from": cur_page, "page_to": cur[-1].get("page") or cur_page})
    return chunks


# ---------------------------------------------------------------- storage
def connect():
    db_path().parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(db_path(), timeout=10)
    db.execute("pragma busy_timeout=5000")
    db.execute("pragma journal_mode=wal")
    db.executescript("""
    create table if not exists docs(
      id text primary key, path text, title text, domain text, kind text,
      source_url text, fetched_at text, added_at text, pages int, words int,
      size int, sha256 text, tags text, added_by text, updated_at text, updated_by text);
    create table if not exists chunks(
      id integer primary key autoincrement, doc_id text, ord int,
      heading text, text text, page_from int, page_to int);
    -- old ids keep resolving after a replace; derivable from each sidecar's "replaces"
    create table if not exists doc_alias(
      old_id text primary key, new_id text not null, at text, by text);
    create virtual table if not exists chunks_fts using fts5(
      heading, text, content='chunks', content_rowid='id',
      tokenize="unicode61 remove_diacritics 2");
    create index if not exists idx_chunks_doc on chunks(doc_id, ord);
    create table if not exists search_log(
      id integer primary key autoincrement, ts text, client text,
      query text, hits int, relaxed int);
    create index if not exists idx_search_log_ts on search_log(ts);
    """)
    # Added after the first release. CREATE TABLE IF NOT EXISTS never adds a
    # column to an existing database, so migrate on every connect.
    columns = {row[1] for row in db.execute("pragma table_info(docs)")}
    for column in ("added_by", "updated_at", "updated_by"):
        if column not in columns:
            db.execute(f"alter table docs add column {column} text")
    return db


def slug(s):
    s = re.sub(r"[^A-Za-z0-9]+", "-", s).strip("-").lower()
    return s[:60] or "doc"


def _previous_meta(doc_id, sha):
    """Return the stored sidecar when it belongs to this exact content."""
    p = meta_dir() / f"{doc_id}.json"
    if not p.exists():
        return None
    try:
        prev = json.loads(p.read_text())
    except (OSError, ValueError):
        return None
    return prev if prev.get("sha256") == sha else None


def ingest_bytes(data, filename, domain="inbox", tags=(), source_url="", title="",
                 source_path="", replace=None, dry_run=False, added_by=""):
    """Store one document from memory. Returns the same dict shape as ingest()."""
    caller = added_by
    ext = Path(filename).suffix.lower()
    if ext not in EXTRACTORS:
        return None
    if not data:
        return None
    sha = hashlib.sha256(data).hexdigest()
    doc_id = sha[:12]
    db = connect()
    row = db.execute("select title from docs where id=?", (doc_id,)).fetchone()
    if row:
        db.close()
        return {"id": doc_id, "title": row[0], "path": source_path or filename,
                "status": "duplicate"}

    # Replacement keeps the identity of the document the caller named: provenance is
    # inherited, and the old copy is removed only after the new one is safely stored.
    target = None
    if replace:
        target = open_doc(replace)
        if not target:
            db.close()
            return {"status": "error", "error": f"no such document to replace: {replace}"}
        title = title or target["title"]
        if domain == "inbox":
            domain = target["domain"]
        source_url = source_url or target.get("source_url", "")
        if not tags:
            sidecar = meta_dir() / f"{target['doc_id'].split(':')[1]}.json"
            try:
                tags = json.loads(sidecar.read_text()).get("tags", [])
            except (OSError, ValueError):
                tags = []

    prev = _previous_meta(doc_id, sha)
    tmp_name = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp:
            tmp.write(data)
            tmp_name = tmp.name
        blocks = EXTRACTORS[ext](tmp_name)
    except Exception as exc:
        print(f"extract failed: {filename}: {exc}", file=sys.stderr)
        db.close()
        return None
    finally:
        if tmp_name and os.path.exists(tmp_name):
            os.unlink(tmp_name)

    blocks = [b for b in blocks if b["text"].strip()]
    flat = []
    for b in blocks:
        for sb in split_blocks(b["text"]):
            sb["page"] = b.get("page")
            flat.append(sb)
    chunks = chunk_blocks(flat)
    if not chunks:
        # A failed fetch or a scanned PDF with no text layer must not become an
        # empty document in the index: it would look citable while holding nothing.
        db.close()
        return None
    words = sum(len(c["text"].split()) for c in chunks)
    pages = max([b.get("page") or 0 for b in blocks] or [0]) or None

    # Provenance: prefer explicit arguments, fall back to a previous sidecar so a
    # rebuild from stored originals keeps titles, domains and citation URLs.
    if prev:
        title = title or prev.get("title", "")
        if domain == "inbox":
            domain = prev.get("domain", domain)
        source_url = source_url or prev.get("source_url", "")
        tags = list(tags) or list(prev.get("tags", []))
    title = title or Path(filename).stem.replace("_", " ").strip()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if target:
        # A replacement is a new copy of an existing document: first-seen and the
        # original contributor belong to the document, not to whoever replaced it.
        fetched_at = now
        added_at = target.get("added_at") or now
        added_by = target.get("added_by") or caller
        updated_at, updated_by = now, caller
    else:
        # A rebuild from stored originals keeps the provenance it already had.
        fetched_at = (prev or {}).get("fetched_at") or now
        added_at = (prev or {}).get("added_at") or now
        added_by = (prev or {}).get("added_by") or caller
        updated_at = (prev or {}).get("updated_at") or ""
        updated_by = (prev or {}).get("updated_by") or ""

    if dry_run:
        db.close()
        return {"id": doc_id, "title": title, "domain": domain, "chunks": len(chunks),
                "words": words, "status": "dry-run",
                "would_replace": target["doc_id"] if target else None}

    for d in (orig_dir() / domain, text_dir(), meta_dir()):
        d.mkdir(parents=True, exist_ok=True)

    kept = prev.get("original") if prev else None
    if kept and (_root / kept).exists():
        dest = _root / kept
    else:
        dest = orig_dir() / domain / f"{doc_id}__{slug(title)}{ext}"
        if source_path and Path(source_path).is_file():
            shutil.copy2(source_path, dest)
        else:
            dest.write_bytes(data)

    md = text_dir() / f"{doc_id}.md"
    md.write_text("\n\n".join(f"## {c['heading']}\n\n{c['text']}" if c["heading"] else c["text"]
                              for c in chunks))
    (meta_dir() / f"{doc_id}.json").write_text(json.dumps({
        "id": doc_id, "title": title, "domain": domain, "kind": ext.lstrip("."),
        "source_url": source_url, "fetched_at": fetched_at, "added_at": added_at,
        "added_by": added_by, "updated_at": updated_at, "updated_by": updated_by,
        "sha256": sha, "size": len(data), "words": words, "pages": pages,
        "tags": list(tags), "original": str(dest.relative_to(_root)),
        "source_path": source_path or (prev or {}).get("source_path", ""),
        "replaces": target["doc_id"] if target else "",
    }, indent=1))

    db.execute("insert into docs(id,path,title,domain,kind,source_url,fetched_at,"
               "added_at,pages,words,size,sha256,tags,added_by,updated_at,updated_by)"
               " values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
        doc_id, str(dest.relative_to(_root)), title, domain, ext.lstrip("."),
        source_url, fetched_at, added_at, pages, words, len(data), sha,
        ",".join(tags), added_by, updated_at, updated_by))
    for i, c in enumerate(chunks):
        db.execute("insert into chunks(doc_id,ord,heading,text,page_from,page_to)"
                   " values(?,?,?,?,?,?)",
                   (doc_id, i, c["heading"], c["text"], c["page_from"], c["page_to"]))
    db.execute("insert into chunks_fts(rowid,heading,text) select id,heading,text"
               " from chunks where doc_id=?", (doc_id,))
    if target:
        # Same transaction as the insert: a crash can never leave an old id with
        # nowhere to resolve to.
        db.execute("insert into doc_alias(old_id,new_id,at,by) values(?,?,?,?)"
                   " on conflict(old_id) do update set new_id=excluded.new_id,"
                   " at=excluded.at, by=excluded.by",
                   (target["doc_id"].split(":")[1], doc_id, now, caller))
    db.commit()
    db.close()
    if target:
        delete_doc(target["doc_id"], actor=caller, tombstone=False)
    return {"id": doc_id, "title": title, "chunks": len(chunks), "words": words,
            "status": "ok", "replaced": target["doc_id"] if target else None,
            "added_by": added_by}


def ingest(path, domain="inbox", tags=(), source_url="", title="", replace=None,
           dry_run=False, added_by=""):
    src = Path(path).expanduser()
    if not src.is_file():
        return None
    ext = src.suffix.lower()
    if ext not in EXTRACTORS:
        print(f"skip (unsupported): {src}", file=sys.stderr)
        return None
    # A local ingest has no bearer token, so name the account that ran it and
    # let STACKS_CLIENT stand in when a wrapper wants a stable agent name.
    added_by = added_by or os.environ.get("STACKS_CLIENT") or f"local:{getpass.getuser()}"
    return ingest_bytes(src.read_bytes(), src.name, domain, tags, source_url, title,
                        source_path=str(src), replace=replace, dry_run=dry_run,
                        added_by=added_by)


# ---------------------------------------------------------------- search
_SEARCH_HEAD = """select c.id, c.doc_id, c.ord, c.heading, c.page_from, c.page_to,
                    d.title, d.domain, d.path, d.source_url, d.fetched_at,
                    snippet(chunks_fts, 1, '[', ']', '...', 14) as snip,
                    bm25(chunks_fts, 2.0, 1.0) as score, d.added_by
             from chunks_fts
             join chunks c on c.id = chunks_fts.rowid
             join docs d on d.id = c.doc_id
             where chunks_fts match ?"""


def _search_terms(query):
    """Words worth retrying when the strict query finds nothing."""
    return [t for t in re.findall(r"[A-Za-z0-9_]+", query)
            if len(t) > 1 and t.lower() not in STOPWORDS]


def search(query, limit=8, domain=None, since=None, full=False, tag=None, added_by=None,
           meta=None):
    """BM25 search, with a relaxed second pass for natural-language questions.

    FTS5 ANDs bare terms: "allowed hosts" matches, "how do I configure allowed
    hosts" matches nothing. When the strict query returns fewer than `limit` hits,
    the meaningful terms are retried OR-joined, and `meta["relaxed"]` reports which
    pass produced the rows. A query FTS5 cannot parse at all lands in
    `meta["parse_error"]` rather than looking like an empty library.
    """
    db = connect()
    sql = _SEARCH_HEAD
    params = []
    if domain:
        sql += " and d.domain = ?"
        params.append(domain)
    if since:
        sql += " and d.added_at >= ?"
        params.append(since)
    if tag:
        sql += " and ',' || d.tags || ',' like ?"
        params.append(f"%,{tag},%")
    if added_by:
        sql += " and coalesce(nullif(d.added_by,''),'unknown') = ?"
        params.append(added_by)
    sql += " order by score limit ?"

    def run(fts_query):
        return db.execute(sql, [fts_query] + params + [limit]).fetchall()

    terms = _search_terms(query)
    rows, parse_error, relaxed = [], None, False
    candidates = [query]
    if terms:
        candidates.append(" ".join(f'"{t}"' for t in terms))
    for candidate in candidates:
        if not candidate.strip():
            continue
        try:
            rows = run(candidate)
        except sqlite3.OperationalError as exc:
            parse_error, rows = str(exc), []
            continue
        parse_error = None
        if rows:
            break

    # Second pass: OR the meaningful terms. Only worth it when the strict pass
    # came up short and there is more than one term to widen.
    if len(rows) < limit and len(terms) > 1:
        try:
            wider = run(" OR ".join(f'"{t}"' for t in terms))
        except sqlite3.OperationalError as exc:
            parse_error = parse_error or str(exc)
        else:
            if len(wider) > len(rows):
                rows, relaxed, parse_error = wider, True, None

    out = []
    for r in rows:
        out.append({
            "chunk_id": f"chunk:{r[1]}:{r[2]:03d}",
            "doc_id": f"doc:{r[1]}",
            "title": r[6], "domain": r[7], "heading": r[3],
            "pages": f"{r[4]}-{r[5]}" if r[4] and r[4] != r[5] else (r[4] or None),
            "snippet": r[11] if full else textwrap.shorten(r[11] or "", 400, placeholder=" ..."),
            "source_url": r[9] or None, "fetched_at": (r[10] or "")[:10],
            "added_by": r[13] or None,
            "text_file": str(text_dir() / f"{r[1]}.md"),
            "score": round(-r[12], 4),
        })
    db.close()
    if meta is not None:
        meta["relaxed"] = relaxed
        meta["parse_error"] = parse_error
        meta["terms"] = terms
    return out


def stats():
    db = connect()
    docs = db.execute("select count(*), coalesce(sum(words),0), coalesce(sum(size),0)"
                      " from docs").fetchone()
    chunks = db.execute("select count(*) from chunks").fetchone()[0]
    doms = db.execute("select domain, count(*) from docs group by domain order by 2 desc").fetchall()
    contributors = db.execute(
        "select coalesce(nullif(added_by,''),'unknown') as who, count(*) from docs"
        " group by who order by 2 desc").fetchall()
    db.close()
    return {"version": VERSION, "documents": docs[0], "words": docs[1], "bytes": docs[2],
            "chunks": chunks, "domains": dict(doms), "contributors": dict(contributors),
            "root": str(_root)}


def domains():
    """Active domains, largest first. A domain exists only if a document does."""
    db = connect()
    rows = db.execute(
        "select coalesce(nullif(domain,''),'inbox') as name, count(*) as documents,"
        " coalesce(sum(words),0) as words, max(added_at) as last_added"
        " from docs group by name order by documents desc, name asc").fetchall()
    db.close()
    return [{"name": r[0], "documents": r[1], "words": r[2], "last_added": r[3]}
            for r in rows]


def activity(days=90):
    """Documents added per day, for the dashboard's activity chart."""
    days = max(1, min(int(days), 3650))
    db = connect()
    rows = db.execute("select substr(added_at,1,10) as day, count(*), coalesce(sum(words),0)"
                      " from docs where added_at >= date('now', ?)"
                      " group by day order by day", (f"-{days} days",)).fetchall()
    db.close()
    return [{"date": r[0], "documents": r[1], "words": r[2]} for r in rows]


def breakdown():
    """Type, tag, size and chunk-shape distributions for the dashboard."""
    db = connect()
    kinds = dict(db.execute(
        "select coalesce(nullif(kind,''),'?') as k, count(*) from docs group by k"
        " order by 2 desc").fetchall())
    tag_counts = {}
    for (raw,) in db.execute("select coalesce(tags,'') from docs"):
        for tag in raw.split(","):
            tag = tag.strip()
            if tag:
                tag_counts[tag] = tag_counts.get(tag, 0) + 1
    buckets = {"<10 KB": 0, "10-100 KB": 0, "100 KB-1 MB": 0, "1-10 MB": 0, ">10 MB": 0}
    for (size,) in db.execute("select coalesce(size,0) from docs"):
        if size < 10_000:
            buckets["<10 KB"] += 1
        elif size < 100_000:
            buckets["10-100 KB"] += 1
        elif size < 1_000_000:
            buckets["100 KB-1 MB"] += 1
        elif size < 10_000_000:
            buckets["1-10 MB"] += 1
        else:
            buckets[">10 MB"] += 1
    sizes = sorted(len(t.split()) for (t,) in db.execute("select text from chunks"))
    chunk_words = {
        "min": sizes[0] if sizes else 0,
        "median": sizes[len(sizes) // 2] if sizes else 0,
        "max": sizes[-1] if sizes else 0,
        "over_target": sum(1 for s in sizes if s > CHUNK_WORDS + OVERLAP_WORDS),
    }
    db.close()
    return {"kinds": kinds,
            "tags": [{"tag": t, "documents": c}
                     for t, c in sorted(tag_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:30]],
            "size_buckets": buckets, "chunk_words": chunk_words, "chunks": len(sizes)}


def log_search(query, hits, relaxed=False, client=""):
    """Record one search. Best effort: a dashboard signal must never fail a query."""
    if not query or not query.strip():
        return
    try:
        db = connect()
        db.execute("insert into search_log(ts,client,query,hits,relaxed) values(?,?,?,?,?)",
                   (datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    (client or "")[:60], query.strip()[:300], int(hits), 1 if relaxed else 0))
        db.execute("delete from search_log where ts < datetime('now','-180 days')")
        db.commit()
        db.close()
    except sqlite3.Error:
        pass


def search_trends(days=90, limit=10):
    """What agents asked for, and what they asked for and did not find."""
    days = max(1, min(int(days), 3650))
    limit = max(1, min(int(limit), 50))
    db = connect()
    top = db.execute(
        "select lower(trim(query)) as q, count(*) as c,"
        " sum(case when hits=0 then 1 else 0 end) as z"
        " from search_log where ts >= date('now', ?)"
        " group by q order by c desc, q limit ?", (f"-{days} days", limit)).fetchall()
    zero = db.execute(
        "select lower(trim(query)) as q, count(*) as c from search_log"
        " where ts >= date('now', ?) and hits=0 group by q order by c desc, q limit ?",
        (f"-{days} days", limit)).fetchall()
    daily = db.execute(
        "select substr(ts,1,10) as d, count(*), sum(case when hits=0 then 1 else 0 end)"
        " from search_log where ts >= date('now', ?) group by d order by d",
        (f"-{days} days",)).fetchall()
    total = db.execute("select count(*) from search_log where ts >= date('now', ?)",
                       (f"-{days} days",)).fetchone()[0]
    db.close()
    return {"total": total,
            "top": [{"query": r[0], "count": r[1], "zero": r[2] or 0} for r in top],
            "zero_result": [{"query": r[0], "count": r[1]} for r in zero],
            "daily": [{"date": r[0], "searches": r[1], "zero": r[2] or 0} for r in daily]}


def _resolve(db, doc_id, limit=10):
    """Follow replacement aliases to the current document.

    Returns (doc_id, resolved_from, at, by). `resolved_from` is empty when the id
    was already current. The hop limit and the seen set make a cycle harmless.
    """
    start = doc_id
    seen = {doc_id}
    at = by = ""
    for _ in range(limit):
        row = db.execute("select new_id, at, by from doc_alias where old_id=?",
                         (doc_id,)).fetchone()
        if not row or row[0] in seen:
            break
        doc_id = row[0]
        seen.add(doc_id)
        at, by = row[1], row[2]
    return doc_id, (start if doc_id != start else ""), at, by


def tombstone(ref):
    """What is known about a deleted document, or None if it was never stored."""
    doc_id = ref.split(":")[1] if ref.startswith("doc:") else ref
    path = meta_dir() / f"{doc_id}.gone.json"
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def open_doc(ref):
    doc_id = ref.split(":")[1] if ref.startswith("doc:") else ref
    db = connect()
    doc_id, resolved_from, resolved_at, resolved_by = _resolve(db, doc_id)
    row = db.execute("select id,title,domain,kind,source_url,fetched_at,pages,words,path,"
                     "added_by,added_at,updated_at,updated_by from docs where id=?",
                     (doc_id,)).fetchone()
    db.close()
    if not row:
        return None
    out = {"doc_id": f"doc:{row[0]}", "title": row[1], "domain": row[2], "kind": row[3],
           "source_url": row[4], "fetched_at": row[5], "pages": row[6], "words": row[7],
           "added_by": row[9] or None, "added_at": row[10], "updated_at": row[11] or None,
           "updated_by": row[12] or None,
           "original": str(_root / row[8]), "text_file": str(text_dir() / f"{row[0]}.md")}
    if resolved_from:
        out["resolved_from"] = f"doc:{resolved_from}"
        out["resolved_at"] = resolved_at
        out["resolved_by"] = resolved_by
    return out


def read_chunk(ref, full=False):
    # Accept doc:<id> (whole document), chunk:<doc>:<ord>, or a bare doc id.
    ref = ref.strip()
    if ref.startswith("doc:"):
        parts = [ref.split(":", 1)[1]]
    else:
        parts = ref.replace("chunk:", "").split(":")
    doc_id = parts[0]
    db = connect()
    doc_id, resolved_from, resolved_at, resolved_by = _resolve(db, doc_id)
    if len(parts) > 1:
        row = db.execute("select heading,text,page_from,page_to from chunks"
                         " where doc_id=? and ord=?", (doc_id, int(parts[1]))).fetchone()
        db.close()
        if not row:
            return None
        text = row[1] if full else textwrap.shorten(row[1], 1500, placeholder=" ...")
        out = {"doc_id": f"doc:{doc_id}", "heading": row[0], "pages": row[2], "text": text}
        if resolved_from:
            # Ordinals do not survive a rewrite; say so rather than passing off a
            # different paragraph as the one the caller asked for.
            out.update({"resolved_from": f"doc:{resolved_from}",
                        "resolved_at": resolved_at, "resolved_by": resolved_by,
                        "passage_moved": True})
        return out
    rows = db.execute("select ord,heading,text from chunks where doc_id=? order by ord",
                      (doc_id,)).fetchall()
    db.close()
    if not rows:
        return None
    out = {"doc_id": f"doc:{doc_id}",
           "text": "\n\n".join(f"## {h}\n\n{t}" if h else t for _, h, t in rows)}
    if resolved_from:
        out.update({"resolved_from": f"doc:{resolved_from}",
                    "resolved_at": resolved_at, "resolved_by": resolved_by})
    return out


def _raw_text(path):
    """Extract a file to plain text without chunking, for comparisons."""
    fn = EXTRACTORS.get(Path(path).suffix.lower())
    if not fn:
        return None
    try:
        blocks = fn(path)
    except Exception as exc:
        print(f"extract failed: {path}: {exc}", file=sys.stderr)
        return None
    return "\n\n".join(b["text"].strip() for b in blocks if b["text"].strip())


def _raw_text_bytes(data, filename):
    ext = Path(filename).suffix.lower()
    if ext not in EXTRACTORS or not data:
        return None
    fd, name = tempfile.mkstemp(suffix=ext)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        return _raw_text(name)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def diff_doc(ref, new_text, context=3, max_lines=400, ignore_whitespace=False):
    """Compare a stored document with a candidate revision of the same source.

    The comparison re-extracts the stored original rather than reading the chunked
    text file, so chunk overlap cannot show up as a change. Returns whether anything
    changed, how many lines were added and removed, and a unified diff.
    """
    meta = open_doc(ref)
    if not meta:
        return None
    original = Path(meta["original"])
    old_text = _raw_text(original) if original.exists() else None
    if old_text is None:
        return {"error": f"cannot re-extract stored original for {meta['doc_id']}"}
    new_text = new_text or ""
    old_lines, new_lines = old_text.splitlines(), new_text.splitlines()
    if ignore_whitespace:
        old_cmp = [re.sub(r"[ \t]+", " ", ln).strip() for ln in old_lines]
        new_cmp = [re.sub(r"[ \t]+", " ", ln).strip() for ln in new_lines]
    else:
        old_cmp, new_cmp = old_lines, new_lines
    diff = list(difflib.unified_diff(
        old_cmp, new_cmp, fromfile=f"{meta['doc_id']} (stored)", tofile="candidate",
        n=max(0, int(context)), lineterm=""))
    added = sum(1 for ln in diff if ln.startswith("+") and not ln.startswith("+++"))
    removed = sum(1 for ln in diff if ln.startswith("-") and not ln.startswith("---"))
    limit = max(0, int(max_lines))
    shown = diff[:limit] if limit else diff
    return {
        "doc_id": meta["doc_id"],
        "title": meta["title"],
        "source_url": meta.get("source_url", ""),
        "changed": bool(diff),
        "added": added,
        "removed": removed,
        "hunks": sum(1 for ln in diff if ln.startswith("@@")),
        "stored_words": len(old_text.split()),
        "candidate_words": len(new_text.split()),
        "truncated": len(shown) < len(diff),
        "diff": "\n".join(shown),
    }


def diff_bytes(ref, data, filename, **kwargs):
    """Compare a stored document with a candidate file held in memory."""
    text = _raw_text_bytes(data, filename)
    if text is None:
        return {"error": f"unsupported or unreadable candidate: {filename}"}
    return diff_doc(ref, text, **kwargs)


def delete_doc(ref, actor="", tombstone=True):
    """Remove one document: index rows, sidecar, extracted text and original.

    A tombstone (`meta/<id>.gone.json`) records who deleted it and when, so a
    citation that no longer resolves can still say what happened to it.
    """
    doc_id = ref.split(":")[1] if ref.startswith("doc:") else ref
    db = connect()
    row = db.execute("select path,title,domain,source_url,added_at,added_by"
                     " from docs where id=?", (doc_id,)).fetchone()
    if not row:
        db.close()
        return {"doc_id": f"doc:{doc_id}", "status": "missing"}
    original = _root / row[0]
    # external-content FTS5 needs an explicit delete command before the rows go
    db.execute("insert into chunks_fts(chunks_fts, rowid, heading, text) "
               "select 'delete', id, heading, text from chunks where doc_id=?", (doc_id,))
    db.execute("delete from chunks where doc_id=?", (doc_id,))
    db.execute("delete from docs where id=?", (doc_id,))
    db.commit()
    db.close()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if tombstone:
        (meta_dir() / f"{doc_id}.gone.json").write_text(json.dumps({
            "id": doc_id, "title": row[1], "domain": row[2], "source_url": row[3],
            "added_at": row[4], "added_by": row[5] or "",
            "deleted_at": now, "deleted_by": actor or "",
        }, indent=1))
    removed, missing = [], []
    for p in (original, text_dir() / f"{doc_id}.md", meta_dir() / f"{doc_id}.json"):
        try:
            p.unlink()
            removed.append(str(p))
        except FileNotFoundError:
            missing.append(str(p))
        except OSError as exc:
            missing.append(f"{p}: {exc}")
    return {"doc_id": f"doc:{doc_id}", "status": "deleted",
            "source_url": row[3] or "",
            "deleted_at": now if tombstone else None, "deleted_by": actor or None,
            "removed": removed, "missing": missing}


def list_docs(domain=None, limit=500, offset=0, tag=None, added_by=None):
    """Light listing for other surfaces (HTTP/MCP), including provenance."""
    db = connect()
    where, args = [], []
    if domain:
        where.append("domain=?")
        args.append(domain)
    if tag:
        where.append("',' || tags || ',' like ?")
        args.append(f"%,{tag},%")
    if added_by:
        where.append("coalesce(nullif(added_by,''),'unknown') = ?")
        args.append(added_by)
    sql = ("select id,title,domain,kind,words,added_at,fetched_at,source_url,added_by"
           " from docs"
           + (" where " + " and ".join(where) if where else "")
           + " order by added_at desc limit ? offset ?")
    rows = db.execute(sql, tuple(args) + (limit, offset)).fetchall()
    db.close()
    return [{"doc_id": f"doc:{r[0]}", "title": r[1], "domain": r[2], "kind": r[3],
             "words": r[4], "added_at": r[5], "fetched_at": r[6],
             "source_url": r[7], "added_by": r[8] or None} for r in rows]


def reindex_aliases():
    """Rebuild doc_alias from the `replaces` field already stored in each sidecar.

    Aliases are derived data, so a rebuilt database (or one imported from files)
    can recover every old -> new mapping without touching the documents.
    """
    db = connect()
    known = {r[0] for r in db.execute("select id from docs")}
    written = 0
    for p in sorted(meta_dir().glob("*.json")):
        if p.name.endswith(".gone.json"):
            continue
        try:
            meta = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        new_id = meta.get("id") or ""
        old_id = (meta.get("replaces") or "").replace("doc:", "")
        if not new_id or not old_id or new_id not in known:
            continue
        db.execute("insert into doc_alias(old_id,new_id,at,by) values(?,?,?,?)"
                   " on conflict(old_id) do update set new_id=excluded.new_id,"
                   " at=excluded.at, by=excluded.by",
                   (old_id, new_id, meta.get("updated_at") or meta.get("added_at") or "",
                    meta.get("updated_by") or meta.get("added_by") or ""))
        written += 1
    db.commit()
    db.close()
    return {"aliases": written}


def reindex_chunks(doc_id=None, dry_run=False, only_oversized=True):
    """Re-extract stored originals and rebuild the chunk rows for existing documents.

    The chunker improves over time, but a document keeps the chunk boundaries it was
    given when it was ingested. This rewrites chunks and the FTS index in place —
    ids, provenance, tags and aliases are untouched — so a chunking fix reaches the
    documents already in the library. `only_oversized` limits the pass to documents
    holding at least one chunk larger than the normal target plus overlap.
    """
    db = connect()
    rows = (db.execute("select id,path,title from docs where id=?", (doc_id,)).fetchall()
            if doc_id else
            db.execute("select id,path,title from docs order by id").fetchall())
    cutoff = CHUNK_WORDS + OVERLAP_WORDS
    rewritten = unchanged = 0
    missing, skipped = [], []
    before_max = after_max = 0
    for did, path, _title in rows:
        current = db.execute("select heading,text,page_from,page_to from chunks"
                             " where doc_id=? order by ord", (did,)).fetchall()
        cur_max = max((len(r[1].split()) for r in current), default=0)
        before_max = max(before_max, cur_max)
        if only_oversized and cur_max <= cutoff:
            unchanged += 1
            continue
        original = _root / path
        if not original.is_file():
            missing.append(did)
            continue
        fn = EXTRACTORS.get(original.suffix.lower())
        if not fn:
            skipped.append(did)
            continue
        try:
            blocks = fn(str(original))
        except Exception as exc:  # noqa: BLE001
            print(f"extract failed: {path}: {exc}", file=sys.stderr)
            skipped.append(did)
            continue
        flat = []
        for b in blocks:
            for sb in split_blocks(b["text"].strip()):
                sb["page"] = b.get("page")
                flat.append(sb)
        chunks = chunk_blocks([b for b in flat if b["text"].strip()])
        if not chunks:
            skipped.append(did)
            continue
        after_max = max(after_max, max(len(c["text"].split()) for c in chunks))
        if dry_run:
            rewritten += 1
            continue
        # Same order as delete_doc: remove the FTS rows before the chunks they index,
        # then insert the new rows and re-add them to the index.
        db.execute("insert into chunks_fts(chunks_fts, rowid, heading, text) "
                   "select 'delete', id, heading, text from chunks where doc_id=?", (did,))
        db.execute("delete from chunks where doc_id=?", (did,))
        for i, c in enumerate(chunks):
            db.execute("insert into chunks(doc_id,ord,heading,text,page_from,page_to)"
                       " values(?,?,?,?,?,?)",
                       (did, i, c["heading"], c["text"], c["page_from"], c["page_to"]))
        db.execute("insert into chunks_fts(rowid,heading,text) select id,heading,text"
                   " from chunks where doc_id=?", (did,))
        db.execute("update docs set words=? where id=?",
                   (sum(len(c["text"].split()) for c in chunks), did))
        db.commit()
        rewritten += 1
    db.close()
    return {"documents": len(rows), "rewritten": rewritten, "unchanged": unchanged,
            "skipped": len(skipped), "missing_original": missing,
            "before_max_words": before_max, "after_max_words": after_max,
            "dry_run": bool(dry_run)}


def verify():
    """Check the search index and the stored files against each other.

    Runs FTS5's own integrity check, then compares every row with its text file and
    original (existence and sha256), and reports files that no row claims.
    """
    db = connect()
    problems = {"missing_text": [], "missing_original": [],
                "hash_mismatch": [], "orphan_files": []}
    try:
        db.execute("insert into chunks_fts(chunks_fts) values('integrity-check')")
        fts = "ok"
    except sqlite3.DatabaseError as exc:
        fts = f"failed: {exc}"
    rows = db.execute("select id, path, sha256 from docs").fetchall()
    # Provenance is reported, not enforced: an old document without a source is
    # still a valid document, but the count should not be able to hide.
    no_source = [r[0] for r in db.execute(
        "select id from docs where coalesce(source_url,'')=''").fetchall()]
    unknown = [r[0] for r in db.execute(
        "select id from docs where coalesce(added_by,'')=''").fetchall()]
    db.close()

    known = set()
    for doc_id, path, sha in rows:
        known.add(doc_id)
        if not (text_dir() / f"{doc_id}.md").exists():
            problems["missing_text"].append(doc_id)
        original = _root / path
        if not original.exists():
            problems["missing_original"].append(doc_id)
        elif hashlib.sha256(original.read_bytes()).hexdigest() != sha:
            problems["hash_mismatch"].append(doc_id)

    seen = ({p.stem for p in meta_dir().glob("*.json") if not p.name.endswith(".gone.json")}
            | {p.stem for p in text_dir().glob("*.md")})
    problems["orphan_files"] = sorted(seen - known)
    counts = {key: len(value) for key, value in problems.items()}
    return {"fts": fts, "documents": len(rows), "counts": counts,
            "problems": {key: value[:20] for key, value in problems.items()},
            "provenance": {"missing_source": len(no_source),
                           "unknown_contributor": len(unknown),
                           "unknown_ids": unknown[:20]},
            "ok": fts == "ok" and not any(counts.values())}
