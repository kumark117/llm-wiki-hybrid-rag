"""Wiki documents, versions, publishing, archive, delete (WIKI-001..012). Services take a session; the caller commits."""
from __future__ import annotations

import difflib
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.container import Deps
from app.db.models import (
    QuerySource,
    WikiDocument,
    WikiDocumentVersion,
    WikiLink,
    WikiSnapshot,
    WikiSpace,
)
from app.domain.errors import Conflict, NotFound, ValidationFailed
from app.domain.text import sha256
from app.ingestion.golden import load_guard
from app.ingestion.secrets import scan_text
from app.jobs.service import submit_job
from app.wiki.audit import audit
from app.wiki.links import SLUG_RE, slugify
from app.wiki.summary import extract_summary

SEED_TYPES = ["overview", "concept", "decision"]


async def get_space(s: AsyncSession) -> WikiSpace:
    """The single Wiki of this project."""
    sp = (await s.execute(select(WikiSpace).order_by(WikiSpace.created_at))).scalars().first()
    if sp is None:
        raise NotFound("No Wiki exists yet. Create one first.")
    return sp


async def check_content(deps: Deps, s: AsyncSession, content: str) -> dict[str, Any]:
    """Warnings shown on save and publish: secret locations (rule + line, no values) and golden-answer containment."""
    guard = await load_guard(s, deps.settings.golden_dir)
    return {"secrets": [{"rule": f.rule, "line": f.line} for f in scan_text(content)], "golden_answer": guard.contains_golden(content)}


async def create_wiki(deps: Deps, s: AsyncSession, name: str, seed_paths: list[str], actor: str) -> WikiSpace:
    """Create the Wiki and publish the seed documents (WIKI-001/002). A missing seed file is a validation error, nothing is created."""
    if (await s.execute(select(WikiSpace))).first():
        raise Conflict("A Wiki already exists for this project")
    missing = [p for p in seed_paths if not Path(p).is_file()]
    if missing or not seed_paths:
        raise ValidationFailed("Seed files not found. Fix the paths or create the files.", {"missing": missing or ["(no seed paths given)"]})
    sp = WikiSpace(name=name, seed_paths=seed_paths)
    s.add(sp)
    await s.flush()
    audit(s, deps, "create_wiki", f"Created Wiki `{name}` with {len(seed_paths)} seed files", wiki_id=sp.id, actor=actor,
          details={"seed_files": [Path(p).name for p in seed_paths]})
    to_index: list[str] = []
    for i, p in enumerate(seed_paths):
        text = Path(p).read_text(encoding="utf-8", errors="replace")
        slug = slugify(Path(p).stem.replace(".", "-"))
        doc, ver = await _new_document(deps, s, sp, slug, Path(p).stem.replace(".", " ").replace("_", " ").title(), text,
                                       SEED_TYPES[min(i, 2)], "seeded", actor, {"source_path": Path(p).name, "source_hash": sha256(text)})
        audit(s, deps, "seed", f"Read {Path(p).name} and created page `{slug}`, version 1", wiki_id=sp.id, document_id=doc.id,
              version_id=ver.id, actor=actor, details={"slug": slug, "content_hash": ver.content_hash[:12]})
        ver.state = "published"
        audit(s, deps, "publish", "Version 1 marked published; indexing job queued", wiki_id=sp.id, document_id=doc.id, version_id=ver.id,
              actor=actor, details={"slug": slug})
        to_index.append(ver.id)
    await s.commit()
    for vid in to_index:
        await submit_job(deps, "wiki_index", {"version_id": vid}, created_by=actor)
    return sp


async def _new_document(deps: Deps, s: AsyncSession, sp: WikiSpace, slug: str, title: str, content: str, doc_type: str, origin: str,
                        author: str, provenance: dict[str, Any], build_id: str | None = None) -> tuple[WikiDocument, WikiDocumentVersion]:
    if not SLUG_RE.match(slug):
        raise ValidationFailed("Slug must be lower-case words joined by hyphens", {"slug": slug})
    if (await s.execute(select(WikiDocument).where(WikiDocument.wiki_id == sp.id, WikiDocument.slug == slug))).first():
        raise Conflict(f"A page with slug `{slug}` already exists")
    doc = WikiDocument(wiki_id=sp.id, slug=slug, title=title, doc_type=doc_type, origin=origin, summary=extract_summary(content))
    s.add(doc)
    await s.flush()
    ver = WikiDocumentVersion(document_id=doc.id, number=1, title=title, content=content, content_hash=sha256(content), author=author,
                              provenance=provenance, build_id=build_id)
    s.add(ver)
    await s.flush()
    return doc, ver


