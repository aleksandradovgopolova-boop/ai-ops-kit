#!/usr/bin/env bash
# Создаёт .venv и ставит dev-зависимости, если check-fast/check-full отказывают без pytest.
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${1:-python3}"
if [ -x ".venv/bin/python" ]; then
  exec .venv/bin/python -c "import pytest" 2>/dev/null && exit 0
fi
"$PY" -m venv .venv
.venv/bin/pip install -q -U pip
.venv/bin/pip install -q -e ".[dev]"
echo "Готово: PYTHON=.venv/bin/python ./scripts/check-fast.sh"
