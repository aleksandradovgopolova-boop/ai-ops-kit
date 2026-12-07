#!/usr/bin/env bash
# Группа CI «selftests-p» — один тяжёлый файл slow-набора, вынесенный из selftests-m (замер 2026-12-07).
# подготовленное обновление сессии: 10 тяжёлых тестов, самый длинный ~150 c. Под `--dist loadfile` файл шёл на одном ядре и держал всю проверку PR ~25 мин;
# здесь тесты раздаются по ядрам поштучно (worksteal). Фикстуры файла не завязаны на порядок:
# модульная фикстура — свой git worktree на поток. Те же -m и -k, что в selftests-m, — партиция
# полная и непересекающаяся.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1 # байткод в дереве ломает проверку целостности managed
cd "$(dirname "$0")/../.."
python3 -m pytest -n auto --dist worksteal tests/unit/test_prepared_session_update.py -q -m "slow and not nightly and not release_gate" \
  -k "not (test_a or test_b or test_c or test_d or test_e or test_f or test_g or test_h or test_w) and not test_validate_release"
