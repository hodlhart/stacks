#!/usr/bin/env python3
"""HTTP and MCP front end for the Stacks library.

One process, one core: every route and every tool calls libcore, exactly like
the CLI does. Auth is a bearer token per client, scoped read or write.
"""
import base64
import hmac
import json
import os
import socket
import sqlite3
import urllib.parse
from contextlib import asynccontextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path

from starlette.applications import Starlette
from starlette.responses import FileResponse, JSONResponse, RedirectResponse
from starlette.routing import Mount, Route

from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations

import libcore

TOKENS_FILE = Path(os.environ.get("STACKS_TOKENS", "/etc/stacks/tokens.json"))
AUDIT_LOG = Path(os.environ.get("STACKS_AUDIT", "/var/log/stacks/ingest.jsonl"))
MAX_BODY = int(os.environ.get("STACKS_MAX_BODY", 25 * 1024 * 1024))

CLIENT = ContextVar("client", default="unknown")
# Scopes of the token that authenticated the current MCP request. The middleware
# sets this from the same token record it matches; tool handlers check it before
# writing. Without it, a read-only token could ingest through MCP while the same
# token was refused by every REST write route.
SCOPES = ContextVar("scopes", default=frozenset())

# Tool annotations, so a client can tell a safe read from an additive write and from
# something that removes data without having to parse the docstring.
READ_ONLY = ToolAnnotations.model_validate({"readOnlyHint": True, "openWorldHint": False})
WRITE_ADDITIVE = ToolAnnotations.model_validate({"readOnlyHint": False, "destructiveHint": False,
                                                 "idempotentHint": True, "openWorldHint": False})
WRITE_DESTRUCTIVE = ToolAnnotations.model_validate({"readOnlyHint": False, "destructiveHint": True,
                                                    "idempotentHint": True, "openWorldHint": False})


def _tokens():
    try:
        return json.loads(TOKENS_FILE.read_text())
    except (OSError, ValueError):
        return {}


def client_for(request, allow_cookie=False):
    """Return (client_name, scopes) or None.

    The bearer header is the normal credential. The dashboard sets an HttpOnly
    cookie instead, because a browser cannot attach a header to a page load; the
    cookie is accepted for safe requests only, so a page can read the library but
    can never trigger a write.
    """
    header = request.headers.get("authorization", "")
    presented = None
    if header.lower().startswith("bearer "):
        presented = header[7:].strip().encode()
    elif allow_cookie:
        cookie = request.cookies.get("stacks_session", "")
        if cookie:
            presented = cookie.encode()
    if not presented:
        return None
    for name, rec in _tokens().items():
        if hmac.compare_digest(presented, str(rec.get("token", "")).encode()):
            return name, set(rec.get("scopes", ["read"]))
    return None


def _deny(status=401, msg="unauthorized"):
    return JSONResponse({"error": msg}, status_code=status)


def _write_denied():
    """Refuse a write tool call when the MCP token is read-only."""
    if "write" not in SCOPES.get():
        return {"error": "read-only token"}
    return None


def _require(request, scope="read"):
    who = client_for(request, allow_cookie=(scope == "read"
                                            and request.method in ("GET", "HEAD")))
    if not who:
        return None, _deny()
    name, scopes = who
    if scope == "write" and "write" not in scopes:
        return None, _deny(403, "read-only token")
    if scope == "read" and not ({"read", "write"} & scopes):
        return None, _deny(403, "no read scope")
    return name, None


def _audit(entry):
    try:
        AUDIT_LOG.parent.mkdir(parents=True, exist_ok=True)
        with AUDIT_LOG.open("a") as fh:
            fh.write(json.dumps(entry) + "\n")
    except OSError:
        pass


# ------------------------------------------------------------------ REST
async def healthz(request):
    try:
        s = libcore.stats()
        return JSONResponse({"status": "ok", "documents": s["documents"], "chunks": s["chunks"]})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"status": "error", "detail": str(exc)}, status_code=500)


async def api_version(request):
    return JSONResponse({"name": "stacks", "version": libcore.VERSION})


async def api_stats(request):
    who, err = _require(request)
    if err:
        return err
    return JSONResponse(libcore.stats())


