"""Standalone local Data Cleaning Agent. Run: python app.py --port 8503."""

from __future__ import annotations

import argparse
import re
import threading
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import uvicorn
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, SecretStr

from cleaner import config, storage
from cleaner.agent import resolve_review, respond
from cleaner.audit import markdown as audit_markdown
from cleaner.audit import report as audit_report
from cleaner.cleaning import GROUPS, REGISTRY, Action, Parameters
from cleaner.exporting import FORMATS, export_dataset
from cleaner.loading import READERS, load_dataset
from cleaner.planning import Batch, ask_provider, commit, prepare, recommend
from cleaner.profiling import Profile
from cleaner.provider import PROVIDERS, Provider, Selection, Unavailable
from cleaner.reporting import tables as report_tables
from cleaner.session import MAX_UNDO_BYTES, Proposal, Session
from cleaner.validation import MAX_UPLOAD_MB, DatasetError

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024

SAMPLE_CSV = (
    b"order_id,region,amount,order_date\n"
    b"001,North,100,2024-01-12\n"
    b"002,,200,03/04/2024\n"
    b"001,North,100,2024-01-12\n"
    b"003,north,5000,2024-02-30\n"
)

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "testserver"}
_SAFE_TITLE_RE = re.compile(r"^[\w -]{1,48}$")

_PROVIDER_ERRORS = {
    "configuration": "Check the URL and key. Local servers require loopback.",
    "authentication": "The provider rejected the key. Check it and try again.",
    "timeout": "The server timed out. Check the service or raise the timeout.",
    "rate limit": "The provider rate limit was reached. Try again later.",
    "connection": "Connection failed. Check the server address and network.",
    "model": "Enter a supported chat model for this endpoint.",
    "malformed response": "The server returned an unexpected response format.",
    "request rejected": "The provider rejected this request. Check the model and endpoint.",
    "cancelled": "The request was cancelled.",
    "consent": "Request changed after preview. Review and authorize it again.",
}


def _fail(msg: str, status: int = 400) -> HTTPException:
    return HTTPException(status_code=status, detail=msg)


def _profile_dict(stats: Profile) -> dict[str, Any]:
    details = []
    for c in stats.details:
        issues: list[str] = []
        if c.type_conflict:
            issues.append("mixed")
        if c.placeholders:
            issues.append("placeholder")
        if c.dates and c.dates.invalid:
            issues.append("invalid")
        if c.dates and c.dates.ambiguous:
            issues.append("ambiguous")
        if c.categories and c.categories.capitalization:
            issues.append("case")
        if c.categories and c.categories.whitespace:
            issues.append("spacing")
        details.append(
            {
                "position": c.position,
                "kind": c.kind,
                "dtype": c.dtype,
                "missing": c.missing,
                "missing_pct": round(c.missing_pct, 2),
                "unique": c.distinct,
                "identifier": c.identifier,
                "numeric": bool(c.numeric),
                "dates": bool(c.dates),
                "outliers": c.numeric.iqr_outliers if c.numeric else None,
                "issues": issues,
                "placeholder_count": c.placeholders,
            }
        )
    total_cells = max(1, stats.rows * stats.columns)
    return {
        "rows": stats.rows,
        "columns": stats.columns,
        "missing": stats.missing,
        "missing_pct": round((stats.missing / total_cells) * 100, 2),
        "duplicates": stats.duplicates,
        "memory_bytes": stats.memory_bytes,
        "details": details,
        "type_counts": _type_counts(stats),
    }


def _type_counts(stats: Profile) -> dict[str, int]:
    counts: dict[str, int] = {}
    for c in stats.details:
        counts[c.kind] = counts.get(c.kind, 0) + 1
    return counts


def _proposal_dict(plan: Proposal | None) -> dict[str, Any] | None:
    if not plan:
        return None
    action = plan.action
    return {
        "operation": action.operation,
        "group": REGISTRY.get(action.operation, ""),
        "reason": action.reason,
        "columns": list(action.columns),
        "positions": list(plan.positions),
        "rows": plan.rows,
        "sample": list(plan.sample),
        "failures": plan.failures,
        "bounds": list(plan.bounds) if plan.bounds else None,
        "shape": list(plan.shape),
        "missing": plan.missing,
        "new_type": plan.new_type,
        "executable": plan.executable,
    }


