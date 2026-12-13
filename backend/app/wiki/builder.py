"""Wiki builder (§7.2.2): plan -> check plan -> write one call per page -> verify (no model) -> review queue -> approve."""
from __future__ import annotations

import json
import re
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.container import Deps
from app.context.promptstore import load_prompt
from app.db.models import (
    ChunkRow,
    PageSource,
    Repository,
    SourceFile,
    WikiBuildRun,
    WikiDocument,
    WikiDocumentVersion,
    WikiSpace,
)
from app.domain.errors import Conflict, NotFound, ValidationFailed
from app.domain.models import ChatRequest
from app.domain.pricing import cost_usd, estimate_usd
from app.domain.text import sha256
from app.ingestion.golden import load_guard
from app.ingestion.secrets import scan_text
from app.jobs.registry import handler
from app.jobs.runner import JobContext
from app.jobs.service import submit_job
from app.wiki import service as svc
from app.wiki.audit import audit, audit_separate
from app.wiki.links import SLUG_RE, parse_links
from app.wiki.summary import extract_summary

REQUIRED_SECTIONS = ["summary", "how it works", "where it lives", "related pages", "open questions"]
PAGE_TYPES = {"overview", "component", "concept", "how-to", "decision"}
CITE = re.compile(r"([\w./\-]+)#L(\d+)-L?(\d+)")
OUTPUT_TOKENS_PER_PAGE = 1500


def system_prompt(task: str) -> str:
    """System prompt for a Wiki call: the task line plus the versioned rulebook.

    CONTEXT-ENG: CE-21 (one versioned rulebook in every plan, write and lint call)
    Enters the window : the rulebook text, identically for plan, write and lint
    Kept out          : anything about golden data
    Why               : pages drift in structure, naming, citing and linking without one shared rulebook
    Fails how         : a call built without it -> test_rulebook_in_every_request fails
    Evidence          : tests/test_m12b_builder.py
    Settings          : prompt file context/prompts/wiki-rulebook.md
    """
    rb = load_prompt("wiki-rulebook")
    return f"{task}\n\n{rb.body}"


def rulebook_version() -> str:
    return str(load_prompt("wiki-rulebook").version)


async def _repo_material(s: AsyncSession, repository_id: str) -> tuple[str, dict[str, list[ChunkRow]], dict[str, str]]:
    repo = await s.get(Repository, repository_id)
    if repo is None:
        raise NotFound("Repository not found")
    if not repo.active_index_version_id:
        raise ValidationFailed("Index the repository first: the Wiki builder needs an active repository index")
    vid = repo.active_index_version_id
    by_path: dict[str, list[ChunkRow]] = {}
    for c in (await s.execute(select(ChunkRow).where(ChunkRow.index_version_id == vid).order_by(ChunkRow.path, ChunkRow.line_start))).scalars():
        by_path.setdefault(c.path, []).append(c)
    hashes = {f.path: f.content_hash for f in (await s.execute(select(SourceFile).where(SourceFile.index_version_id == vid, SourceFile.status == "ok"))).scalars()}
    return vid, by_path, hashes


