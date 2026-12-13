"""M1.0 spike: does the judge (Claude Opus 5.5) work through our evaluator on three hand-made samples?

NOT RUN in this build (no API key). Usage once a key is in backend/.env:
    set APP_USE_REAL_PROVIDERS=1 && python scripts_ragas_spike.py
Costs well under US$1 (3 samples x 5 metrics, short prompts). Prints scores only, never prompts or keys.
"""
import sys as _sys
from pathlib import Path as _P

_sys.path.insert(0, str(_P(__file__).resolve().parent.parent))  # run from anywhere

import asyncio

from app.adapters.ragas_adapter import JudgeWrapperEvaluator
from app.adapters.real import AnthropicJudge, _key
from app.config import RuntimeConfig, Settings

SAMPLES = [
    {"question": "What does add(a, b) return?", "answer": "It returns the sum of a and b.",
     "reference": "add returns a + b.", "contexts": ["def add(a, b):\n    return a + b"]},
    {"question": "Where is the config loaded?", "answer": "In load_config in config.py.",
     "reference": "config.py load_config reads the YAML file.", "contexts": ["# config.py\ndef load_config(path): ..."]},
    {"question": "Who wrote the parser?", "answer": "Alice wrote it.", "reference": "", "contexts": ["def parse(): ..."]},
]


async def main() -> None:
    s, c = Settings(), RuntimeConfig()
    ev = JudgeWrapperEvaluator(AnthropicJudge(_key(s.app_anthropic_api_key, "APP_ANTHROPIC_API_KEY"), c.judge_model))
    for i, sample in enumerate(SAMPLES):
        print(i, await ev.score(sample, ["faithfulness", "answer_relevancy", "context_precision", "context_recall", "answer_correctness"]))


asyncio.run(main())
