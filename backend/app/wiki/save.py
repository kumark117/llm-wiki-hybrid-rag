"""Save to Wiki (D-save): an answer becomes a DRAFT page carrying its citations and run_id. Never automatic."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.container import Deps
from app.db.models import QueryRun, QuerySource
from app.domain.errors import Conflict, Forbidden, NotFound
from app.wiki import service as svc
from app.wiki.audit import audit
from app.wiki.links import slugify


async def save_answer(deps: Deps, s: AsyncSession, run_id: str, user_id: str, role: str, actor: str) -> dict[str, str]:
    """Create a draft page from a stored answer. The draft needs an administrator's approval to become searchable."""
    run = await s.get(QueryRun, run_id)
    if run is None:
        raise NotFound("Run not found")
    if run.user_id != user_id and role != "admin":
        raise Forbidden("Not your run")
    if run.status not in ("ok", "partial") or not run.answer:
        raise Conflict("Only completed answers can be saved")
    sp = await svc.get_space(s)
    srcs = (await s.execute(select(QuerySource).where(QuerySource.run_id == run_id, QuerySource.cited.is_(True)).order_by(QuerySource.position))).scalars().all()
    cites = "\n".join(f"- `{x.ref.removeprefix('repo://').replace('#L', '#L', 1)}`" if x.source_type == "repository" else f"- {x.ref}" for x in srcs) or "- (none)"
    title = (run.standalone_question or run.question)[:80]
    content = f"# {title}\n\n## Summary\n{run.answer.split(chr(10))[0][:200]}\n\n## How it works\n{run.answer}\n\n## Where it lives\n{cites}\n\n## Related pages\nNone yet.\n\n## Open questions\nSaved from run `{run_id}`; check before publishing.\n"
    slug = f"{slugify(title)[:40]}-{run_id[:6]}"
    doc, ver = await svc._new_document(deps, s, sp, slug, title, content, "concept", "saved", actor, {"saved_from_run": run_id})
    audit(s, deps, "save_to_wiki", f"Saved the answer of run `{run_id[:8]}` as draft page `{slug}`", wiki_id=sp.id, document_id=doc.id, version_id=ver.id, actor=actor,
          run_id=run_id, details={"slug": slug, "citations": len(srcs)})
    return {"document_id": doc.id, "slug": slug, "state": "draft"}