async def create_document(deps: Deps, s: AsyncSession, slug: str, title: str, content: str, doc_type: str, actor: str) -> tuple[WikiDocument, dict[str, Any]]:
    """Create a hand-written page as draft version 1 (WIKI-003)."""
    sp = await get_space(s)
    doc, ver = await _new_document(deps, s, sp, slug, title, content, doc_type, "hand", actor, {})
    warnings = await check_content(deps, s, content)
    audit(s, deps, "create_page", f"Created draft page `{slug}`, version 1", wiki_id=sp.id, document_id=doc.id, version_id=ver.id, actor=actor,
          details={"slug": slug, "type": doc_type, "warnings": {"secrets": len(warnings["secrets"]), "golden": warnings["golden_answer"]}})
    return doc, warnings


async def latest_version(s: AsyncSession, doc_id: str) -> WikiDocumentVersion:
    v = (await s.execute(select(WikiDocumentVersion).where(WikiDocumentVersion.document_id == doc_id)
                         .order_by(WikiDocumentVersion.number.desc()))).scalars().first()
    if v is None:
        raise NotFound("Document has no versions")
    return v


async def get_document(s: AsyncSession, doc_id: str) -> WikiDocument:
    d = await s.get(WikiDocument, doc_id)
    if d is None:
        raise NotFound("Document not found")
    return d


async def edit_document(deps: Deps, s: AsyncSession, doc_id: str, content: str, title: str | None, base_version: int | None,
                        actor: str) -> tuple[WikiDocumentVersion, dict[str, Any]]:
    """Saving creates a new immutable draft version (WIKI-005). A stale ``base_version`` returns 409 (WIKI-012)."""
    doc = await get_document(s, doc_id)
    last = await latest_version(s, doc_id)
    if base_version is not None and base_version != last.number:
        raise Conflict("This page changed since you opened it", {"your_base_version": base_version, "latest_version": last.number})
    ver = WikiDocumentVersion(document_id=doc_id, number=last.number + 1, title=title or last.title, content=content,
                              content_hash=sha256(content), author=actor, provenance={"edited_from": last.number})
    s.add(ver)
    await s.flush()
    warnings = await check_content(deps, s, content)
    audit(s, deps, "edit", f"Saved draft version {ver.number} of `{doc.slug}`", wiki_id=doc.wiki_id, document_id=doc_id, version_id=ver.id,
          actor=actor, details={"slug": doc.slug, "from_version": last.number, "secret_warnings": len(warnings["secrets"]),
                                "golden_warning": warnings["golden_answer"]})
    return ver, warnings


async def publish(deps: Deps, s: AsyncSession, doc_id: str, number: int, actor: str, *, queue: bool = True) -> dict[str, Any]:
    """Phase 1 of publishing: mark published and queue indexing (WIKI-007, WIKI-011). The old version stays live until phase 2."""
    doc = await get_document(s, doc_id)
    if doc.status == "archived":
        raise Conflict("Archived pages cannot be published. Restore a version first.")
    ver = (await s.execute(select(WikiDocumentVersion).where(WikiDocumentVersion.document_id == doc_id, WikiDocumentVersion.number == number))).scalar_one_or_none()
    if ver is None:
        raise NotFound("Version not found")
    warnings = await check_content(deps, s, ver.content)
    ver.state = "published"
    audit(s, deps, "publish", f"Version {number} marked published; indexing job queued", wiki_id=doc.wiki_id, document_id=doc_id,
          version_id=ver.id, actor=actor, details={"slug": doc.slug, "secret_warnings": len(warnings["secrets"]), "golden_warning": warnings["golden_answer"]})
    out: dict[str, Any] = {"version_id": ver.id, "warnings": warnings}
    if queue:
        await s.commit()
        out["job_id"], _ = await submit_job(deps, "wiki_index", {"version_id": ver.id}, created_by=actor)
    return out


async def archive(deps: Deps, s: AsyncSession, doc_id: str, actor: str) -> None:
    """Archive: clears the live pointer so the page disappears from search at once (§7.2.1)."""
    doc = await get_document(s, doc_id)
    doc.status, doc.indexed_version_id = "archived", None
    sp = await s.get(WikiSpace, doc.wiki_id)
    assert sp is not None
    sp.wiki_revision += 1
    audit(s, deps, "archive", f"Archived `{doc.slug}`; it is no longer searchable", wiki_id=doc.wiki_id, document_id=doc_id, actor=actor,
          details={"slug": doc.slug})