def _batch_dict(batch: Batch | None) -> dict[str, Any] | None:
    if not batch:
        return None
    steps = []
    for i, s in enumerate(batch.steps):
        steps.append(
            {
                "index": i,
                "operation": s.action.operation,
                "group": REGISTRY.get(s.action.operation, ""),
                "reason": s.evidence,
                "columns": list(s.action.columns),
                "enabled": True,
                "rows": s.action.estimated_impact,
                "risk": s.risk,
                "warnings": [s.loss] if s.loss else [],
            }
        )
    return {
        "goal": batch.request.goal,
        "version": batch.version,
        "steps": steps,
        "before": list(batch.before),
        "after": list(batch.after),
        "source": batch.source,
    }


def _history_list(sess: Session) -> list[dict[str, Any]]:
    items = []
    for ch in sess.history:
        items.append(
            {
                "version": ch.version,
                "operation": ch.operation,
                "rows": ch.rows,
                "before": list(ch.before),
                "after": list(ch.after),
                "positions": list(ch.positions),
                "source": ch.source,
            }
        )
    return items


class Workspace:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        saved = storage.load_state()
        self.theme: str = saved["theme"]
        self.chats: dict[str, dict[str, Any]] = {c["id"]: c for c in saved["chats"]}
        self.active_id: str | None = saved["active_id"]
        self.sessions: dict[str, Session] = {}
        self.filenames: dict[str, str] = {}
        self.provider: Provider | None = None
        self.offline_override = False
        if not self.chats:
            self.new_chat()
        self._restore_provider()

    def _restore_provider(self) -> None:
        if self.offline_override:
            return
        name = config.read_saved_provider()
        if name in PROVIDERS:
            cfg = config.read_settings(name)
            if cfg.configured:
                try:
                    self.provider = Provider(cfg)
                except Unavailable:
                    self.provider = None

    def persist(self) -> None:
        storage.save_state(self.theme, self.active_id, list(self.chats.values()))

    def new_chat(self) -> dict[str, Any]:
        c = storage.make_chat()
        self.chats[c["id"]] = c
        self.active_id = c["id"]
        self.persist()
        return c

    def get_chat(self, chat_id: str) -> dict[str, Any]:
        if chat_id not in self.chats:
            raise _fail("Conversation not found.", 404)
        return self.chats[chat_id]

    def get_session(self, chat_id: str) -> Session:
        self.get_chat(chat_id)
        sess = self.sessions.get(chat_id)
        if not sess:
            raise _fail("Attach a dataset to this conversation first.", 409)
        return sess

    def provider_summary(self) -> dict[str, Any]:
        if self.provider:
            return {
                "offline": False,
                "provider": self.provider.settings.provider,
                "label": self.provider.spec.label,
                "model": self.provider.settings.model,
            }
        return {"offline": True, "provider": "OFFLINE", "label": "Offline rules", "model": ""}

    def serialize_chat(self, chat_id: str) -> dict[str, Any]:
        c = self.get_chat(chat_id)
        sess = self.sessions.get(chat_id)
        msgs = (
            [{"role": r, "text": t} for r, t in sess.messages]
            if sess
            else list(c.get("messages", []))
        )
        view_tables: list[dict[str, Any]] = []
        if sess and sess.view:
            for title, rows in report_tables(sess.stats, sess.view):
                if rows:
                    view_tables.append({"title": title, "rows": rows})
        return {
            "id": c["id"],
            "title": c["title"],
            "messages": msgs,
            "has_dataset": sess is not None,
            "requires_reattach": bool(c.get("had_dataset") and sess is None),
            "filename": self.filenames.get(chat_id),
            "profile": _profile_dict(sess.stats) if sess else None,
            "view": sess.view if sess else None,
            "view_tables": view_tables,
            "pending": _proposal_dict(sess.pending) if sess else None,
            "batch": _batch_dict(sess.batch) if sess else None,
            "history": _history_list(sess) if sess else [],
            "can_undo": bool(sess and sess.undo),
            "can_restore": bool(sess and sess.history),
            "over_undo_budget": bool(sess and sess.stats.memory_bytes > MAX_UNDO_BYTES),
            "revision": sess.revision if sess else 0,
            "protected": sorted(sess.protected) if sess else [],
        }