async def plan_build(deps: Deps, s: AsyncSession, repository_id: str, actor: str, *, kind: str = "build", only_paths: list[str] | None = None) -> WikiBuildRun:
    """Ask the model for a page plan from the file tree and symbol outlines, then store it with a cost estimate."""
    cfg = deps.config
    sp = await svc.get_space(s)
    _, by_path, _ = await _repo_material(s, repository_id)
    paths = [p for p in by_path if not only_paths or p in only_paths]
    outline = "\n".join(f"{p}: " + ", ".join(c.title for c in by_path[p][:8]) for p in paths)
    existing = [d.slug for d in (await s.execute(select(WikiDocument).where(WikiDocument.wiki_id == sp.id))).scalars()]
    req = ChatRequest(purpose="plan", model=cfg.answer_model, system=system_prompt("Plan the Wiki pages for this repository. Reply with a JSON list of "
                      f"{{slug,title,type,purpose,sources,links}}. At most {cfg.wiki_max_pages} pages."),
                      question=f"<files>\n{outline}\n</files>\nExisting pages: {', '.join(existing)}", max_tokens=cfg.answer_max_tokens,
                      effort=cfg.effort, meta={"files": paths, "cap": cfg.wiki_max_pages})
    resp = await deps.chat.complete(req)
    try:
        raw = json.loads(resp.text)
        assert isinstance(raw, list)
    except (ValueError, AssertionError) as exc:
        raise ValidationFailed("The model did not return a usable plan; try again") from exc
    plan = _clean_plan(raw, set(by_path), cfg.wiki_max_pages)
    build = WikiBuildRun(wiki_id=sp.id, status="planned", plan=plan, rulebook_version=rulebook_version(), kind=kind,
                         estimate=_estimate(deps, plan, by_path), results={"plan_usage": resp.usage.model_dump(), "repository_id": repository_id})
    s.add(build)
    await s.flush()
    audit(s, deps, "plan", f"Planned {len(plan)} pages (cap {cfg.wiki_max_pages})", wiki_id=sp.id, build_id=build.id, actor=actor, model=resp.model,
          input_tokens=resp.usage.input_tokens, output_tokens=resp.usage.output_tokens,
          details={"pages": [p["slug"] for p in plan][:50], "estimate_usd": build.estimate["usd"], "rulebook_version": rulebook_version()})
    return build


def _clean_plan(raw: list[Any], known_paths: set[str], cap: int) -> list[dict[str, Any]]:
    """Validate the model's plan: unique valid slugs, known types and source files, honour the page cap."""
    out, seen = [], set()
    for p in raw:
        if not isinstance(p, dict) or not SLUG_RE.match(str(p.get("slug", ""))) or p["slug"] in seen:
            continue
        seen.add(p["slug"])
        out.append({"slug": p["slug"], "title": str(p.get("title") or p["slug"]), "type": p.get("type") if p.get("type") in PAGE_TYPES else "concept",
                    "purpose": str(p.get("purpose", "")), "sources": [x for x in p.get("sources", []) if x in known_paths],
                    "links": [x for x in p.get("links", []) if isinstance(x, str)]})
        if len(out) >= cap:
            break
    return out


def _estimate(deps: Deps, plan: list[dict[str, Any]], by_path: dict[str, list[ChunkRow]]) -> dict[str, Any]:
    cap = deps.config.wiki_source_tokens
    inp = sum(min(cap, sum(c.tokens for p in pg["sources"] for c in by_path.get(p, []))) + 600 for pg in plan)
    out = OUTPUT_TOKENS_PER_PAGE * len(plan)
    return {"pages": len(plan), "input_tokens": inp, "output_tokens": out, "usd": round(estimate_usd(deps.config.answer_model, inp, out), 4),
            "model": deps.config.answer_model, "note": "list-price estimate; thinking tokens bill as output, so real cost can be higher"}


async def update_plan(deps: Deps, s: AsyncSession, build_id: str, plan: list[dict[str, Any]]) -> WikiBuildRun:
    """Administrator renames, drops or adds pages before the larger spend."""
    b = await get_build(s, build_id)
    if b.status != "planned":
        raise Conflict("The plan was already approved")
    repo_id = b.results["repository_id"]
    _, by_path, _ = await _repo_material(s, repo_id)
    b.plan = _clean_plan(plan, set(by_path), deps.config.wiki_max_pages)
    b.estimate = _estimate(deps, b.plan, by_path)
    return b


async def get_build(s: AsyncSession, build_id: str) -> WikiBuildRun:
    b = await s.get(WikiBuildRun, build_id)
    if b is None:
        raise NotFound("Build not found")
    return b


