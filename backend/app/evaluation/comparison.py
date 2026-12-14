"""EVAL-014: run one golden dataset version in vector_only and hybrid with everything else equal, then report paired differences."""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.container import Deps
from app.db.models import (
    EvaluationItemResult,
    EvaluationRun,
    GoldenDatasetVersion,
    QuerySource,
    WikiDocument,
    WikiSnapshot,
    WikiSpace,
)
from app.domain.errors import Conflict, NotFound, ValidationFailed
from app.domain.pricing import estimate_usd
from app.evaluation import golden as gold
from app.evaluation import metrics as M
from app.jobs.registry import handler
from app.jobs.runner import JobContext
from app.rag.engine import run_query
from app.rag.state import QueryOptions
from app.retrieval.common import resolve_context

log = logging.getLogger("app.evaluation")
METRICS = ["faithfulness", "answer_relevancy", "context_precision", "context_recall", "answer_correctness"]
MODES = ("vector_only", "hybrid")
DEGRADED_RETRIES = 2


def estimate_cost(deps: Deps, n_records: int, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """Rough cost estimate shown before launch. Not measured: record the real cost on the first run."""
    c = deps.config.model_copy(update=overrides or {})
    answers = estimate_usd(c.answer_model, c.evidence_tokens + 1500, 1200) * n_records * 2
    judge = estimate_usd(c.judge_model, 3500, 300) * len(c.eval_metrics) * n_records * 2
    return {"records": n_records, "answer_calls": n_records * 2, "judge_calls": len(c.eval_metrics) * n_records * 2, "metrics": c.eval_metrics,
            "usd_answers": round(answers, 2), "usd_judge": round(judge, 2), "usd_total": round(answers + judge, 2), "measured": False,
            "note": "list-price estimate, not measured; thinking tokens bill as output so real cost can be higher"}


async def make_snapshot(s: AsyncSession, deps: Deps) -> WikiSnapshot:
    """Record the (document, indexed version) list of the live Wiki. Both modes retrieve only these versions."""
    sp = (await s.execute(select(WikiSpace))).scalars().first()
    qctx = await resolve_context(deps, s)
    snap = WikiSnapshot(wiki_id=sp.id if sp else "", entries=[{"document_id": d.document_id, "slug": d.slug, "version_id": d.version_id}
                                                              for d in qctx.live.values()])
    s.add(snap)
    await s.flush()
    return snap


def _check_metrics(overrides: dict[str, Any] | None) -> None:
    """A metric list must be known names and keep the two the verdict is built on."""
    ms = (overrides or {}).get("eval_metrics")
    if ms is None:
        return
    if not set(ms) <= set(METRICS) or not {"faithfulness", "context_recall"} <= set(ms):
        raise ValidationFailed("eval_metrics must be known metric names and include faithfulness and context_recall", {"known": METRICS})


async def start_comparison(deps: Deps, s: AsyncSession, dataset_version_id: str, *, confirm: bool, cfg_overrides: dict[str, Any] | None = None,
                           snapshot_id: str | None = None, user: str = "") -> dict[str, Any]:
    """Validate, show the cost estimate, and (only when confirmed) freeze the dataset and queue the job."""
    from app.jobs.service import submit_job  # noqa: PLC0415

    v = await s.get(GoldenDatasetVersion, dataset_version_id)
    if v is None:
        raise NotFound("Dataset version not found")
    items = await gold.items_of(s, dataset_version_id)
    if not items:
        raise ValidationFailed("The dataset version has no active records")
    _check_metrics(cfg_overrides)
    est = estimate_cost(deps, len(items), cfg_overrides)
    with_refs = sum(1 for i in items if i.reference_answer.strip())
    if not confirm:
        return {"needs_confirmation": True, "estimate": est, "records_with_reference": with_refs}
    qctx = await resolve_context(deps, s)
    if qctx.index_version_id is None:
        raise ValidationFailed("No active repository index to evaluate against")
    snap = await s.get(WikiSnapshot, snapshot_id) if snapshot_id else await make_snapshot(s, deps)
    if snap is None:
        raise NotFound("Snapshot not found")
    await gold.freeze(s, dataset_version_id, used=True)
    await s.commit()
    jid, _ = await submit_job(deps, "comparison", {"dataset_version_id": dataset_version_id, "snapshot_id": snap.id, "index_version_id": qctx.index_version_id,
                                                   "cfg_overrides": cfg_overrides or {}}, created_by=user)
    return {"needs_confirmation": False, "job_id": jid, "estimate": est, "snapshot_id": snap.id}


@handler("comparison")
async def comparison_handler(deps: Deps, ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    """Job: run both modes over every record, score, and store the two runs."""
    cfg = deps.config.model_copy(update=payload.get("cfg_overrides") or {})
    cfg.cache_enabled = False  # caching is always bypassed during evaluation
    async with deps.sessions() as s:
        items = await gold.items_of(s, payload["dataset_version_id"])
        snap = await s.get(WikiSnapshot, payload["snapshot_id"])
        assert snap is not None
        entries = list(snap.entries)
        pair = EvaluationRun(kind="comparison", dataset_version_id=payload["dataset_version_id"], mode="pair", status="running",
                             config={"fingerprint": cfg.fingerprint()})
        s.add(pair)
        await s.flush()
        runs = {}
        base_config = {**cfg.model_dump(), "snapshot_id": snap.id, "index_version_id": payload["index_version_id"], "evaluator": deps.evaluator.name,
                       "evaluator_version": deps.evaluator.version, "metrics": cfg.eval_metrics, "dataset_version_id": payload["dataset_version_id"]}
        for mode in MODES:
            r = EvaluationRun(kind="comparison", dataset_version_id=payload["dataset_version_id"], mode=mode, pair_id=pair.id, config=base_config,
                              snapshot_id=snap.id, index_version_id=payload["index_version_id"], status="running")
            s.add(r)
            await s.flush()
            runs[mode] = r.id
        await s.commit()
    total = len(items) * 2
    done = 0
    for it in items:
        for mode in MODES:
            await ctx.check_cancel()
            await ctx.progress(done / total, "evaluate", f"{it.record_id} ({mode})")
            await _evaluate_item(deps, cfg, runs[mode], mode, it, entries, payload["index_version_id"])
            done += 1
    async with deps.sessions() as s:
        for mode in MODES:
            run = await s.get(EvaluationRun, runs[mode])
            assert run is not None
            run.status = "done"
            run.aggregate = await _aggregate(s, run.id)
        pr = await s.get(EvaluationRun, pair.id)
        assert pr is not None
        pr.status, pr.config = "done", {**pr.config, "runs": runs}
        await s.commit()
    return {"pair_id": pair.id, "runs": runs, "records": len(items)}


async def _evaluate_item(deps: Deps, cfg: Any, run_id: str, mode: str, it: Any, snapshot: list[dict[str, str]], index_version_id: str) -> None:
    opts = QueryOptions(mode=mode, snapshot=snapshot, index_version_id=index_version_id, use_cache=False, cfg=cfg)
    degraded, res, attempts = True, {}, 0
    while degraded and attempts <= DEGRADED_RETRIES:
        attempts += 1
        try:
            res = await run_query(deps, "evaluation", it.question, opts)
        except Exception as exc:  # noqa: BLE001 - recorded as degraded, retried
            res = {"status": "failed", "error": type(exc).__name__, "run_id": None}
        degraded = res.get("status") in ("partial", "failed") or any("fallback" in w or "failed" in w.lower() for w in res.get("warnings", []))  # a provider outage is not an abstention
    abstained = res.get("status") == "abstained"
    ranked = res.get("ranked", [])
    async with deps.sessions() as s:
        ctxs = [x.text for x in (await s.execute(select(QuerySource).where(QuerySource.run_id == res["run_id"]))).scalars()] if res.get("run_id") else []
        origins = {d.slug: d.origin for d in (await s.execute(select(WikiDocument))).scalars()}
    sources = [{"ref": x["ref"], "source_type": x["source_type"], "origin": origins.get(x.get("wiki_slug") or "", "") if x["source_type"] == "wiki" else "repository",
                "via": x["via"]} for x in res.get("sources", [])]
    scores: dict[str, Any] = {}
    if not degraded:
        scores = await deps.evaluator.score({"question": it.question, "answer": res.get("answer", ""), "contexts": ctxs, "reference": it.reference_answer}, cfg.eval_metrics)
    ret = M.retrieval_metrics([r for r in ranked if not r["decision"].startswith("dup_of")], it.reference_sources)
    ret_budget = M.retrieval_metrics([r for r in ranked if r["decision"] == "included"], it.reference_sources)
    async with deps.sessions() as s:
        s.add(EvaluationItemResult(run_id=run_id, record_id=it.record_id, query_run_id=res.get("run_id"), answer=res.get("answer", ""), abstained=abstained,
                                   degraded=degraded, metrics=scores, retrieval={"before_budget": ret, "after_budget": ret_budget, "attempts": attempts,
                                                                                  "warnings": res.get("warnings", [])},
                                   corpus_labels={"sources": sources}))
        await s.commit()


async def _aggregate(s: AsyncSession, run_id: str) -> dict[str, Any]:
    rows = list((await s.execute(select(EvaluationItemResult).where(EvaluationItemResult.run_id == run_id))).scalars())
    out: dict[str, Any] = {"records": len(rows), "abstained": sum(r.abstained for r in rows), "degraded": sum(r.degraded for r in rows)}
    run_row = await s.get(EvaluationRun, run_id)
    for m in (run_row.config.get("metrics") if run_row else None) or METRICS:
        vals = [r.metrics[m] for r in rows if not r.degraded and r.metrics.get(m) is not None]
        out[m] = {"mean": sum(vals) / len(vals) if vals else None, "n": len(vals)}
    for m in ("recall_at_k", "mrr"):
        vals = [r.retrieval["before_budget"][m] for r in rows if r.retrieval["before_budget"].get(m) is not None]
        out[m] = {"mean": sum(vals) / len(vals) if vals else None, "n": len(vals)}
    return out


async def load_pair(s: AsyncSession, pair_id: str) -> dict[str, EvaluationRun]:
    runs = {r.mode: r for r in (await s.execute(select(EvaluationRun).where(EvaluationRun.pair_id == pair_id))).scalars()}
    if set(runs) != set(MODES):
        raise NotFound("Comparison not found")
    return runs


def _config_without_mode(r: EvaluationRun) -> dict[str, Any]:
    return {k: v for k, v in r.config.items() if k != "runs"}


async def report(s: AsyncSession, pair_id: str) -> dict[str, Any]:
    """The EVAL-014 report: per-metric means, per-sample paired differences, bootstrap interval, verdicts and warnings."""
    runs = await load_pair(s, pair_id)
    a, b = runs["vector_only"], runs["hybrid"]
    if _config_without_mode(a) != _config_without_mode(b) or a.snapshot_id != b.snapshot_id or a.index_version_id != b.index_version_id:
        raise Conflict("These runs differ in settings other than the retrieval mode; they cannot be compared")
    ra = {r.record_id: r for r in (await s.execute(select(EvaluationItemResult).where(EvaluationItemResult.run_id == a.id))).scalars()}
    rb = {r.record_id: r for r in (await s.execute(select(EvaluationItemResult).where(EvaluationItemResult.run_id == b.id))).scalars()}
    excluded = sorted(k for k in ra if ra[k].degraded or rb[k].degraded)
    pairs = [k for k in sorted(ra) if k not in excluded]
    per_sample = []
    metrics = a.config.get("metrics") or METRICS
    diffs: dict[str, list[float]] = {m: [] for m in metrics}
    for k in pairs:
        row: dict[str, Any] = {"record_id": k, "abstained": {"vector_only": ra[k].abstained, "hybrid": rb[k].abstained}, "diff": {}}
        for m in metrics:
            x, y = ra[k].metrics.get(m), rb[k].metrics.get(m)
            if x is None or y is None:
                continue
            if m == "faithfulness" and (ra[k].abstained or rb[k].abstained):
                continue  # faithfulness is averaged over pairs where both modes answered
            row["diff"][m] = y - x
            diffs[m].append(y - x)
        per_sample.append(row)
    ivs = {m: M.bootstrap(d) for m, d in diffs.items()}
    items = await gold.items_of(s, a.dataset_version_id or "", active_only=True)
    n_ref = sum(1 for i in items if i.reference_answer.strip())
    rec, fai = ivs["context_recall"], ivs["faithfulness"]
    j_rec, j_fai = M.judge_recall(rec) if rec.n else "inconclusive", M.judge_faithfulness(fai) if fai.n else "inconclusive"
    ab_v, ab_h = sum(ra[k].abstained for k in pairs), sum(rb[k].abstained for k in pairs)
    verdict, reasons = M.overall(j_rec, j_fai, n_with_refs=n_ref, hybrid_abstentions=ab_h, vector_abstentions=ab_v)
    labels: dict[str, int] = {}
    for k in pairs:
        for src in rb[k].corpus_labels.get("sources", []):
            labels[src["origin"] or "unknown"] = labels.get(src["origin"] or "unknown", 0) + 1
    return {"pair_id": pair_id, "dataset_version_id": a.dataset_version_id, "snapshot_id": a.snapshot_id, "index_version_id": a.index_version_id,
            "config_fingerprint": a.config.get("fingerprint") or a.config.get("answer_model"), "records": len(ra), "pairs_compared": len(pairs), "excluded_degraded": excluded,
            "n_with_reference": n_ref, "means": {"vector_only": a.aggregate, "hybrid": b.aggregate},
            "intervals": {m: {"mean_diff": iv.mean, "ci_low": iv.lo, "ci_high": iv.hi, "n": iv.n} for m, iv in ivs.items()},
            "judgement": {"context_recall": j_rec, "faithfulness": j_fai}, "verdict": verdict, "reasons": reasons,
            "spec_mean_target_met": bool(rec.n and fai.n and rec.mean >= 0.05 and fai.mean >= -0.02),
            "abstentions": {"vector_only": ab_v, "hybrid": ab_h}, "wiki_passages_by_origin": labels, "per_sample": per_sample,
            "notice": "Seeded documents usually also sit in the repository, so gains are expected mainly from generated pages. Record dates: write golden records before editing the Wiki towards them."}

