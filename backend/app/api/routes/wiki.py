"""LLM Wiki API (WIKI-001..012, audit view). Users read only live pages; admins see drafts and history."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.deps import AdminUser, AnyUser, Db, DepsDep
from app.db.models import WikiAudit, WikiDocument, WikiDocumentVersion
from app.domain.errors import NotFound
from app.jobs.service import submit_job
from app.wiki import service as svc
from app.wiki.links import render_links

router = APIRouter(prefix="/wiki", tags=["wiki"])


class CreateWikiIn(BaseModel):
    name: str = "Project Wiki"
    seed_paths: list[str] = Field(min_length=1)


class DocIn(BaseModel):
    slug: str
    title: str
    content: str
    doc_type: str = "concept"


class EditIn(BaseModel):
    content: str
    title: str | None = None
    base_version: int | None = None


def _doc_view(d: WikiDocument) -> dict[str, Any]:
    return {"id": d.id, "slug": d.slug, "title": d.title, "type": d.doc_type, "origin": d.origin, "summary": d.summary, "status": d.status,
            "live": d.indexed_version_id is not None, "stale": d.stale, "indexed_version_id": d.indexed_version_id}


def _ver_view(v: WikiDocumentVersion, with_content: bool = False) -> dict[str, Any]:
    out = {"id": v.id, "number": v.number, "state": v.state, "title": v.title, "author": v.author, "content_hash": v.content_hash,
           "created_at": v.created_at.isoformat(), "provenance": v.provenance, "verification": v.verification}
    if with_content:
        out["content"] = v.content
    return out


@router.post("", status_code=201)
async def create_wiki(body: CreateWikiIn, s: Db, deps: DepsDep, user: AdminUser) -> dict[str, Any]:
    """Create the Wiki and publish the seed documents."""
    sp = await svc.create_wiki(deps, s, body.name, body.seed_paths, user.username)
    return {"id": sp.id, "name": sp.name}


@router.get("")
async def wiki_info(s: Db, _: AnyUser) -> dict[str, Any]:
    """Wiki status: revision and counts."""
    sp = await svc.get_space(s)
    live = len(await svc.live_documents(s, sp.id))
    total = (await s.execute(select(func.count()).select_from(WikiDocument))).scalar() or 0
    return {"id": sp.id, "name": sp.name, "wiki_revision": sp.wiki_revision, "live_pages": live, "pages": total,
            "last_rule_lint_at": sp.last_rule_lint_at.isoformat() if sp.last_rule_lint_at else None,
            "last_model_lint_at": sp.last_model_lint_at.isoformat() if sp.last_model_lint_at else None}


@router.get("/documents")
async def list_documents(s: Db, user: AnyUser, q: str | None = None, status: str | None = None, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
    """List and search pages. Non-admins see live pages only."""
    query = select(WikiDocument).order_by(WikiDocument.slug)
    if user.role != "admin":
        query = query.where(WikiDocument.indexed_version_id.is_not(None), WikiDocument.status == "active")
    elif status:
        query = query.where(WikiDocument.status == status)
    if q:
        query = query.where(WikiDocument.title.ilike(f"%{q}%") | WikiDocument.slug.ilike(f"%{q}%") | WikiDocument.summary.ilike(f"%{q}%"))
    return [_doc_view(d) for d in (await s.execute(query.limit(min(limit, 200)).offset(offset))).scalars()]


@router.post("/documents", status_code=201)
async def create_document(body: DocIn, s: Db, deps: DepsDep, user: AdminUser) -> dict[str, Any]:
    """Create a hand-written draft page."""
    doc, warnings = await svc.create_document(deps, s, body.slug, body.title, body.content, body.doc_type, user.username)
    return {**_doc_view(doc), "warnings": warnings}


@router.get("/index-page")
async def index_page(s: Db, _: AnyUser) -> dict[str, str]:
    """The generated index page (live pages by type)."""
    sp = await svc.get_space(s)
    return {"markdown": await svc.index_page(s, sp.id)}


@router.get("/documents/{doc_id}")
async def read_document(doc_id: str, s: Db, user: AnyUser) -> dict[str, Any]:
    """Read a page. Users get the live version; admins also get the latest draft."""
    doc = await svc.get_document(s, doc_id)
    live = await svc.live_version(s, doc)
    if user.role != "admin" and (live is None or doc.status != "active"):
        raise NotFound("Document not found")
    live_slugs = {d.slug for d in await svc.live_documents(s, doc.wiki_id)}
    out: dict[str, Any] = {**_doc_view(doc), "live_version": _ver_view(live, True) if live else None,
                           "rendered": render_links(live.content, live_slugs) if live else None}
    if user.role == "admin":
        out["latest_version"] = _ver_view(await svc.latest_version(s, doc_id), True)
    return out


@router.put("/documents/{doc_id}")
async def edit_document(doc_id: str, body: EditIn, s: Db, deps: DepsDep, user: AdminUser) -> dict[str, Any]:
    """Save a new draft version. 409 if ``base_version`` is stale."""
    ver, warnings = await svc.edit_document(deps, s, doc_id, body.content, body.title, body.base_version, user.username)
    return {**_ver_view(ver), "warnings": warnings}


@router.get("/documents/{doc_id}/versions")
async def versions(doc_id: str, s: Db, _: AdminUser) -> list[dict[str, Any]]:
    """Version history."""
    await svc.get_document(s, doc_id)
    rows = (await s.execute(select(WikiDocumentVersion).where(WikiDocumentVersion.document_id == doc_id).order_by(WikiDocumentVersion.number.desc()))).scalars()
    return [_ver_view(v) for v in rows]


@router.get("/documents/{doc_id}/diff")
async def diff(doc_id: str, a: int, b: int, s: Db, _: AdminUser) -> dict[str, str]:
    """Unified diff of two versions."""
    vs = {v.number: v for v in (await s.execute(select(WikiDocumentVersion).where(WikiDocumentVersion.document_id == doc_id))).scalars()}
    if a not in vs or b not in vs:
        raise NotFound("Version not found")
    return {"diff": svc.diff_versions(vs[a], vs[b])}


@router.post("/documents/{doc_id}/publish/{number}", status_code=202)
async def publish(doc_id: str, number: int, s: Db, deps: DepsDep, user: AdminUser) -> dict[str, Any]:
    """Publish a version (phase 1) and queue indexing (phase 2)."""
    return await svc.publish(deps, s, doc_id, number, user.username)


@router.post("/documents/{doc_id}/archive")
async def archive(doc_id: str, s: Db, deps: DepsDep, user: AdminUser) -> dict[str, str]:
    """Archive a page; it leaves search immediately."""
    await svc.archive(deps, s, doc_id, user.username)
    return {"status": "archived"}


@router.post("/documents/{doc_id}/restore/{number}")
async def restore(doc_id: str, number: int, s: Db, deps: DepsDep, user: AdminUser) -> dict[str, Any]:
    """Restore an old version as a new draft."""
    return _ver_view(await svc.restore_version(deps, s, doc_id, number, user.username))


@router.delete("/documents/{doc_id}")
async def delete(doc_id: str, s: Db, deps: DepsDep, user: AdminUser) -> dict[str, str]:
    """Delete a never-published or unreferenced archived page."""
    await svc.delete_document(deps, s, doc_id, user.username)
    return {"status": "deleted"}


@router.get("/documents/{doc_id}/links")
async def links(doc_id: str, s: Db, user: AnyUser) -> dict[str, Any]:
    """Links and backlinks between live pages."""
    doc = await svc.get_document(s, doc_id)
    if user.role != "admin" and doc.indexed_version_id is None:
        raise NotFound("Document not found")
    return await svc.links_for(s, doc)


@router.post("/reindex", status_code=202)
async def reindex(s: Db, deps: DepsDep, user: AdminUser) -> dict[str, Any]:
    """Queue indexing for every live page's current version."""
    await s.commit()
    ids_ = []
    for d in await svc.live_documents(s):
        jid, _ = await submit_job(deps, "wiki_index", {"version_id": d.indexed_version_id}, created_by=user.username)
        ids_.append(jid)
    return {"job_ids": ids_}


