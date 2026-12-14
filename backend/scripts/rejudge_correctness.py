"""Re-judge answer_correctness for a finished comparison with the current (v2) judge prompt, without asking the app anything again.

Why it exists: the v1 prompt scored correct-but-longer answers about 0.2. Old scores are kept on each item as ``answer_correctness_v1``.
Every judge call goes through the spend guard. Usage (from backend/): python scripts/rejudge_correctness.py <pair_id>
"""
import sys as _sys
from pathlib import Path as _P

_sys.path.insert(0, str(_P(__file__).resolve().parent.parent))

import asyncio

from sqlalchemy import select

from app.adapters.budget import BudgetedJudge, SpendGuard
from app.adapters.ragas_adapter import JudgeWrapperEvaluator
from app.adapters.real import AnthropicJudge, _key
from app.config import RuntimeConfig, Settings
from app.db.base import make_engine, make_sessionmaker
from app.db.models import ConfigurationVersion, EvaluationItemResult, EvaluationRun, GoldenDatasetItem
from app.evaluation.comparison import _aggregate


async def main(pair_id: str) -> None:
    s, c = Settings(), RuntimeConfig()
    sessions = make_sessionmaker(make_engine(s.database_url))
    async with sessions() as db:  # use the saved settings (for example the owner's spend cap), not the code defaults
        saved = (await db.execute(select(ConfigurationVersion).where(ConfigurationVersion.active.is_(True)).order_by(ConfigurationVersion.created_at.desc()))).scalars().first()
    if saved:
        c = RuntimeConfig(**saved.config)
    guard = SpendGuard(sessions, c.spend_cap_usd)
    ev = JudgeWrapperEvaluator(BudgetedJudge(AnthropicJudge(_key(s.app_anthropic_api_key, "APP_ANTHROPIC_API_KEY"), c.judge_model), guard, c.judge_model))
    async with sessions() as db:
        runs = list((await db.execute(select(EvaluationRun).where(EvaluationRun.pair_id == pair_id, EvaluationRun.mode != "pair"))).scalars())
        version_id = runs[0].dataset_version_id
        refs = {i.record_id: (i.question, i.reference_answer) for i in (await db.execute(select(GoldenDatasetItem).where(GoldenDatasetItem.version_id == version_id))).scalars()}
        todo = [(it.id, it.record_id, it.answer) for r in runs for it in (await db.execute(select(EvaluationItemResult).where(EvaluationItemResult.run_id == r.id))).scalars()]
    new: dict[str, float | None] = {}
    for item_id, rec, answer in todo:  # judge first, write after: no database transaction is open during the paid calls
        q, ref = refs[rec]
        new[item_id] = (await ev.score({"question": q, "answer": answer, "reference": ref, "contexts": []}, ["answer_correctness"]))["answer_correctness"]
    left = await guard.flush()
    async with sessions() as db:
        for item_id, val in new.items():
            it = await db.get(EvaluationItemResult, item_id)
            assert it is not None
            old = it.metrics.get("answer_correctness")
            it.metrics = {**it.metrics, "answer_correctness_v1": old, "answer_correctness": val}
        await db.flush()
        for r in runs:
            r.aggregate = await _aggregate(db, r.id)
            db.add(r)
        await db.commit()
    print(f"re-judged {len(new)} answers; ledger entries still unwritten: {left}")
    print({k: v for k, v in (await guard.summary()).items() if k in ("spent_usd", "remaining_usd")})


asyncio.run(main(_sys.argv[1]))