async def api_search(request):
    who, err = _require(request)
    if err:
        return err
    p = request.query_params
    q = p.get("q") or p.get("query") or ""
    if not q:
        return _deny(400, "q is required")
    try:
        limit = min(int(p.get("limit", 8)), 50)
    except ValueError:
        limit = 8
    meta = {}
    hits = libcore.search(
        q,
        limit=limit,
        domain=p.get("domain") or None,
        since=p.get("since") or None,
        full=p.get("full") in ("1", "true", "yes"),
        tag=p.get("tag") or None,
        added_by=p.get("added_by") or None,
        meta=meta,
    )
    if os.environ.get("STACKS_SEARCH_LOG", "1") != "0":
        libcore.log_search(q, len(hits), bool(meta.get("relaxed")), who or "")
    return JSONResponse({"query": q, "hits": hits, **meta})


async def api_domains(request):
    """Active domains with counts, for callers deciding where to file a document."""
    who, err = _require(request)
    if err:
        return err
    rows = libcore.domains()
    return JSONResponse({"domains": rows, "count": len(rows)})


async def api_docs(request):
    who, err = _require(request)
    if err:
        return err
    p = request.query_params
    try:
        limit = min(int(p.get("limit", 100)), 500)
    except ValueError:
        limit = 100
    return JSONResponse({"documents": libcore.list_docs(domain=p.get("domain") or None,
                                                        limit=limit,
                                                        tag=p.get("tag") or None,
                                                        added_by=p.get("added_by") or None)})


async def api_doc(request):
    who, err = _require(request)
    if err:
        return err
    ref = request.path_params["doc_id"]
    meta = libcore.open_doc(ref)
    if not meta:
        gone = libcore.tombstone(ref)
        if gone:
            return JSONResponse({"error": "deleted", **gone}, status_code=410)
        return _deny(404, "no such document")
    if request.query_params.get("text") in ("1", "true", "yes"):
        body = libcore.read_chunk(ref, full=True)
        meta["text"] = body["text"] if body else ""
    return JSONResponse(meta)


async def api_chunk(request):
    who, err = _require(request)
    if err:
        return err
    doc_id = request.path_params["doc_id"]
    try:
        ord_ = int(request.path_params["ord"])
    except ValueError:
        return _deny(400, "ord must be an integer")
    body = libcore.read_chunk(f"chunk:{doc_id}:{ord_}", full=True)
    if not body:
        gone = libcore.tombstone(doc_id)
        if gone:
            return JSONResponse({"error": "deleted", **gone}, status_code=410)
        return _deny(404, "no such chunk")
    return JSONResponse(body)


async def api_delete_doc(request):
    who, err = _require(request, "write")
    if err:
        return err
    res = libcore.delete_doc(request.path_params["doc_id"], actor=who or "")
    if res.get("status") == "missing":
        return _deny(404, "no such document")
    _audit({
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "client": who,
        "action": "delete",
        "doc_id": res["doc_id"],
        "status": res["status"],
        "source_url": res.get("source_url", ""),
        "files_removed": len(res.get("removed", [])),
    })
    return JSONResponse(res)


async def api_ingest(request):
    who, err = _require(request, "write")
    if err:
        return err
    raw = await request.body()
    if len(raw) > MAX_BODY:
        return _deny(413, f"body exceeds {MAX_BODY} bytes")
    try:
        payload = json.loads(raw or b"{}")
    except ValueError:
        return _deny(400, "invalid json")

    filename = payload.get("filename") or "note.md"
    if "content_b64" in payload:
        try:
            data = base64.b64decode(payload["content_b64"], validate=True)
        except Exception:  # noqa: BLE001
            return _deny(400, "content_b64 is not valid base64")
    elif "content" in payload:
        data = str(payload["content"]).encode()
    else:
        return _deny(400, "content or content_b64 is required")

    try:
        result = libcore.ingest_bytes(
            data,
            filename,
            domain=payload.get("domain") or "inbox",
            tags=payload.get("tags") or [],
            source_url=payload.get("source_url") or "",
            title=payload.get("title") or "",
            source_path=payload.get("source_path") or f"api:{who}",
            replace=payload.get("replace") or None,
            dry_run=bool(payload.get("dry_run")),
            added_by=who or "",
        )
    except sqlite3.OperationalError as exc:
        # SQLite serializes writers. Saying so beats a 500 or a 30-second hang.
        if "locked" in str(exc).lower() or "busy" in str(exc).lower():
            return _deny(503, "library is writing; retry shortly")
        raise
    if not result:
        return _deny(422, "no extractable text: empty file, scanned PDF, or unsupported type")
    if result.get("status") == "error":
        return _deny(404, result["error"])
    _audit({
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "client": who,
        "action": "ingest",
        "doc_id": result["id"],
        "status": result["status"],
        "title": result.get("title", ""),
        "domain": payload.get("domain") or "inbox",
        "source_url": payload.get("source_url") or "",
        "bytes": len(data),
        "replaced": result.get("replaced"),
    })
    return JSONResponse({"doc_id": f"doc:{result['id']}", **result})