@router.get("/audit")
async def audit_rows(s: Db, _: AdminUser, document_id: str | None = None, operation: str | None = None, job_id: str | None = None,
                     run_id: str | None = None, build_id: str | None = None, status: str | None = None, limit: int = 100, offset: int = 0,
                     order: str = "asc") -> list[dict[str, Any]]:
    """``wiki_audit`` rows in time order, with filters (Wiki Activity screen)."""
    q = select(WikiAudit)
    for col, val in ((WikiAudit.document_id, document_id), (WikiAudit.operation, operation), (WikiAudit.job_id, job_id),
                     (WikiAudit.run_id, run_id), (WikiAudit.build_id, build_id), (WikiAudit.status, status)):
        if val:
            q = q.where(col == val)
    q = q.order_by(WikiAudit.id.desc() if order == "desc" else WikiAudit.id).limit(min(limit, 500)).offset(offset)
    return [{"id": a.id, "ts": a.ts.isoformat(), "operation": a.operation, "process": a.process, "actor": a.actor, "status": a.status,
             "message": a.message, "document_id": a.document_id, "version_id": a.version_id, "job_id": a.job_id, "run_id": a.run_id,
             "build_id": a.build_id, "duration_ms": a.duration_ms, "model": a.model, "input_tokens": a.input_tokens,
             "output_tokens": a.output_tokens, "details": a.details} for a in (await s.execute(q)).scalars()]


