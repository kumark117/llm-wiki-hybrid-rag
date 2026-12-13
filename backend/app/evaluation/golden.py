"""Golden record format, validator and dataset operations (EVAL-001, EVAL-002).

File format: JSON Lines, one record per line:
  {"id": "q001", "question": "...", "reference_answer": "...", "reference_sources": ["src/auth.py::hash_password", "README.md#Install"],
   "category": "code_lookup", "tags": ["auth"], "author": "name", "written_on": "2026-12-13", "notes": ""}
`reference_sources` name files and a symbol or heading (not chunk ids) so records survive a change of chunker.
"""
from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import GoldenDataset, GoldenDatasetItem, GoldenDatasetVersion
from app.domain.errors import Conflict, NotFound, ValidationFailed

CATEGORIES = {"code_lookup": 0.30, "behaviour_across_files": 0.30, "design_intent": 0.20, "identifier_or_error": 0.10, "follow_up_phrasing": 0.10}


class GoldenRecord(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    question: str = Field(min_length=3)
    reference_answer: str = ""
    reference_sources: list[str] = Field(default_factory=list)
    category: str = ""
    tags: list[str] = Field(default_factory=list)
    author: str = ""
    written_on: str = ""
    notes: str = ""

    @field_validator("category")
    @classmethod
    def _cat(cls, v: str) -> str:
        if v and v not in CATEGORIES:
            raise ValueError(f"category must be one of {sorted(CATEGORIES)}")
        return v

    @field_validator("written_on")
    @classmethod
    def _date(cls, v: str) -> str:
        if v:
            dt.date.fromisoformat(v)
        return v


@dataclass
class Validation:
    records: list[GoldenRecord] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)  # {"line": n, "error": "..."}
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def validate_jsonl(text: str) -> Validation:
    """Validate a golden file. Every error names its line; warnings cover mix and missing references."""
    v = Validation()
    seen: set[str] = set()
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            rec = GoldenRecord(**json.loads(line))
        except json.JSONDecodeError as exc:
            v.errors.append({"line": n, "error": f"not valid JSON: {exc.msg}"})
            continue
        except (ValidationError, TypeError, ValueError) as exc:
            msg = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()) if isinstance(exc, ValidationError) else str(exc)
            v.errors.append({"line": n, "error": msg})
            continue
        if rec.id in seen:
            v.errors.append({"line": n, "error": f"duplicate id {rec.id}"})
            continue
        seen.add(rec.id)
        v.records.append(rec)
    if not v.records and not v.errors:
        v.errors.append({"line": 0, "error": "the file has no records"})
    with_ref = [r for r in v.records if r.reference_answer.strip()]
    if len(with_ref) < 30:
        v.warnings.append(f"{len(with_ref)} records have reference answers; the EVAL-014 pass target needs at least 30")
    if v.records:
        for cat, share in CATEGORIES.items():
            got = sum(1 for r in v.records if r.category == cat) / len(v.records)
            if abs(got - share) > 0.15:
                v.warnings.append(f"category {cat}: {got:.0%} of records (proposed mix {share:.0%})")
    return v


async def create_dataset(s: AsyncSession, name: str) -> GoldenDataset:
    if (await s.execute(select(GoldenDataset).where(GoldenDataset.name == name))).first():
        raise Conflict("A dataset with this name exists")
    d = GoldenDataset(name=name)
    s.add(d)
    await s.flush()
    return d


async def new_version(s: AsyncSession, dataset_id: str, records: list[GoldenRecord]) -> GoldenDatasetVersion:
    """Create the next (unfrozen) version holding ``records``."""
    if await s.get(GoldenDataset, dataset_id) is None:
        raise NotFound("Dataset not found")
    n = ((await s.execute(select(func.max(GoldenDatasetVersion.number)).where(GoldenDatasetVersion.dataset_id == dataset_id))).scalar() or 0) + 1
    v = GoldenDatasetVersion(dataset_id=dataset_id, number=n)
    s.add(v)
    await s.flush()
    for r in records:
        s.add(GoldenDatasetItem(version_id=v.id, record_id=r.id, **r.model_dump(exclude={"id"})))
    await s.flush()
    return v