async def api_verify(request):
    """Index and file consistency check, read scope."""
    who, err = _require(request)
    if err:
        return err
    return JSONResponse(libcore.verify())


async def api_diff(request):
    """Compare a stored document with a candidate revision of the same source."""
    who, err = _require(request)
    if err:
        return err
    ref = request.path_params["doc_id"]
    raw = await request.body()
    if len(raw) > MAX_BODY:
        return _deny(413, f"body exceeds {MAX_BODY} bytes")
    try:
        payload = json.loads(raw or b"{}")
    except ValueError:
        return _deny(400, "invalid json")
    try:
        context = max(0, min(int(payload.get("context", 3)), 50))
        max_lines = max(0, min(int(payload.get("max_lines", 400)), 5000))
    except (TypeError, ValueError):
        return _deny(400, "context and max_lines must be integers")
    options = {"context": context, "max_lines": max_lines,
               "ignore_whitespace": bool(payload.get("ignore_whitespace", False))}

    if "content_b64" in payload:
        try:
            data = base64.b64decode(payload["content_b64"], validate=True)
        except Exception:  # noqa: BLE001
            return _deny(400, "content_b64 is not valid base64")
        res = libcore.diff_bytes(ref, data, payload.get("filename") or "candidate.txt",
                                 **options)
    elif "content" in payload:
        res = libcore.diff_doc(ref, str(payload.get("content") or ""), **options)
    else:
        return _deny(400, "content or content_b64 is required")
    if res is None:
        return _deny(404, "no such document")
    if "error" in res:
        return _deny(422, res["error"])
    _audit({
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "client": who, "action": "diff", "doc_id": res["doc_id"],
        "changed": res["changed"], "added": res["added"], "removed": res["removed"],
    })
    return JSONResponse(res)


# ------------------------------------------------------------------- UI
UI_FILE = Path(__file__).resolve().parent / "ui" / "index.html"


async def ui_page(request):
    if not UI_FILE.is_file():
        return _deny(500, "dashboard asset is missing")
    return FileResponse(UI_FILE, media_type="text/html")


async def ui_login(request):
    """Exchange a token for an HttpOnly session cookie (dashboard only)."""
    try:
        payload = await request.json()
    except ValueError:
        return _deny(400, "invalid json")
    presented = str(payload.get("token") or "").strip().encode()
    name, scopes = None, set()
    for client, rec in _tokens().items():
        if hmac.compare_digest(presented, str(rec.get("token", "")).encode()):
            name, scopes = client, set(rec.get("scopes", ["read"]))
            break
    if not name:
        return _deny(401, "unknown token")
    if not ({"read", "write"} & scopes):
        return _deny(403, "token has no read scope")
    response = JSONResponse({"ok": True, "client": name})
    response.set_cookie("stacks_session", presented.decode(), httponly=True,
                        samesite="lax", max_age=30 * 24 * 3600, path="/")
    return response


async def ui_logout(request):
    response = RedirectResponse("/ui", status_code=303)
    response.delete_cookie("stacks_session", path="/")
    return response


