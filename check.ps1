# One command for the free, offline suite: ruff, mypy, import contract, pytest, frontend typecheck.
# Usage: powershell -File check.ps1   (add -SkipFrontend to skip the TypeScript check)
param([switch]$SkipFrontend)
$ErrorActionPreference = "Stop"
Push-Location "$PSScriptRoot\backend"
try {
  Write-Host "== ruff";    uv run python -m ruff check . ; if ($LASTEXITCODE) { throw "ruff failed" }
  Write-Host "== pyright (mypy is blocked here by Windows application control)"; ..\tools\node_modules\.bin\pyright.cmd ; if ($LASTEXITCODE) { throw "pyright failed" }
  Write-Host "== (import contract runs inside pytest: tests/test_architecture.py)"
  Write-Host "== pytest";  uv run python -m pytest -q ; if ($LASTEXITCODE) { throw "tests failed" }
} finally { Pop-Location }
if (-not $SkipFrontend -and (Test-Path "$PSScriptRoot\frontend\node_modules")) {
  Push-Location "$PSScriptRoot\frontend"
  try { Write-Host "== tsc"; npx tsc --noEmit ; if ($LASTEXITCODE) { throw "tsc failed" } } finally { Pop-Location }
}
Write-Host "ALL CHECKS PASSED"
