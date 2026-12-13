"""Validate a golden JSONL file: `python scripts/validate_golden.py path/to/records.jsonl`. Exit 1 on errors."""
import sys as _sys
from pathlib import Path as _P

_sys.path.insert(0, str(_P(__file__).resolve().parent.parent))  # run from anywhere

import sys
from pathlib import Path

from app.evaluation.golden import validate_jsonl

v = validate_jsonl(Path(sys.argv[1]).read_text(encoding="utf-8"))
for e in v.errors:
    print(f"line {e['line']}: {e['error']}")
for w in v.warnings:
    print(f"warning: {w}")
print(f"{len(v.records)} valid records, {len(v.errors)} errors")
sys.exit(1 if v.errors else 0)
