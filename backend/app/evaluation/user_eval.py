"""User-triggered evaluation of a completed query (EVAL-007..012, CACHE-005). Uses the STORED answer and contexts; never re-retrieves."""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select

from app.container import Deps
from app.db.base import utcnow
from app.db.models import EvaluationResult, QueryRun, QuerySource
from app.domain.errors import Conflict, Forbidden, NotFound
from app.domain.text import sha256
from app.jobs.registry import handler
from app.jobs.runner import JobContext
from app.jobs.service import submit_job

METRICS = ["faithfulness", "answer_relevancy", "context_precision"]  # no reference answer exists for a user query
LIMITATIONS = ["Reference-based metrics (context recall, answer correctness) are not applicable: there is no reference answer.",
               "For a follow-up the judge sees the standalone question; a claim taken only from earlier turns scores as unsupported.",
               "The explanation is judge commentary, not the metric's own reasoning."]


def eval_key(run: QueryRun, sources: list[QuerySource], deps: Deps) -> str:
    """Identity of one evaluation: result hash + judge model + evaluator + metric set + config + commentary prompt version."""
    result_hash = sha256(json.dumps({"q": run.standalone_question or run.question, "a": run.answer, "ctx": [s.chunk_id for s in sources]}, sort_keys=True))
    return sha256(json.dumps([result_hash, deps.config.judge_model, deps.evaluator.name, deps.evaluator.version, METRICS,
                              deps.config.fingerprint(), deps.config.commentary_prompt_version]))


async def request_evaluation(deps: Deps, run_id: str, user_id: str, role: str) -> dict[str, Any]:
    """Reuse a valid prior result for identical inputs, otherwise reserve the key and queue the job."""
    async with deps.sessions() as s:
        run = await s.get(QueryRun, run_id)
        if run is None:
            raise NotFound("Run not found")
        if run.user_id != user_id and role != "admin":
            raise Forbidden("Not your run")
        if run.status not in ("ok", "partial") or not run.answer:
            raise Conflict("Only completed answers can be evaluated")
        sources = list((await s.execute(select(QuerySource).where(QuerySource.run_id == run_id))).scalars())
        key = eval_key(run, sources, deps)
        existing = (await s.execute(select(EvaluationResult).where(EvaluationResult.eval_key == key))).scalar_one_or_none()
        if existing is not None:
            return {"evaluation_id": existing.id, "status": existing.status, "reused": True}
        row = EvaluationResult(eval_key=key, query_run_id=run_id, user_id=user_id, status="queued")
        s.add(row)
        await s.commit()
        eid = row.id
    await submit_job(deps, "user_evaluation", {"evaluation_id": eid}, created_by=user_id)
    return {"evaluation_id": eid, "status": "queued", "reused": False}


@handler("user_evaluation")
async def user_evaluation_handler(deps: Deps, ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    """Score the stored answer with the evaluator, then add one judge-commentary call."""
    async with deps.sessions() as s:
        row = await s.get(EvaluationResult, payload["evaluation_id"])
        assert row is not None and row.query_run_id
        run = await s.get(QueryRun, row.query_run_id)
        assert run is not None
        sources = list((await s.execute(select(QuerySource).where(QuerySource.run_id == run.id).order_by(QuerySource.position))).scalars())
        sample = {"question": run.standalone_question or run.question, "answer": run.answer, "contexts": [x.text for x in sources], "reference": ""}
        chunk_ids = [x.chunk_id for x in sources]
        row.status = "running"
        await s.commit()
    scores = await deps.evaluator.score(sample, METRICS + ["context_recall", "answer_correctness"])
    commentary = ""
    try:
        raw = await deps.judge.judge("Explain in two sentences how well the ANSWER is supported by the CONTEXT and addresses the QUESTION.\n"
                                     f"QUESTION: {sample['question']}\nANSWER: {sample['answer']}\nCONTEXT:\n" + "\n---\n".join(sample["contexts"]))
        commentary = json.loads(raw).get("commentary", raw) if raw.strip().startswith("{") else raw
    except Exception:  # noqa: BLE001 - commentary is optional
        commentary = ""
    async with deps.sessions() as s:
        row = await s.get(EvaluationResult, payload["evaluation_id"])
        assert row is not None
        row.status, row.metrics = "done", {k: {"score": v, "applicable": v is not None} for k, v in scores.items()}
        row.commentary = commentary
        row.provenance = {"judge_model": deps.config.judge_model, "evaluator": deps.evaluator.name, "evaluator_version": deps.evaluator.version,
                          "metrics": list(scores), "context_ids": chunk_ids, "evaluated_at": utcnow().isoformat(), "commentary_prompt_version": deps.config.commentary_prompt_version}
        await s.commit()
    return {"status": "succeeded"}


def view(row: EvaluationResult) -> dict[str, Any]:
    return {"id": row.id, "status": row.status, "metrics": row.metrics, "judge_commentary": row.commentary, "provenance": row.provenance,
            "limitations": LIMITATIONS, "run_id": row.query_run_id}
