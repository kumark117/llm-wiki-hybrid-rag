"""Record prompt hashes. Run after editing a prompt AND bumping its `version:` header (a test enforces the bump)."""
import hashlib
import json
from pathlib import Path

d = Path(__file__).parent.parent / "app" / "context" / "prompts"
out = {}
for f in sorted(d.glob("*.md")):
    raw = f.read_text(encoding="utf-8")
    v = int(next(x for x in raw.splitlines() if x.startswith("version:")).split(": ")[1])
    out[f.stem] = {"version": v, "sha256": hashlib.sha256(raw.encode()).hexdigest()}
(d / "VERSIONS.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
print(out)
