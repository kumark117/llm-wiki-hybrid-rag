"""Dependency rule (Appendix A §4.2), enforced with ``ast``.

The same contracts are declared for import-linter in pyproject.toml. That tool needs a compiled
extension which this laptop's application-control policy blocks, so this test is the check that runs here.
"""
from __future__ import annotations

import ast
from pathlib import Path

APP = Path(__file__).parent.parent / "app"

CONTRACTS = {
    "domain": ["adapters", "api", "db", "ingestion", "wiki", "retrieval", "rag", "context", "evaluation", "jobs",
               "identity", "observability", "container", "bootstrap"],
    **{svc: ["adapters", "api", "bootstrap"] for svc in
       ["ingestion", "wiki", "retrieval", "rag", "context", "evaluation", "jobs", "identity", "projects", "observability"]},
    "adapters": ["api", "ingestion", "wiki", "retrieval", "rag", "context", "evaluation", "jobs"],
}


def _imports(path: Path) -> set[str]:
    out: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            out.add(node.module)
        elif isinstance(node, ast.Import):
            out.update(a.name for a in node.names)
    return out


def test_dependency_rule():
    bad = []
    for pkg, forbidden in CONTRACTS.items():
        for f in (APP / pkg).rglob("*.py"):
            for imp in _imports(f):
                parts = imp.split(".")
                if parts[0] == "app" and len(parts) > 1 and parts[1] in forbidden:
                    bad.append(f"{f.relative_to(APP)} imports {imp}")
    assert not bad, "\n".join(bad)