async def approve_plan(deps: Deps, s: AsyncSession, build_id: str, actor: str) -> str:
    """Approve the plan and queue the writing job."""
    b = await get_build(s, build_id)
    if b.status != "planned":
        raise Conflict("The plan was already approved")
    b.status = "plan_approved"
    audit(s, deps, "approve_plan", f"Plan approved with {len(b.plan)} pages; estimated cost US${b.estimate['usd']}", wiki_id=b.wiki_id, build_id=build_id,
          actor=actor, details={"pages": len(b.plan), "estimate_usd": b.estimate["usd"]})
    await s.commit()
    jid, _ = await submit_job(deps, "wiki_write", {"build_id": build_id}, created_by=actor)
    return jid


def gather_sources(plan_page: dict[str, Any], by_path: dict[str, list[ChunkRow]], budget: int) -> list[dict[str, Any]]:
    """Choose the source files for one page, in plan order, within the token budget.

    CONTEXT-ENG: CE-17 (budgeted, recorded source selection per page-writing call)
    Enters the window : whole chunks of the page's planned source files, up to the budget
    Kept out          : chunks past the budget (recorded as truncated), files the plan did not name
    Why               : pages written from the wrong or too much material are wrong or expensive
    Fails how         : a needed file is cut -> check provenance.sources[].truncated on the draft
    Evidence          : tests/test_m12b_builder.py::test_source_budget_is_respected_and_recorded
    Settings          : wiki_source_tokens
    """
    used, out = 0, []
    for path in plan_page["sources"]:
        chunks, kept, trunc = by_path.get(path, []), [], False
        for c in chunks:
            if used + c.tokens > budget:
                trunc = True
                break
            kept.append(c)
            used += c.tokens
        if kept:
            out.append({"path": path, "text": "\n".join(c.text for c in kept), "lines": kept[-1].line_end, "tokens": sum(c.tokens for c in kept),
                        "truncated": trunc})
    return out


def verify_page(content: str, sources: list[dict[str, Any]], planned: set[str], existing: set[str], golden_hit: bool) -> dict[str, Any]:
    """No-model verification: sections, citations to supplied files and real lines, links, secrets, golden answers."""
    problems: list[str] = []
    heads = {m.group(1).strip().lower() for m in re.finditer(r"(?m)^#{2,3}\s+(.+)$", content)}
    for sec in REQUIRED_SECTIONS:
        if sec not in heads:
            problems.append(f"missing section: {sec}")
    sup = {s["path"]: s["lines"] for s in sources}
    cites = CITE.findall(content)
    if not cites:
        problems.append("no citations")
    for path, a, b in cites:
        if path not in sup:
            problems.append(f"citation to a file that was not supplied: {path}")
        elif int(a) < 1 or int(b) < int(a) or int(b) > sup[path]:
            problems.append(f"citation to lines that do not exist: {path}#L{a}-L{b}")
    for sec in ("how it works", "where it lives"):
        m = re.search(rf"(?ims)^#{{2,3}}\s+{sec}\s*\n(.*?)(?=^#{{2,3}}\s|\Z)", content)
        if m and not CITE.search(m.group(1)):
            problems.append(f"section without a citation: {sec}")
    for ln in parse_links(content):
        if ln.slug not in planned and ln.slug not in existing:
            problems.append(f"link to an unknown page: {ln.slug}")
    if scan_text(content):
        problems.append("possible secret in page text")
    if golden_hit:
        problems.append("contains a golden reference answer")
    return {"ok": not problems, "problems": problems, "citations": len(cites)}