# ------------------------------------------------------------------ metrics
async def api_activity(request):
    who, err = _require(request)
    if err:
        return err
    try:
        days = min(max(int(request.query_params.get("days", 90)), 1), 1825)
    except ValueError:
        days = 90
    return JSONResponse({"days": days, "activity": libcore.activity(days)})


async def api_breakdown(request):
    who, err = _require(request)
    if err:
        return err
    return JSONResponse(libcore.breakdown())


async def api_trends(request):
    who, err = _require(request)
    if err:
        return err
    p = request.query_params
    try:
        days = min(max(int(p.get("days", 90)), 1), 1825)
        limit = min(max(int(p.get("limit", 10)), 1), 50)
    except ValueError:
        days, limit = 90, 10
    return JSONResponse({"days": days, **libcore.search_trends(days, limit)})


# ------------------------------------------------------------------- MCP
mcp = MCPServer(
    name="stacks",
    version=libcore.VERSION,
    instructions=(
        "Stacks is a document library: originals, extracted text and a BM25 index over chunks. "
        "Search before answering from memory. Use search() to find chunks, get_chunk() or "
        "get_document() for exact wording, and cite chunk:<doc>:<ord> or doc:<doc>. "
        "When you rely on a source, ingest_text() it with its source_url: the tool requires "
        "one, so pass allow_no_source=True only for material that has no linkable source. "
        "Before choosing a domain for ingest_text(), call list_domains() and reuse an "
        "existing one."
    ),
)


@mcp.tool(annotations=READ_ONLY)
def search(query: str, domain: str | None = None, since: str | None = None,
           tag: str | None = None, limit: int = 8, full: bool = False,
           added_by: str | None = None) -> dict:
    """BM25 search across document chunks.

    Returns hits with chunk_id, doc_id, title, heading, pages, snippet, source_url
    and added_by. `since` is an ISO date (YYYY-MM-DD) filtering on when the document
    was added. `tag` filters on a tag recorded at ingest time. `added_by` filters on
    the token that ingested the document.
    """
    limit = max(1, min(int(limit or 8), 50))
    meta = {}
    hits = libcore.search(query, limit=limit, domain=domain, since=since,
                          full=bool(full), tag=tag, added_by=added_by, meta=meta)
    if os.environ.get("STACKS_SEARCH_LOG", "1") != "0":
        libcore.log_search(query, len(hits), bool(meta.get("relaxed")), CLIENT.get())
    return {"query": query, "count": len(hits), "hits": hits, **meta}


@mcp.tool(annotations=READ_ONLY)
def get_document(doc_id: str, max_chars: int = 20000) -> dict:
    """Full metadata and text of one document. `doc_id` may be 'doc:<id>' or a bare id.

    Set max_chars to truncate long documents; the response says whether it was cut.
    """
    meta = libcore.open_doc(doc_id)
    if not meta:
        return {"error": f"no such document: {doc_id}"}
    body = libcore.read_chunk(doc_id, full=True) or {"text": ""}
    text = body.get("text", "")
    truncated = False
    limit = int(max_chars or 0)
    if limit and len(text) > limit:
        text = text[:limit]
        truncated = True
    return {**meta, "text": text, "truncated": truncated}


@mcp.tool(annotations=READ_ONLY)
def get_chunk(doc_id: str, ord: int) -> dict:
    """One chunk by document id and ordinal, untruncated."""
    body = libcore.read_chunk(f"chunk:{doc_id}:{int(ord)}", full=True)
    if not body:
        return {"error": f"no chunk {ord} in {doc_id}"}
    return body


@mcp.tool(annotations=READ_ONLY)
def diff_document(doc_id: str, content: str, context: int = 3, max_lines: int = 200) -> dict:
    """Compare a stored document with a newer copy of the same text.

    The stored original is re-extracted for the comparison, so chunk overlap never
    counts as a change. Returns changed, added and removed line counts, and a
    unified diff — check what moved before replacing a source document.
    """
    res = libcore.diff_doc(
        doc_id, content,
        context=max(0, min(int(context or 3), 20)),
        max_lines=max(0, min(int(max_lines or 200), 2000)),
    )
    if not res:
        return {"error": f"no such document: {doc_id}"}
    return res