async def restore_version(deps: Deps, s: AsyncSession, doc_id: str, number: int, actor: str) -> WikiDocumentVersion:
    """Copy an old version into a new draft (WIKI-006). Also un-archives the document (still not live until published)."""
    doc = await get_document(s, doc_id)
    old = (await s.execute(select(WikiDocumentVersion).where(WikiDocumentVersion.document_id == doc_id, WikiDocumentVersion.number == number))).scalar_one_or_none()
    if old is None:
        raise NotFound("Version not found")
    last = await latest_version(s, doc_id)
    ver = WikiDocumentVersion(document_id=doc_id, number=last.number + 1, title=old.title, content=old.content, content_hash=old.content_hash,
                              author=actor, provenance={"restored_from": number})
    s.add(ver)
    doc.status = "active"
    await s.flush()
    audit(s, deps, "restore", f"Restored version {number} of `{doc.slug}` as draft version {ver.number}", wiki_id=doc.wiki_id,
          document_id=doc_id, version_id=ver.id, actor=actor, details={"slug": doc.slug, "from_version": number})
    return ver


async def delete_document(deps: Deps, s: AsyncSession, doc_id: str, actor: str) -> None:
    """Delete only if never published, or archived and unreferenced by runs/snapshots (spec §4.1)."""
    doc = await get_document(s, doc_id)
    published = (await s.execute(select(func.count()).select_from(WikiDocumentVersion).where(
        WikiDocumentVersion.document_id == doc_id, WikiDocumentVersion.state == "published"))).scalar() or 0
    if published:
        if doc.status != "archived":
            raise Conflict("This page was published. Archive it instead of deleting it.")
        refs = (await s.execute(select(func.count()).select_from(QuerySource).where(QuerySource.ref.like(f"wiki://{doc.slug}@%")))).scalar() or 0
        in_snap = any(doc_id == e.get("document_id") for sn in (await s.execute(select(WikiSnapshot))).scalars() for e in sn.entries)
        if refs or in_snap:
            raise Conflict("This page is referenced by query runs or evaluation snapshots. It stays archived.", {"query_sources": refs, "in_snapshot": in_snap})
    versions = list((await s.execute(select(WikiDocumentVersion).where(WikiDocumentVersion.document_id == doc_id))).scalars())
    audit(s, deps, "delete", f"Deleted page `{doc.slug}` and its {len(versions)} versions", wiki_id=doc.wiki_id, document_id=doc_id, actor=actor,
          details={"slug": doc.slug, "versions": len(versions)})
    for v in versions:
        await s.delete(v)
    await s.delete(doc)


async def live_version(s: AsyncSession, doc: WikiDocument) -> WikiDocumentVersion | None:
    """The version currently searchable for this document."""
    return await s.get(WikiDocumentVersion, doc.indexed_version_id) if doc.indexed_version_id else None


async def live_documents(s: AsyncSession, wiki_id: str | None = None) -> list[WikiDocument]:
    """Documents with a live (indexed) version, by slug."""
    q = select(WikiDocument).where(WikiDocument.indexed_version_id.is_not(None), WikiDocument.status == "active").order_by(WikiDocument.slug)
    if wiki_id:
        q = q.where(WikiDocument.wiki_id == wiki_id)
    return list((await s.execute(q)).scalars())


async def links_for(s: AsyncSession, doc: WikiDocument) -> dict[str, list[dict[str, Any]]]:
    """Outgoing links of the live version and backlinks from other live pages. Archived/unknown targets are flagged unresolved."""
    live = {d.id: d for d in await live_documents(s, doc.wiki_id)}
    out: list[dict[str, Any]] = []
    if doc.indexed_version_id:
        for ln in (await s.execute(select(WikiLink).where(WikiLink.from_version_id == doc.indexed_version_id))).scalars():
            target = live.get(ln.to_document_id or "")
            out.append({"slug": ln.to_slug, "label": ln.label or ln.to_slug, "resolved": target is not None,
                        "title": target.title if target else None})
    back: list[dict[str, Any]] = []
    for ln in (await s.execute(select(WikiLink).where(WikiLink.to_document_id == doc.id))).scalars():
        src = live.get(ln.from_document_id)
        if src is not None and src.indexed_version_id == ln.from_version_id:
            back.append({"slug": src.slug, "title": src.title})
    return {"links": out, "backlinks": back}


async def index_page(s: AsyncSession, wiki_id: str) -> str:
    """Generated index page: live pages by type with a one-line summary. Built from the database, not embedded."""
    groups: dict[str, list[WikiDocument]] = {}
    for d in await live_documents(s, wiki_id):
        groups.setdefault(d.doc_type, []).append(d)
    lines = ["# Wiki index", ""]
    for t in ["overview", "component", "concept", "how-to", "decision"]:
        if t in groups:
            lines += [f"## {t.title()}s", *(f"- [[{d.slug}|{d.title}]] — {d.summary}" for d in groups[t]), ""]
    return "\n".join(lines)


def diff_versions(a: WikiDocumentVersion, b: WikiDocumentVersion) -> str:
    """Unified diff between two versions."""
    return "".join(difflib.unified_diff(a.content.splitlines(True), b.content.splitlines(True), f"v{a.number}", f"v{b.number}"))
