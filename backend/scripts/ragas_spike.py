"""M1.0 spike: does the judge (Claude Opus 5.5) work through our evaluator on three hand-made samples?

Run 2026-12-14 against the real judge. Every call goes through the spend guard and is written to the ledger.
Usage (from backend/): python scripts/ragas_spike.py
Costs well under US$1 (3 samples x 5 metrics, short prompts). Prints scores only, never prompts or keys.
"""
import sys as _sys
from pathlib import Path as _P

_sys.path.insert(0, str(_P(__file__).resolve().parent.parent))  # run from anywhere

import asyncio

from app.adapters.ragas_adapter import JudgeWrapperEvaluator
from app.adapters.budget import BudgetedJudge, SpendGuard
from app.adapters.real import AnthropicJudge, _key
from app.config import RuntimeConfig, Settings
from app.db.base import make_engine, make_sessionmaker

SAMPLES = [
    {"question": "What does add(a, b) return?", "answer": "It returns the sum of a and b.",
     "reference": "add returns a + b.", "contexts": ["def add(a, b):\n    return a + b"]},
    {"question": "Where is the config loaded?", "answer": "In load_config in config.py.",
     "reference": "config.py load_config reads the YAML file.", "contexts": ["# config.py\ndef load_config(path): ..."]},
    {"question": "Who wrote the parser?", "answer": "Alice wrote it.", "reference": "", "contexts": ["def parse(): ..."]},
]


async def main() -> None:
    s, c = Settings(), RuntimeConfig()
    guard = SpendGuard(make_sessionmaker(make_engine(s.database_url)), lambda: c.spend_cap_usd)
    judge = BudgetedJudge(AnthropicJudge(_key(s.app_anthropic_api_key, "APP_ANTHROPIC_API_KEY"), c.judge_model), guard, c.judge_model)
    ev = JudgeWrapperEvaluator(judge)
    for i, sample in enumerate(SAMPLES):
        print(i, await ev.score(sample, ["faithfulness", "answer_relevancy", "context_precision", "context_recall", "answer_correctness"]))

    print("spend:", {k: v for k, v in (await guard.summary()).items() if k != "by_purpose"})


asyncio.run(main())
