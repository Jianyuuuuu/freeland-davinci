#!/usr/bin/env bash
set -euo pipefail

python3 -m unittest discover -s tests -v
python3 -B - <<'PY'
import ast
import json
from pathlib import Path

for path in sorted(Path("src").rglob("*.py")):
    ast.parse(path.read_text(encoding="utf-8"), filename=str(path))

for path in sorted(Path(".").rglob("*.json")):
    json.loads(path.read_text(encoding="utf-8"))

print("Static syntax and JSON checks passed.")
PY

if rg -n -i '(ghp_[A-Za-z0-9]+|github_pat_[A-Za-z0-9_]+|sk-[A-Za-z0-9_-]{20,}|xox[baprs]-[A-Za-z0-9-]+|AKIA[0-9A-Z]{16}|BEGIN( [A-Z]+)? PRIVATE KEY|/Users/(freeland|jianyu)|C:\\Users\\jianyu|aperol|whisky|hermes|feishu|lark)' README.md SECURITY.md CONTRIBUTING.md pyproject.toml src; then
  echo "Potential secret or environment-specific reference found." >&2
  exit 1
fi

echo "Repository hygiene scan passed."
