"""Context-engineering documentation checks (Appendix A §6.7)."""
from __future__ import annotations

import ast
import re
from pathlib import Path

APP = Path(__file__).parent.parent / "app"
REGISTER = Path(__file__).parent.parent.parent / "docs" / "context-register.md"
ID = re.compile(r"CE-\d\d")


def _functions(pkg: str):
    for f in sorted((APP / pkg).glob("*.py")):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
                yield f, node


def _blocks() -> dict[str, set[str]]:
    """CE ids cited by CONTEXT-ENG blocks, per file."""
    out: dict[str, set[str]] = {}
    for f in APP.rglob("*.py"):
        text = f.read_text(encoding="utf-8")
        for m in re.finditer(r"CONTEXT-ENG:(.*?)(?:Enters the window|\"\"\")", text, re.S):
            out.setdefault(str(f.relative_to(APP)), set()).update(ID.findall(m.group(1)))
    return out


def test_every_public_function_in_context_and_retrieval_has_a_block():
    missing = []
    for pkg in ("context", "retrieval"):
        for f, node in _functions(pkg):
            doc = ast.get_docstring(node) or ""
            if "CONTEXT-ENG:" not in doc:
                missing.append(f"{f.name}:{node.name}")
    # helpers that do not change what a model sees are listed here on purpose
    allowed = {"promptstore.py:load_prompt", "assembly.py:source_key", "request.py:split_blocks", "dedup.py:dedup_unused",
               "common.py:repo_for_namespace", "common.py:get", "common.py:resolve_context_unused"}
    assert not [m for m in missing if m not in allowed], missing


def test_register_matches_code_both_ways():
    cited = set().union(*_blocks().values())
    text = REGISTER.read_text(encoding="utf-8")
    main = text.split("## Planned")[0]
    registered = set(ID.findall("\n".join(ln for ln in main.splitlines() if ln.startswith("| CE-"))))
    assert cited <= registered, f"cited in code but not in the register: {sorted(cited - registered)}"
    assert registered <= cited, f"in the register but no code reference: {sorted(registered - cited)}"
    planned = set(ID.findall(text.split("## Planned")[1]))
    assert not (planned & cited), "planned entries already have code: move them to the main table"