@mcp.tool(annotations=READ_ONLY)
def verify_library() -> dict:
    """Check the search index and the stored files against each other.

    Runs FTS5's integrity check, then compares every row with its text file and
    original (presence and sha256) and lists files no row claims. Cheap enough to
    call before trusting a citation that came from an old session.
    """
    return libcore.verify()


@mcp.tool(annotations=READ_ONLY)
def stats() -> dict:
    """Library size: documents, chunks, words, bytes, per-domain counts."""
    return libcore.stats()


@mcp.tool(annotations=READ_ONLY)
def list_domains() -> dict:
    """Active domains in the library, with how many documents each holds.

    Call this before filing a document so you reuse an existing domain instead of
    inventing a near-duplicate. A domain only appears here if it contains a document.
    """
    rows = libcore.domains()
    return {"domains": rows, "count": len(rows)}


@mcp.tool(annotations=READ_ONLY)
def list_documents(domain: str | None = None, limit: int = 50,
                   added_by: str | None = None) -> dict:
    """Most recently added documents, optionally filtered by domain or contributor."""
    limit = max(1, min(int(limit or 50), 500))
    return {"documents": libcore.list_docs(domain=domain, limit=limit, added_by=added_by)}


@mcp.tool(annotations=WRITE_ADDITIVE)
def ingest_text(content: str, title: str, domain: str = "inbox",
                source_url: str = "", tags: list[str] | None = None,
                replace_doc: str | None = None,
                allow_no_source: bool = False) -> dict:
    """Store a text or markdown document. Idempotent: identical bytes return status=duplicate.

    The document is attributed to the token that called this tool. `source_url` is
    required: it is what makes the citation reproducible later. Pass
    allow_no_source=True only for material that genuinely has no source (internal
    notes, drafts); the scheme must be http, https, internal or file.
    Pass replace_doc with a document id to replace it in one step: the new copy
    inherits its title, domain and source_url, and the old one is removed only after
    the new one is stored. Use diff_document first to see what changed.
    """
    denied = _write_denied()
    if denied:
        return denied
    if not content or not content.strip():
        return {"error": "content is empty"}
    if not source_url:
        if not allow_no_source:
            return {"error": "source_url is required; pass allow_no_source=True only when "
                             "the material has no source that can be linked"}
    else:
        scheme = urllib.parse.urlparse(source_url).scheme.lower()
        if scheme not in ("http", "https", "internal", "file"):
            return {"error": f"source_url scheme must be http, https, internal or file "
                             f"(got {scheme or 'none'})"}
    filename = f"{libcore.slug(title or 'note')}.md"
    result = libcore.ingest_bytes(
        content.encode(),
        filename,
        domain=domain or "inbox",
        tags=tags or [],
        source_url=source_url or "",
        title=title or "",
        source_path=f"mcp:{CLIENT.get()}",
        replace=replace_doc or None,
        added_by=CLIENT.get(),
    )
    if not result:
        return {"error": "ingest failed"}
    if result.get("status") == "error":
        return result
    _audit({
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "client": CLIENT.get(),
        "action": "ingest",
        "doc_id": result["id"],
        "status": result["status"],
        "title": result.get("title", title),
        "domain": domain or "inbox",
        "source_url": source_url or "",
        "bytes": len(content),
    })
    return {"doc_id": f"doc:{result['id']}", **result}


@mcp.tool(annotations=READ_ONLY)
def version() -> dict:
    """Server name and version, so a client can confirm what it is connected to."""
    return {"name": "stacks", "version": libcore.VERSION}


@mcp.tool(annotations=READ_ONLY)
def activity(days: int = 90) -> dict:
    """Documents and words added per day, for reporting on how the library grew."""
    days = max(1, min(int(days or 90), 1825))
    return {"days": days, "activity": libcore.activity(days)}


@mcp.tool(annotations=READ_ONLY)
def breakdown() -> dict:
    """Library shape: file types, tags, size buckets and chunk sizes."""
    return libcore.breakdown()


@mcp.tool(annotations=READ_ONLY)
def search_trends(days: int = 90, limit: int = 10) -> dict:
    """What was searched for, and what was searched for and not found.

    `zero_result` is the useful list: those queries describe material the library
    does not cover yet.
    """
    days = max(1, min(int(days or 90), 1825))
    limit = max(1, min(int(limit or 10), 50))
    return {"days": days, **libcore.search_trends(days, limit)}