# -- builder (M1.2b) -------------------------------------------------------------------------------------------------
from app.wiki import builder  # noqa: E402


class BuildIn(BaseModel):
    repository_id: str


class PlanIn(BaseModel):
    plan: list[dict[str, Any]]


class ApproveIn(BaseModel):
    version_ids: list[str] | None = None
    build_id: str | None = None


@router.post("/build", status_code=201)
async def start_build(body: BuildIn, s: Db, deps: DepsDep, user: AdminUser) -> dict[str, Any]:
    """Plan the pages (one model call) and show the cost estimate. Nothing is written yet."""
    b = await builder.plan_build(deps, s, body.repository_id, user.username)
    return await builder.build_view(s, b.id)


@router.put("/build/{build_id}/plan")
async def edit_plan(build_id: str, body: PlanIn, s: Db, deps: DepsDep, _: AdminUser) -> dict[str, Any]:
    """Rename, drop or add planned pages."""
    await builder.update_plan(deps, s, build_id, body.plan)
    return await builder.build_view(s, build_id)


@router.post("/build/{build_id}/approve-plan", status_code=202)
async def approve_plan(build_id: str, s: Db, deps: DepsDep, user: AdminUser) -> dict[str, str]:
    """Approve the plan; the writing job starts."""
    return {"job_id": await builder.approve_plan(deps, s, build_id, user.username)}


@router.get("/build/{build_id}")
async def get_build(build_id: str, s: Db, _: AdminUser) -> dict[str, Any]:
    """Build status and the draft review queue."""
    return await builder.build_view(s, build_id)


@router.post("/drafts/approve", status_code=202)
async def approve_drafts(body: ApproveIn, s: Db, deps: DepsDep, user: AdminUser) -> dict[str, Any]:
    """Approve one draft, several, or a whole build."""
    return {"version_ids": await builder.approve_drafts(deps, s, body.version_ids, body.build_id, user.username)}


@router.post("/drafts/reject")
async def reject_drafts(body: ApproveIn, s: Db, deps: DepsDep, user: AdminUser) -> dict[str, int]:
    """Reject drafts."""
    return {"rejected": await builder.reject_drafts(deps, s, body.version_ids or [], user.username)}


# -- lint (M2.2) -----------------------------------------------------------------------------------------------------
from sqlalchemy import select as _select  # noqa: E402

from app.db.models import WikiLintFinding  # noqa: E402


class LintIn(BaseModel):
    kind: str = "rule"  # rule | model | both


@router.post("/lint", status_code=202)
async def run_lint(body: LintIn, s: Db, deps: DepsDep, user: AdminUser) -> dict[str, Any]:
    """Start a lint run by hand. Model checks stop at the spend cap (settings)."""
    if body.kind not in ("rule", "model", "both"):
        from app.domain.errors import ValidationFailed  # noqa: PLC0415

        raise ValidationFailed("kind must be rule, model or both")
    await s.commit()
    jid, _ = await submit_job(deps, "wiki_lint", {"kind": body.kind, "force": True}, created_by=user.id)
    return {"job_id": jid}


@router.get("/lint/{run_id}")
async def lint_report(run_id: str, s: Db, _: AdminUser) -> list[dict[str, Any]]:
    """Findings of one lint run, each marked rule_check / checked_against_source / not_checked."""
    rows = (await s.execute(_select(WikiLintFinding).where(WikiLintFinding.run_id == run_id).order_by(WikiLintFinding.created_at))).scalars()
    return [{"kind": f.kind, "document_id": f.document_id, "basis": f.check_basis, "message": f.message} for f in rows]
