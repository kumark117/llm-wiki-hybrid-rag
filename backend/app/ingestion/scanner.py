"""Repository scan: allow-listed root, exclusions, size limits, no escaping symlinks (CFG-001/002, §14.2)."""
from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass, field
from pathlib import Path

from app.domain.errors import ValidationFailed
from app.domain.text import sha256

DEFAULT_EXT = {".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".md", ".txt", ".rst", ".json", ".yaml", ".yml", ".toml",
               ".go", ".java", ".rs", ".c", ".h", ".cpp", ".cs", ".rb", ".php", ".sql", ".sh", ".html", ".css", ".ini", ".cfg"}
DEFAULT_EXCLUDE_DIRS = {".git", ".hg", ".svn", "node_modules", ".venv", "venv", "env", "dist", "build", "__pycache__", ".next",
                        "target", ".idea", ".vscode", ".pytest_cache", ".mypy_cache", ".ruff_cache", "coverage", ".tox"}
DEFAULT_EXCLUDE_PATTERNS = [".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "*.crt", "*.cer", "id_rsa*", "id_ed25519*",
                            "*.min.js", "*.lock", "package-lock.json", "*.map", "*.log"]
LANG = {".py": "python", ".ts": "typescript", ".tsx": "typescript", ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript",
        ".md": "markdown", ".go": "go", ".java": "java", ".rs": "rust", ".sql": "sql", ".sh": "shell"}


@dataclass
class Profile:
    """Ingestion profile. Extensions and exclusions are configurable (CFG-001, CFG-002)."""

    extensions: set[str] = field(default_factory=lambda: set(DEFAULT_EXT))
    exclude_dirs: set[str] = field(default_factory=lambda: set(DEFAULT_EXCLUDE_DIRS))
    exclude_patterns: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDE_PATTERNS))
    max_files: int = 5000
    max_file_bytes: int = 1_000_000
    golden_dir: str = "golden"

    @classmethod
    def from_dict(cls, d: dict[str, object] | None, **defaults: object) -> Profile:
        """Build from the JSON stored on a repository row."""
        p = cls(**{k: v for k, v in defaults.items() if k in cls.__dataclass_fields__})  # type: ignore[arg-type]
        for k, v in (d or {}).items():
            if k in ("extensions", "exclude_dirs") and isinstance(v, list):
                setattr(p, k, set(v))
            elif k in cls.__dataclass_fields__:
                setattr(p, k, v)
        return p


@dataclass
class ScannedFile:
    path: str  # posix, relative to root
    abs_path: Path
    size: int
    language: str


@dataclass
class ScanResult:
    files: list[ScannedFile] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (path, reason)


def check_root_allowed(root: str, allowed_root: str) -> Path:
    """The repository root must exist and sit inside the allow-listed REPOSITORY_ROOT (when one is set)."""
    p = Path(root).resolve()
    if not p.is_dir():
        raise ValidationFailed(f"Repository root does not exist or is not a folder: {root}")
    if allowed_root:
        base = Path(allowed_root).resolve()
        if p != base and base not in p.parents:
            raise ValidationFailed("Repository root is outside the allowed REPOSITORY_ROOT", {"allowed": str(base)})
    return p


def is_binary(sample: bytes) -> bool:
    """A NUL byte in the first 8 KB marks a binary file."""
    return b"\x00" in sample[:8192]


def scan(root: Path, profile: Profile) -> ScanResult:
    """Walk the tree, applying every exclusion rule. Order is deterministic."""
    res = ScanResult()
    root = root.resolve()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in profile.exclude_dirs)
        for name in sorted(filenames):
            full = Path(dirpath) / name
            rel = full.relative_to(root).as_posix()
            if any(fnmatch.fnmatch(name, pat) for pat in profile.exclude_patterns):
                res.skipped.append((rel, "excluded_pattern"))
                continue
            if full.suffix.lower() not in profile.extensions:
                res.skipped.append((rel, "extension_not_allowed"))
                continue
            if full.is_symlink():
                target = full.resolve()
                if root != target and root not in target.parents:
                    res.skipped.append((rel, "symlink_outside_root"))
                    continue
            try:
                size = full.stat().st_size
                if size > profile.max_file_bytes:
                    res.skipped.append((rel, "too_large"))
                    continue
                with open(full, "rb") as fh:
                    if is_binary(fh.read(8192)):
                        res.skipped.append((rel, "binary"))
                        continue
            except OSError:
                res.skipped.append((rel, "unreadable"))
                continue
            if len(res.files) >= profile.max_files:
                res.skipped.append((rel, "file_limit"))
                continue
            res.files.append(ScannedFile(rel, full, size, LANG.get(full.suffix.lower(), full.suffix.lstrip("."))))
    return res


def file_hash(path: Path) -> str:
    """SHA-256 of a file's text content."""
    return sha256(path.read_text(encoding="utf-8", errors="replace"))
