#!/usr/bin/env bash
# Совместимость сохраняется целиком вне готового PR на основном Python проекта.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
cd "$(dirname "$0")/../.."

primary_python=$(tr -d '[:space:]' < .python-version)
actual_python=$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')

# Только этот явно подтверждённый случай уже покрыт обязательными quality-группами.
# Пустые/неизвестные поля, другая матрица и non-PR события остаются на полном пути.
if [[ "${GITHUB_EVENT_NAME:-}" == pull_request && "${AI_OPS_PR_DRAFT:-}" == false &&
      "$primary_python" =~ ^[0-9]+\.[0-9]+$ &&
      "${AI_OPS_PIPELINE_PYTHON:-}" == "$primary_python" && "$actual_python" == "$primary_python" ]]; then
  echo "pipeline-e2e: основной набор принадлежит quality; исполняется отдельная bootstrap-проба."
else
  python3 -m pytest tests/contracts/ -v --tb=short
  python3 -m pytest tests/unit/test_installer_bootstrap.py -q --tb=short
fi

# Этот файл не входит в стандартную pytest-коллекцию quality: его нельзя снять вместе с дублями.
python3 -m pytest tests/integration/bootstrap_probe.py -q -s --tb=short
