#!/usr/bin/env bash
# Группа CI «fast-3» — четверть набора `not slow` (маркер slow не включён).
# 2026-12-07: набор `fast` делится на 4 группы ПО ФАЙЛАМ, ровно по замеренному времени
# (ai_ops_kit/devtools/ci_shard.py, веса — quality/ci-shard-weights.json). Прежнее деление на две группы буквами имён
# (`-k "test_r or test_s …"`) при 11 400 тестах держало каждую по 9+ мин. Все четыре группы гонят
# ОДНУ команду и отличаются только `--ci-shard K/4`: партиция полная и непересекающаяся по построению
# (проверяет tests/unit/test_ci_shard.py), новый файл попадает в группу сам.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1 # байткод в дереве ломает проверку целостности managed
cd "$(dirname "$0")/../.."
# Contract tests belong to contracts; pipeline keeps the full suite on draft/other Python/non-PR.
python3 -m pytest -o faulthandler_timeout=60 -n auto --dist loadfile tests/ --ignore=tests/contracts --ignore=tests/unit/test_module_size.py --ignore=tests/unit/test_validate_func_size.py --ignore=tests/unit/test_swallowed_exceptions.py -q -m "not slow" --ci-shard 3/4 ${AI_OPS_CI_SHARD_XML:+--junitxml="$AI_OPS_CI_SHARD_XML"}
