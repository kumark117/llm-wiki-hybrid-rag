"""Golden datasets and the EVAL-014 comparison (admin). User evaluation arrives in M2.2."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import select

from app.api.deps import AdminUser, Db, DepsDep
from app.db.models import EvaluationItemResult, EvaluationRun, GoldenDataset, GoldenDatasetVersion
from app.domain.errors import NotFound
from app.evaluation import comparison, golden

router = APIRouter(prefix="/evaluations", tags=["evaluation"])


class DatasetIn(BaseModel):
    name: str


class ComparisonIn(BaseModel):
    dataset_version_id: str
    confirm: bool = False
    snapshot_id: str | None = None
    cfg_overrides: dict[str, Any] = {}


class BaselineIn(BaseModel):
    reason: str


@router.post("/golden-datasets", status_code=201)
async def create_dataset(body: DatasetIn, s: Db, _: AdminUser) -> dict[str, str]:
    d = await golden.create_dataset(s, body.name)
    return {"id": d.id, "name": d.name}


@router.get("/golden-datasets")
async def list_datasets(s: Db, _: AdminUser) -> list[dict[str, Any]]:
    out = []
    for d in (await s.execute(select(GoldenDataset).order_by(GoldenDataset.name))).scalars():
        vs = (await s.execute(select(GoldenDatasetVersion).where(GoldenDatasetVersion.dataset_id == d.id).order_by(GoldenDatasetVersion.number))).scalars()
        out.append({"id": d.id, "name": d.name, "versions": [{"id": v.id, "number": v.number, "frozen": v.frozen, "used": v.used} for v in vs]})
    return out


@router.post("/golden-datasets/{dataset_id}/import", status_code=201)
async def import_records(dataset_id: str, request: Request, s: Db, _: AdminUser) -> dict[str, Any]:
    """Body is the raw JSONL text. Any error rejects the whole file with line numbers."""
    text = (await request.body()).decode("utf-8", errors="replace")
    v = await golden.import_jsonl(s, dataset_id, text)
    val = golden.validate_jsonl(text)
    return {"version_id": v.id, "number": v.number, "records": len(val.records), "warnings": val.warnings}


@router.post("/golden-datasets/validate")
async def validate(request: Request, _: AdminUser) -> dict[str, Any]:
    val = golden.validate_jsonl((await request.body()).decode("utf-8", errors="replace"))
    return {"ok": val.ok, "errors": val.errors, "warnings": val.warnings, "records": len(val.records)}


@router.get("/golden-dataset-versions/{version_id}/export")
async def export_version(version_id: str, s: Db, _: AdminUser) -> dict[str, str]:
    return {"jsonl": golden.export_jsonl(await golden.items_of(s, version_id, active_only=False))}


@router.post("/golden-dataset-versions/{version_id}/freeze")
async def freeze_version(version_id: str, s: Db, _: AdminUser) -> dict[str, Any]:
    v = await golden.freeze(s, version_id)
    return {"id": v.id, "frozen": True}


@router.post("/comparisons")
async def start_comparison(body: ComparisonIn, s: Db, deps: DepsDep, user: AdminUser) -> dict[str, Any]:
    """Without ``confirm`` this only returns the cost estimate (nothing is spent); with it the job is queued."""
    return await comparison.start_comparison(deps, s, body.dataset_version_id, confirm=body.confirm, cfg_overrides=body.cfg_overrides,
                                             snapshot_id=body.snapshot_id, user=user.id)


@router.get("/comparisons/{pair_id}")
async def comparison_report(pair_id: str, s: Db, _: AdminUser) -> dict[str, Any]:
    return await comparison.report(s, pair_id)


@router.get("/runs")
async def list_runs(s: Db, _: AdminUser, limit: int = 50) -> list[dict[str, Any]]:
    q = select(EvaluationRun).order_by(EvaluationRun.created_at.desc()).limit(min(limit, 200))
    return [{"id": r.id, "kind": r.kind, "mode": r.mode, "pair_id": r.pair_id, "status": r.status, "baseline": r.is_baseline, "aggregate": r.aggregate,
             "created_at": r.created_at.isoformat()} for r in (await s.execute(q)).scalars()]


@router.get("/runs/{run_id}/items")
async def run_items(run_id: str, s: Db, _: AdminUser) -> list[dict[str, Any]]:
    """Per-sample drill-down."""
    rows = (await s.execute(select(EvaluationItemResult).where(EvaluationItemResult.run_id == run_id).order_by(EvaluationItemResult.record_id))).scalars()
    return [{"record_id": r.record_id, "answer": r.answer, "abstained": r.abstained, "degraded": r.degraded, "metrics": r.metrics, "retrieval": r.retrieval,
             "sources": r.corpus_labels.get("sources", [])} for r in rows]


@router.post("/runs/{run_id}/baseline")
async def promote_baseline(run_id: str, body: BaselineIn, s: Db, user: AdminUser) -> dict[str, Any]:
    """Promote a run to baseline deliberately, with a reason (never automatic)."""
    r = await s.get(EvaluationRun, run_id)
    if r is None:
        raise NotFound("Run not found")
    r.is_baseline = True
    r.config = {**r.config, "baseline_reason": body.reason, "baseline_by": user.username}
    return {"id": r.id, "baseline": True}


# -- dataset editor (M2.2) -------------------------------------------------------------------------------------------
@router.get("/golden-dataset-versions/{version_id}/items")
async def list_items(version_id: str, s: Db, _: AdminUser) -> list[dict[str, Any]]:
    return [{"id": i.record_id, "question": i.question, "reference_answer": i.reference_answer, "reference_sources": i.reference_sources, "category": i.category,
             "tags": i.tags, "active": i.active} for i in await golden.items_of(s, version_id, active_only=False)]


@router.put("/golden-dataset-versions/{version_id}/items")
async def put_item(version_id: str, body: golden.GoldenRecord, s: Db, _: AdminUser) -> dict[str, str]:
    """Add or replace a record in an unfrozen version."""
    await golden.edit_item(s, version_id, body)
    return {"id": body.id}


@router.delete("/golden-dataset-versions/{version_id}/items/{record_id}")
async def deactivate(version_id: str, record_id: str, s: Db, _: AdminUser) -> dict[str, str]:
    await golden.deactivate_item(s, version_id, record_id)
    return {"status": "deactivated"}


@router.post("/golden-dataset-versions/{version_id}/copy", status_code=201)
async def copy_version(version_id: str, s: Db, _: AdminUser) -> dict[str, Any]:
    v = await golden.copy_version(s, version_id)
    return {"version_id": v.id, "number": v.number}