@handler("wiki_write")
async def write_handler(deps: Deps, ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    """Job: write every planned page (one call each). One failed page never stops the rest (T-WIKI-04)."""
    cfg = deps.config
    build_id = payload["build_id"]
    async with deps.sessions() as s:
        b = await get_build(s, build_id)
        b.status = "writing"
        plan, wiki_id, repo_id = list(b.plan), b.wiki_id, b.results["repository_id"]
        _, by_path, hashes = await _repo_material(s, repo_id)
        guard = await load_guard(s, deps.settings.golden_dir)
        existing = {d.slug: d.id for d in (await s.execute(select(WikiDocument).where(WikiDocument.wiki_id == wiki_id))).scalars()}
        await s.commit()
    planned = {p["slug"] for p in plan}
    results: dict[str, Any] = {}
    total = {"input": 0, "output": 0, "usd": 0.0}
    for i, pg in enumerate(plan):
        await ctx.check_cancel()
        await ctx.progress(i / max(1, len(plan)), "write", f"Writing {pg['slug']} ({i + 1}/{len(plan)})")
        sources = gather_sources(pg, by_path, cfg.wiki_source_tokens)
        try:
            src_text = "\n".join(f'<source path="{x["path"]}" lines="1-{x["lines"]}">\n{x["text"]}\n</source>' for x in sources)
            req = ChatRequest(purpose="write_page", model=cfg.answer_model,
                              system=system_prompt(f"Write the Wiki page `{pg['slug']}` ({pg['type']}): {pg['purpose']}. Reply with Markdown only."),
                              question=f"Planned pages: {', '.join(sorted(planned))}\n{src_text}", max_tokens=cfg.answer_max_tokens, effort=cfg.effort,
                              meta={"slug": pg["slug"], "title": pg["title"], "type": pg["type"], "purpose": pg["purpose"], "links": pg["links"],
                                    "planned": sorted(planned), "sources": sources})
            resp = await deps.chat.complete(req)
            content = resp.text.strip() + "\n"
            ver_report = verify_page(content, sources, planned, set(existing), guard.contains_golden(content))
            usd = cost_usd(resp.model, resp.usage)
            total["input"] += resp.usage.input_tokens
            total["output"] += resp.usage.output_tokens
            total["usd"] += usd
            async with deps.sessions() as s:
                sp = await s.get(WikiSpace, wiki_id)
                assert sp is not None
                prov = {"generated": True, "build_id": build_id, "rulebook_version": rulebook_version(), "model": resp.model,
                        "sources": [{"path": x["path"], "tokens": x["tokens"], "truncated": x["truncated"]} for x in sources]}
                if pg["slug"] in existing:
                    doc = await svc.get_document(s, existing[pg["slug"]])
                    last = await svc.latest_version(s, doc.id)
                    ver = WikiDocumentVersion(document_id=doc.id, number=last.number + 1, title=pg["title"], content=content, content_hash=sha256(content),
                                              author="model", provenance=prov, build_id=build_id, verification=ver_report, rulebook_version=rulebook_version())
                    s.add(ver)
                else:
                    doc, ver = await svc._new_document(deps, s, sp, pg["slug"], pg["title"], content, pg["type"], "generated", "model", prov, build_id)
                    ver.verification, ver.rulebook_version = ver_report, rulebook_version()
                    doc.summary = extract_summary(content)
                await s.flush()
                for x in sources:
                    s.add(PageSource(version_id=ver.id, path=x["path"], content_hash=hashes.get(x["path"], "")))
                audit(s, deps, "write_page", f"Wrote draft `{pg['slug']}` from {len(sources)} source files", wiki_id=wiki_id, document_id=doc.id,
                      version_id=ver.id, build_id=build_id, job_id=ctx.job_id, actor="model", process="worker", model=resp.model,
                      input_tokens=resp.usage.input_tokens, output_tokens=resp.usage.output_tokens,
                      details={"slug": pg["slug"], "sources": [x["path"] for x in sources][:20], "source_tokens": sum(x["tokens"] for x in sources)})
                audit(s, deps, "verify", f"Checked `{pg['slug']}`: " + ("all checks passed" if ver_report["ok"] else f"{len(ver_report['problems'])} problems"),
                      wiki_id=wiki_id, document_id=doc.id, version_id=ver.id, build_id=build_id, job_id=ctx.job_id, process="worker",
                      status="ok" if ver_report["ok"] else "failed", details={"problems": ver_report["problems"][:10]})
                await s.commit()
                results[pg["slug"]] = {"status": "draft", "version_id": ver.id, "verified": ver_report["ok"], "usd": round(usd, 5)}
        except Exception as exc:  # noqa: BLE001 - one failed page must not stop the rest
            results[pg["slug"]] = {"status": "failed", "error": type(exc).__name__}
            await audit_separate(deps, "write_page", f"Could not write `{pg['slug']}`: {type(exc).__name__}", wiki_id=wiki_id, build_id=build_id,
                                 job_id=ctx.job_id, process="worker", actor="model", status="failed", details={"slug": pg["slug"]})
    async with deps.sessions() as s:
        b = await get_build(s, build_id)
        b.status, b.results = "review", {**b.results, "pages": results, "usage": total}
        await s.commit()
    failed = sum(1 for r in results.values() if r["status"] == "failed")
    return {"status": "partially_succeeded" if failed else "succeeded", "pages": len(results), "failed": failed, "usd": round(total["usd"], 4)}


async def build_view(s: AsyncSession, build_id: str) -> dict[str, Any]:
    """The review queue: drafts with their sources and verification beside them."""
    b = await get_build(s, build_id)
    drafts = []
    for v in (await s.execute(select(WikiDocumentVersion).where(WikiDocumentVersion.build_id == build_id).order_by(WikiDocumentVersion.created_at))).scalars():
        d = await s.get(WikiDocument, v.document_id)
        assert d is not None
        srcs = (await s.execute(select(PageSource).where(PageSource.version_id == v.id))).scalars()
        drafts.append({"version_id": v.id, "document_id": d.id, "slug": d.slug, "title": v.title, "number": v.number, "state": v.state, "content": v.content,
                       "verification": v.verification, "sources": [x.path for x in srcs], "provenance": v.provenance})
    return {"id": b.id, "status": b.status, "plan": b.plan, "estimate": b.estimate, "results": b.results, "rulebook_version": b.rulebook_version,
            "kind": b.kind, "drafts": drafts}


async def approve_drafts(deps: Deps, s: AsyncSession, version_ids: list[str] | None, build_id: str | None, actor: str) -> list[str]:
    """Approve one, several or the whole batch: each becomes a published version and is queued for indexing."""
    q = select(WikiDocumentVersion).where(WikiDocumentVersion.state == "draft")
    q = q.where(WikiDocumentVersion.build_id == build_id) if build_id else q.where(WikiDocumentVersion.id.in_(version_ids or []))
    vs = list((await s.execute(q)).scalars())
    if not vs:
        raise NotFound("No matching drafts")
    jobs = []
    for v in vs:
        d = await svc.get_document(s, v.document_id)
        audit(s, deps, "approve", f"Approved draft `{d.slug}` version {v.number}", wiki_id=d.wiki_id, document_id=d.id, version_id=v.id, actor=actor,
              build_id=v.build_id, details={"verified": bool(v.verification.get("ok", True))})
        r = await svc.publish(deps, s, d.id, v.number, actor, queue=False)
        jobs.append(r["version_id"])
    await s.commit()
    for vid in jobs:
        await submit_job(deps, "wiki_index", {"version_id": vid}, created_by=actor)
    return jobs


async def reject_drafts(deps: Deps, s: AsyncSession, version_ids: list[str], actor: str) -> int:
    """Reject drafts: they stay in history as ``rejected`` and never become searchable."""
    n = 0
    for v in (await s.execute(select(WikiDocumentVersion).where(WikiDocumentVersion.id.in_(version_ids), WikiDocumentVersion.state == "draft"))).scalars():
        v.state = "rejected"
        d = await svc.get_document(s, v.document_id)
        audit(s, deps, "reject", f"Rejected draft `{d.slug}` version {v.number}", wiki_id=d.wiki_id, document_id=d.id, version_id=v.id, actor=actor)
        n += 1
    return n


async def count_builds(s: AsyncSession) -> int:
    return (await s.execute(select(func.count()).select_from(WikiBuildRun))).scalar() or 0
