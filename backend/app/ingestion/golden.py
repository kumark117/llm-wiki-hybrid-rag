"""Golden-data guard (EVAL-014): reference answers must never be indexed or written into the Wiki."""
from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import GoldenDatasetItem
from app.domain.text import normalize

MIN_ANSWER_CHARS = 30  # shorter references are too generic to match by containment


@dataclass
class GoldenGuard:
    """Rejects golden paths and any text that contains a normalised reference answer."""

    golden_dir: str = "golden"
    answers: list[str] = field(default_factory=list)  # normalised

    def is_golden_path(self, path: str) -> bool:
        """True for files under the golden directory (by path rule)."""
        parts = path.replace("\\", "/").strip("/").split("/")
        return self.golden_dir.strip("/") in parts[:-1] or parts[-1].startswith("golden")

    def contains_golden(self, text: str) -> bool:
        """True if any reference answer is contained in ``text`` after normalising (catches pasted answers)."""
        hay = normalize(text)
        return any(a in hay for a in self.answers)


async def load_guard(session: AsyncSession, golden_dir: str) -> GoldenGuard:
    """Build the guard from every stored golden reference answer."""
    rows = (await session.execute(select(GoldenDatasetItem.reference_answer))).scalars().all()
    answers = [n for r in rows if r and len(n := normalize(r)) >= MIN_ANSWER_CHARS]
    return GoldenGuard(golden_dir=golden_dir, answers=answers)