ws = Workspace()
app = FastAPI(title="AIAgent Data Cleaning", docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def host_and_origin_guard(request: Request, call_next: Any) -> Response:
    host = (request.headers.get("host") or "").split(":")[0].strip("[]").lower()
    if host and host not in _LOOPBACK_HOSTS:
        return JSONResponse({"detail": "Loopback access only."}, status_code=403)
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin")
        if origin:
            parts = urlsplit(origin)
            ohost = (parts.hostname or "").lower()
            if ohost not in _LOOPBACK_HOSTS:
                return JSONResponse({"detail": "Cross-origin request rejected."}, status_code=403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


if WEB.is_dir():
    app.mount("/static", StaticFiles(directory=str(WEB)), name="static")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(WEB / "index.html")


@app.get("/api/state")
def get_state() -> dict[str, Any]:
    with ws.lock:
        active = ws.active_id
        if active not in ws.chats:
            active = ws.new_chat()["id"]
        chats = [
            {
                "id": cid,
                "title": c["title"],
                "has_dataset": cid in ws.sessions,
                "filename": ws.filenames.get(cid),
                "updated_at": c.get("updated_at", ""),
            }
            for cid, c in reversed(ws.chats.items())
        ]
        return {
            "theme": ws.theme,
            "active_id": active,
            "chats": chats,
            "active_chat": ws.serialize_chat(active),
            "provider": ws.provider_summary(),
            "operations": {g: list(ops) for g, ops in GROUPS.items() if g != "History"},
            "formats": list(FORMATS),
            "max_upload_mb": MAX_UPLOAD_MB,
        }


class ThemeBody(BaseModel):
    theme: str


@app.post("/api/theme")
def set_theme(body: ThemeBody) -> dict[str, str]:
    if body.theme not in ("light", "dark"):
        raise _fail("Invalid theme.")
    with ws.lock:
        ws.theme = body.theme
        ws.persist()
        return {"theme": ws.theme}


@app.post("/api/chats")
def create_chat() -> dict[str, Any]:
    with ws.lock:
        c = ws.new_chat()
        return {"chat": ws.serialize_chat(c["id"])}


@app.post("/api/chats/{chat_id}/select")
def select_chat(chat_id: str) -> dict[str, Any]:
    with ws.lock:
        ws.get_chat(chat_id)
        ws.active_id = chat_id
        ws.persist()
        return {"chat": ws.serialize_chat(chat_id)}


class RenameBody(BaseModel):
    title: str = Field(min_length=1, max_length=48)


@app.patch("/api/chats/{chat_id}")
def rename_chat(chat_id: str, body: RenameBody) -> dict[str, Any]:
    title = body.title.strip()
    if not _SAFE_TITLE_RE.fullmatch(title):
        raise _fail("Use letters, numbers, spaces or hyphens only.")
    with ws.lock:
        c = ws.get_chat(chat_id)
        c["title"] = title
        ws.persist()
        return {"chat": ws.serialize_chat(chat_id)}


@app.delete("/api/chats/{chat_id}")
def delete_chat(chat_id: str) -> dict[str, Any]:
    with ws.lock:
        ws.get_chat(chat_id)
        ws.chats.pop(chat_id, None)
        ws.sessions.pop(chat_id, None)
        ws.filenames.pop(chat_id, None)
        if not ws.chats:
            ws.new_chat()
        elif ws.active_id == chat_id:
            ws.active_id = next(reversed(ws.chats))
        ws.persist()
        return {"active_id": ws.active_id}


@app.delete("/api/chats")
def clear_chats() -> dict[str, Any]:
    with ws.lock:
        ws.chats.clear()
        ws.sessions.clear()
        ws.filenames.clear()
        c = ws.new_chat()
        return {"active_id": c["id"]}


def _attach_bytes(chat_id: str, filename: str, raw: bytes) -> dict[str, Any]:
    safe_name = Path(filename or "dataset.csv").name[:120]
    try:
        frame = load_dataset(safe_name, raw)
    except DatasetError as exc:
        raise _fail(str(exc), 400) from None
    except Exception:
        raise _fail("Could not parse this file. Check the format and size.", 400) from None
    placeholders = config.read_settings().placeholders
    sess = Session(frame, placeholders=placeholders)
    ws.sessions[chat_id] = sess
    ws.filenames[chat_id] = safe_name
    c = ws.get_chat(chat_id)
    c["had_dataset"] = True
    c["messages"] = []
    if c["title"] == "New chat":
        stem = re.sub(r"[^\w -]+", " ", Path(safe_name).stem).strip()[:40]
        if stem:
            c["title"] = stem
    ws.persist()
    return {"chat": ws.serialize_chat(chat_id)}


@app.post("/api/chats/{chat_id}/upload")
async def upload_dataset(chat_id: str, file: UploadFile = File(...)) -> dict[str, Any]:
    ext = Path(file.filename or "").suffix.lower().lstrip(".")
    if ext not in READERS:
        raise _fail(f"Unsupported format. Supported: {', '.join(READERS)}.", 400)
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise _fail(f"File exceeds {MAX_UPLOAD_MB} MB limit.", 413)
    with ws.lock:
        ws.get_chat(chat_id)
        return _attach_bytes(chat_id, file.filename or f"upload.{ext}", data)


@app.post("/api/chats/{chat_id}/sample")
def load_sample(chat_id: str) -> dict[str, Any]:
    with ws.lock:
        ws.get_chat(chat_id)
        return _attach_bytes(chat_id, "Sample orders.csv", SAMPLE_CSV)


@app.delete("/api/chats/{chat_id}/dataset")
def detach_dataset(chat_id: str) -> dict[str, Any]:
    with ws.lock:
        c = ws.get_chat(chat_id)
        ws.sessions.pop(chat_id, None)
        ws.filenames.pop(chat_id, None)
        c["had_dataset"] = False
        ws.persist()
        return {"chat": ws.serialize_chat(chat_id)}


@app.get("/api/chats/{chat_id}/preview")
def get_preview(chat_id: str, reveal: bool = False, limit: int = 50) -> dict[str, Any]:
    with ws.lock:
        sess = ws.get_session(chat_id)
        if not reveal:
            return {"revealed": False, "columns": [], "rows": []}
        max_rows = max(1, min(limit, 100))
        cols = list(range(1, min(sess.stats.columns, 20) + 1))
        subset = sess.working.iloc[:max_rows, [i - 1 for i in cols]]
        headers = [f"Column {i}" for i in cols]
        rows = []
        for idx in range(len(subset)):
            row = []
            for j in range(len(cols)):
                val = subset.iloc[idx, j]
                row.append(None if val is None or (val != val) else str(val)[:180])
            rows.append(row)
        return {"revealed": True, "columns": headers, "rows": rows, "total_rows": sess.stats.rows}


class MessageBody(BaseModel):
    text: str = Field(min_length=1, max_length=500)


@app.post("/api/chats/{chat_id}/message")
def post_message(chat_id: str, body: MessageBody) -> dict[str, Any]:
    with ws.lock:
        sess = ws.get_session(chat_id)
        respond(sess, body.text)
        c = ws.get_chat(chat_id)
        c["messages"] = [{"role": r, "text": t} for r, t in sess.messages[-storage.MAX_MESSAGES :]]
        ws.persist()
        return {"chat": ws.serialize_chat(chat_id)}


class PlanBody(BaseModel):
    goal: str = "general"


@app.post("/api/chats/{chat_id}/plan")
def create_plan(chat_id: str, body: PlanBody) -> dict[str, Any]:
    allowed = {"general", "missing", "dates", "sql", "power_bi", "text"}
    if body.goal not in allowed:
        raise _fail("Invalid planning goal.")
    with ws.lock:
        sess = ws.get_session(chat_id)
        sess.batch = prepare(sess, body.goal)  # type: ignore[arg-type]
        sess.pending = None
        return {"chat": ws.serialize_chat(chat_id)}


class RevisePlanBody(BaseModel):
    enabled_indices: list[int]


@app.post("/api/chats/{chat_id}/plan/revise")
def revise_plan(chat_id: str, body: RevisePlanBody) -> dict[str, Any]:
    with ws.lock:
        sess = ws.get_session(chat_id)
        if not sess.batch:
            raise _fail("No active cleaning plan.")
        enabled = set(body.enabled_indices)
        choices = tuple(s.choice for i, s in enumerate(sess.batch.steps) if i in enabled)
        if not choices:
            sess.batch = None
            return {"chat": ws.serialize_chat(chat_id)}
        sel = Selection(version=sess.revision, steps=choices)
        sess.batch = prepare(sess, sess.batch.request.goal, selection=sel, source=sess.batch.source)
        return {"chat": ws.serialize_chat(chat_id)}


class ApproveBody(BaseModel):
    approved: bool = False


@app.post("/api/chats/{chat_id}/plan/apply")
def apply_plan(chat_id: str, body: ApproveBody) -> dict[str, Any]:
    if body.approved is not True:
        raise _fail("Explicit approval is required.", 400)
    with ws.lock:
        sess = ws.get_session(chat_id)
        if not sess.batch:
            raise _fail("No active cleaning plan.")
        try:
            commit(sess, sess.batch, approved=True)
        except (DatasetError, PermissionError) as exc:
            raise _fail(str(exc), 400) from None
        c = ws.get_chat(chat_id)
        c["messages"] = [{"role": r, "text": t} for r, t in sess.messages[-storage.MAX_MESSAGES :]]
        ws.persist()
        return {"chat": ws.serialize_chat(chat_id)}


@app.post("/api/chats/{chat_id}/plan/discard")
def discard_plan(chat_id: str) -> dict[str, Any]:
    with ws.lock:
        sess = ws.get_session(chat_id)
        sess.batch = None
        return {"chat": ws.serialize_chat(chat_id)}


@app.get("/api/chats/{chat_id}/plan/provider-preview")
def plan_provider_preview(chat_id: str) -> dict[str, Any]:
    with ws.lock:
        sess = ws.get_session(chat_id)
        if not ws.provider:
            raise _fail("Configure an AI provider in Settings first.", 400)
        if not sess.batch:
            raise _fail("Generate a cleaning plan first.", 400)
        try:
            req = provider_request(sess, sess.batch)
            prev = ws.provider.preview(req)
            return {
                "provider": prev.provider,
                "endpoint": prev.endpoint,
                "body": prev.body,
            }
        except Unavailable as exc:
            raise _fail(_PROVIDER_ERRORS.get(exc.error.code, "Provider unavailable."), 400) from None


@app.post("/api/chats/{chat_id}/plan/provider-apply")
def plan_provider_apply(chat_id: str, body: ApproveBody) -> dict[str, Any]:
    if body.approved is not True:
        raise _fail("Explicit per-request consent is required.", 400)
    with ws.lock:
        sess = ws.get_session(chat_id)
        if not ws.provider or not sess.batch:
            raise _fail("Configure a provider and generate a plan first.", 400)
        try:
            req, _, _ = recommend(sess, sess.batch.request.goal)
            prev = ws.provider.preview(req)
            err = ask_provider(sess, ws.provider, prev)
            if err:
                raise _fail(f"Provider fallback ({err}). Kept offline plan.", 400)
            return {"chat": ws.serialize_chat(chat_id)}
        except Unavailable as exc:
            raise _fail(_PROVIDER_ERRORS.get(exc.error.code, "Provider unavailable."), 400) from None


class ProposeBody(BaseModel):
    operation: str
    columns: list[int] = Field(default_factory=list)
    parameters: dict[str, Any] = Field(default_factory=dict)
    reason: str = "User-selected cleaning operation."


@app.post("/api/chats/{chat_id}/propose")
def propose_op(chat_id: str, body: ProposeBody) -> dict[str, Any]:
    if body.operation not in REGISTRY:
        raise _fail("Unknown operation.")
    with ws.lock:
        sess = ws.get_session(chat_id)
        try:
            action = Action(
                operation=body.operation,  # type: ignore[arg-type]
                columns=tuple(body.columns),
                parameters=Parameters(**body.parameters),
                reason=body.reason[:200],
            )
            sess.propose(action)
        except DatasetError as exc:
            raise _fail(str(exc), 400) from None
        except Exception:
            raise _fail("Check the operation parameters and column selection.", 400) from None
        return {"chat": ws.serialize_chat(chat_id)}


@app.post("/api/chats/{chat_id}/proposal/resolve")
def resolve_op(chat_id: str, body: ApproveBody) -> dict[str, Any]:
    with ws.lock:
        sess = ws.get_session(chat_id)
        if not sess.pending:
            raise _fail("No pending proposal.", 409)
        try:
            resolve_review(sess, approved=body.approved, expected=sess.pending)
        except DatasetError as exc:
            raise _fail(str(exc), 400) from None
        c = ws.get_chat(chat_id)
        c["messages"] = [{"role": r, "text": t} for r, t in sess.messages[-storage.MAX_MESSAGES :]]
        ws.persist()
        return {"chat": ws.serialize_chat(chat_id)}


@app.post("/api/chats/{chat_id}/undo")
def undo_change(chat_id: str) -> dict[str, Any]:
    with ws.lock:
        sess = ws.get_session(chat_id)
        if not sess.undo:
            raise _fail("Nothing to undo.", 409)
        plan = sess.propose(Action(operation="undo", reason="Undo latest change."))
        sess.apply(plan, approved=True)
        return {"chat": ws.serialize_chat(chat_id)}


@app.post("/api/chats/{chat_id}/restore")
def restore_original(chat_id: str) -> dict[str, Any]:
    with ws.lock:
        sess = ws.get_session(chat_id)
        if not sess.history:
            raise _fail("Dataset is already at the original version.", 409)
        plan = sess.propose(Action(operation="restore", reason="Restore original upload."))
        sess.apply(plan, approved=True)
        return {"chat": ws.serialize_chat(chat_id)}


@app.get("/api/chats/{chat_id}/export/{fmt}")
def download_export(chat_id: str, fmt: str) -> Response:
    if fmt not in FORMATS:
        raise _fail("Unsupported export format.")
    with ws.lock:
        sess = ws.get_session(chat_id)
        try:
            exported = export_dataset(sess.working, fmt)
            data = exported[0] if isinstance(exported, tuple) else exported
        except DatasetError as exc:
            raise _fail(str(exc), 400) from None
        media = {
            "csv": "text/csv; charset=utf-8",
            "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "json": "application/json; charset=utf-8",
            "parquet": "application/octet-stream",
        }[fmt]
        return Response(
            content=data,
            media_type=media,
            headers={"Content-Disposition": f'attachment; filename="cleaned_dataset.{fmt}"'},
        )


@app.get("/api/chats/{chat_id}/report/{fmt}")
def download_report(chat_id: str, fmt: str) -> Response:
    with ws.lock:
        sess = ws.get_session(chat_id)
        if fmt == "md":
            content = audit_markdown(audit_report(sess))
            return Response(
                content=content.encode("utf-8"),
                media_type="text/markdown; charset=utf-8",
                headers={"Content-Disposition": 'attachment; filename="quality_report.md"'},
            )
        if fmt == "json":
            return JSONResponse(
                content=audit_report(sess),
                headers={"Content-Disposition": 'attachment; filename="quality_report.json"'},
            )
        raise _fail("Unsupported report format.")


# --- Provider configuration API (never returns API keys) ---


@app.get("/api/providers")
def list_providers() -> dict[str, Any]:
    with ws.lock:
        items = []
        for pid, spec in PROVIDERS.items():
            cfg = config.read_settings(pid)
            saved_keys = config.env_provider_keys(pid)
            items.append(
                {
                    "id": pid,
                    "label": spec.label,
                    "base": spec.base,
                    "local": spec.local,
                    "discovery": spec.discovery,
                    "model": cfg.model,
                    "base_url": cfg.base_url or spec.base,
                    "timeout": cfg.timeout,
                    "has_key": bool(cfg.api_key.get_secret_value()),
                    "saved_in_env": bool(saved_keys),
                }
            )
        return {"active": ws.provider_summary(), "providers": items}


class ProviderConfigBody(BaseModel):
    provider: str
    model: str = ""
    api_key: str = ""
    base_url: str = ""
    timeout: int = Field(default=30, ge=2, le=90)


def _build_client(body: ProviderConfigBody) -> Provider:
    if body.provider not in PROVIDERS:
        raise _fail("Unknown AI provider.")
    spec = PROVIDERS[body.provider]
    existing = config.read_settings(body.provider)
    base = body.base_url.strip() or existing.base_url or spec.base
    raw_key = body.api_key.strip()
    if raw_key:
        secret = SecretStr(raw_key)
    else:
        same_base = base.rstrip("/") == (existing.base_url or spec.base).rstrip("/")
        secret = existing.api_key if same_base else SecretStr("")
    return Provider(
        config.Settings(
            provider=body.provider,
            model=body.model.strip(),
            base_url=base,
            api_key=secret,
            timeout=body.timeout,
        )
    )


@app.post("/api/providers/models")
def discover_models(body: ProviderConfigBody) -> dict[str, Any]:
    try:
        client = _build_client(body)
        models = client.list_models(refresh=True)
        return {"models": [m.id for m in models if m.chat is not False]}
    except Unavailable as exc:
        raise _fail(_PROVIDER_ERRORS.get(exc.error.code, "Could not list models."), 400) from None
    except ValueError:
        raise _fail("Check the provider endpoint and key.", 400) from None


@app.post("/api/providers/test")
def test_provider(body: ProviderConfigBody) -> dict[str, Any]:
    try:
        client = _build_client(body)
        client.test_connection()
        return {"ok": True, "message": "The selected model returned a valid response."}
    except Unavailable as exc:
        raise _fail(_PROVIDER_ERRORS.get(exc.error.code, "Connection test failed."), 400) from None
    except ValueError:
        raise _fail("Check the endpoint, model and timeout.", 400) from None


@app.post("/api/providers/save")
def save_provider(body: ProviderConfigBody) -> dict[str, Any]:
    try:
        client = _build_client(body)
        client.preview()
        spec = PROVIDERS[body.provider]
        updates: dict[str, str | None] = {
            "AI_PROVIDER": body.provider,
            f"{body.provider}_MODEL": client.settings.model,
            "AI_TIMEOUT": str(client.settings.timeout),
        }
        if spec.local or not spec.base:
            updates[f"{body.provider}_BASE_URL"] = client.base
        if client.settings.api_key.get_secret_value():
            updates[f"{body.provider}_API_KEY"] = client.settings.api_key.get_secret_value()
        config.update_env(updates)
        with ws.lock:
            ws.offline_override = False
            ws.provider = client
            return {
                "ok": True,
                "message": f"Saved {client.spec.label} ({client.settings.model}) to local .env.",
                "active": ws.provider_summary(),
            }
    except Unavailable as exc:
        raise _fail(_PROVIDER_ERRORS.get(exc.error.code, "Invalid configuration."), 400) from None
    except ValueError:
        raise _fail("Check the endpoint, model and timeout.", 400) from None


class ProviderIdBody(BaseModel):
    provider: str


@app.post("/api/providers/remove")
def remove_provider(body: ProviderIdBody) -> dict[str, Any]:
    if body.provider not in PROVIDERS:
        raise _fail("Unknown provider.")
    prefix = body.provider + "_"
    updates: dict[str, str | None] = {
        prefix + "API_KEY": None,
        prefix + "MODEL": None,
        prefix + "BASE_URL": None,
    }
    if config.read_saved_provider() == body.provider:
        updates["AI_PROVIDER"] = None
    config.update_env(updates)
    with ws.lock:
        if ws.provider and ws.provider.settings.provider == body.provider:
            ws.provider = None
        return {"ok": True, "active": ws.provider_summary()}


@app.post("/api/providers/offline")
def set_offline() -> dict[str, Any]:
    with ws.lock:
        ws.provider = None
        ws.offline_override = True
        return {"ok": True, "active": ws.provider_summary()}


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the local AIAgent Data Cleaning workspace.")
    parser.add_argument("--host", default="127.0.0.1", help="Loopback host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8503, help="Port to listen on (default: 8503)")
    args = parser.parse_args()
    if args.host not in _LOOPBACK_HOSTS:
        raise SystemExit("Refusing to bind outside loopback (127.0.0.1 / localhost / ::1).")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