@mcp.tool(annotations=WRITE_DESTRUCTIVE)
def delete_document(doc_id: str) -> dict:
    """Delete one document: index rows, extracted text, original and sidecar.

    Requires a write token. A tombstone records who removed it and when, so a
    citation that no longer resolves can still explain what happened to it.
    """
    denied = _write_denied()
    if denied:
        return denied
    res = libcore.delete_doc(doc_id, actor=CLIENT.get())
    if res.get("status") == "missing":
        return {"error": f"no such document: {doc_id}"}
    _audit({
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "client": CLIENT.get(),
        "action": "delete",
        "doc_id": res["doc_id"],
        "status": res["status"],
        "source_url": res.get("source_url", ""),
        "files_removed": len(res.get("removed", [])),
        "via": "mcp",
    })
    return res


def _allowed_hosts():
    """Host headers the MCP transport accepts. Override with STACKS_ALLOWED_HOSTS.

    Defaults to localhost plus every address this machine answers to. Behind a
    reverse proxy or a DNS name, list the names explicitly, comma separated.
    """
    raw = os.environ.get("STACKS_ALLOWED_HOSTS", "").strip()
    if raw:
        return [h.strip() for h in raw.split(",") if h.strip()]
    port = os.environ.get("STACKS_PORT", "8765")
    names = ["localhost", "127.0.0.1", socket.gethostname(), socket.getfqdn()]
    try:
        names += socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        pass
    hosts = []
    for name in names:
        for form in (name, f"{name}:{port}"):
            if form and form not in hosts:
                hosts.append(form)
    return hosts


def _allowed_origins():
    raw = os.environ.get("STACKS_ALLOWED_ORIGINS", "").strip()
    if raw:
        return [o.strip() for o in raw.split(",") if o.strip()]
    port = os.environ.get("STACKS_PORT", "8765")
    return [f"http://{h}:{port}" for h in ("localhost", "127.0.0.1")]


mcp_app = mcp.streamable_http_app(
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=_allowed_hosts(),
        allowed_origins=_allowed_origins(),
    )
)


@asynccontextmanager
async def lifespan(app):
    async with mcp_app.router.lifespan_context(app):
        yield


class MCPAuthMiddleware:
    """Bearer check for the MCP endpoint; REST routes authenticate themselves."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].startswith("/mcp"):
            headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
            auth = headers.get("authorization", "")
            ok = False
            if auth.lower().startswith("bearer "):
                presented = auth[7:].strip().encode()
                for name, rec in _tokens().items():
                    if hmac.compare_digest(presented, str(rec.get("token", "")).encode()):
                        CLIENT.set(name)
                        SCOPES.set(frozenset(rec.get("scopes", ["read"])))
                        ok = True
                        break
            if not ok:
                await JSONResponse({"error": "unauthorized"}, status_code=401)(scope, receive, send)
                return
        await self.app(scope, receive, send)


app = Starlette(
    routes=[
        Route("/healthz", healthz),
        Route("/api/version", api_version),
        Route("/api/stats", api_stats),
        Route("/api/domains", api_domains),
        Route("/api/search", api_search),
        Route("/api/docs", api_docs),
        Route("/api/verify", api_verify),
        Route("/api/doc/{doc_id:path}/diff", api_diff, methods=["POST"]),
        Route("/api/doc/{doc_id:path}", api_delete_doc, methods=["DELETE"]),
        Route("/api/doc/{doc_id:path}", api_doc),
        Route("/api/chunk/{doc_id}/{ord}", api_chunk),
        Route("/api/ingest", api_ingest, methods=["POST"]),
        Route("/ui", ui_page),
        Route("/ui/login", ui_login, methods=["POST"]),
        Route("/ui/logout", ui_logout),
        Route("/api/activity", api_activity),
        Route("/api/breakdown", api_breakdown),
        Route("/api/trends", api_trends),
        Mount("/", app=mcp_app),
    ],
    lifespan=lifespan,
)
app.add_middleware(MCPAuthMiddleware)