async def import_jsonl(s: AsyncSession, dataset_id: str, text: str) -> GoldenDatasetVersion:
    """Import a file as a new version; any error rejects the whole file (422 with line numbers)."""
    val = validate_jsonl(text)
    if not val.ok:
        raise ValidationFailed("The golden file has errors", {"errors": val.errors})
    return await new_version(s, dataset_id, val.records)


async def items_of(s: AsyncSession, version_id: str, active_only: bool = True) -> list[GoldenDatasetItem]:
    q = select(GoldenDatasetItem).where(GoldenDatasetItem.version_id == version_id).order_by(GoldenDatasetItem.record_id)
    if active_only:
        q = q.where(GoldenDatasetItem.active.is_(True))
    return list((await s.execute(q)).scalars())


def export_jsonl(items: list[GoldenDatasetItem]) -> str:
    return "\n".join(json.dumps({"id": i.record_id, "question": i.question, "reference_answer": i.reference_answer, "reference_sources": i.reference_sources,
                                 "category": i.category, "tags": i.tags, "author": i.author, "written_on": i.written_on, "notes": i.notes}) for i in items) + "\n"


async def freeze(s: AsyncSession, version_id: str, *, used: bool = False) -> GoldenDatasetVersion:
    """Freeze a version: its items can no longer change (database trigger enforces it)."""
    v = await s.get(GoldenDatasetVersion, version_id)
    if v is None:
        raise NotFound("Dataset version not found")
    v.frozen = True
    v.used = v.used or used
    return v


async def edit_item(s: AsyncSession, version_id: str, record: GoldenRecord) -> GoldenDatasetItem:
    """Add or replace one record in an UNFROZEN version (dataset editor). Frozen versions are refused by a database trigger."""
    v = await s.get(GoldenDatasetVersion, version_id)
    if v is None:
        raise NotFound("Dataset version not found")
    if v.frozen:
        raise Conflict("This version is frozen. Create a new version to edit.")
    existing = (await s.execute(select(GoldenDatasetItem).where(GoldenDatasetItem.version_id == version_id, GoldenDatasetItem.record_id == record.id))).scalar_one_or_none()
    data = record.model_dump(exclude={"id"})
    if existing is None:
        existing = GoldenDatasetItem(version_id=version_id, record_id=record.id, **data)
        s.add(existing)
    else:
        for k, val in data.items():
            setattr(existing, k, val)
        existing.active = True
    await s.flush()
    return existing


async def deactivate_item(s: AsyncSession, version_id: str, record_id: str) -> None:
    """Deactivate (not delete) a record in an unfrozen version."""
    v = await s.get(GoldenDatasetVersion, version_id)
    if v is None:
        raise NotFound("Dataset version not found")
    if v.frozen:
        raise Conflict("This version is frozen. Create a new version to edit.")
    it = (await s.execute(select(GoldenDatasetItem).where(GoldenDatasetItem.version_id == version_id, GoldenDatasetItem.record_id == record_id))).scalar_one_or_none()
    if it is None:
        raise NotFound("Record not found")
    it.active = False


async def copy_version(s: AsyncSession, version_id: str) -> GoldenDatasetVersion:
    """New unfrozen version holding a copy of the active records of an existing one."""
    v = await s.get(GoldenDatasetVersion, version_id)
    if v is None:
        raise NotFound("Dataset version not found")
    recs = [GoldenRecord(id=i.record_id, question=i.question, reference_answer=i.reference_answer, reference_sources=i.reference_sources, category=i.category,
                         tags=i.tags, author=i.author, written_on=i.written_on, notes=i.notes) for i in await items_of(s, version_id)]
    return await new_version(s, v.dataset_id, recs)
