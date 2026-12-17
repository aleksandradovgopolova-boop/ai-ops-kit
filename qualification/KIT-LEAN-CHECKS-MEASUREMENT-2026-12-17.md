# Оставшиеся повторы проверок, мёртвый код поставки и след установки — 17.12.2026

Срез на `main a3b936444ce89e91bbc26d013d7526eae2fdd2bc`. Это замер, не заявление, что кит уже
похудел. Полный набор тестов не гонялся: считалась настоящая pytest-коллекция и реальная установка
в пустой git-репозиторий. Сбор коллекции закончен 17.12.2026, 16:29 MSK.

#1777 уже снял повтор общего smoke. Этот замер его не отменяет и не предлагает вернуть.

## 1. Какие PR-workflow ещё собирают те же pytest node id

Сравнение — полные имена тестов, включая параметризацию. Совпадение имён ещё не значит, что
проверка исполняется дважды одинаково.

Основной набор готового PR — группы `quality` в `.github/workflows/package-quality.yml`:

- `.github/ci-groups/fast-1.sh` … `fast-4.sh`: `python3 -m pytest -n auto --dist loadfile tests/ --ignore=tests/contracts -q -m "not slow" --ci-shard K/4` — 12109 тестов, шарды не пересекаются.
- `.github/ci-groups/selftests-a.sh`, `selftests-m.sh`, `selftests-u.sh`, `selftests-p.sh` — 761 slow-тест.
- `.github/ci-groups/contracts.sh`: `python3 -m pytest -n auto --dist loadfile tests/contracts tests/unit/test_validate_release_claims.py -q` — 486 тестов.
- Вместе 13356 тестов. Шарды `fast` и slow-группы не пересекаются.

Оставшиеся совпадения:

| Workflow | Файл | Команда | Коллекция | Что совпадает с основным набором | Чем этот прогон отличается |
|---|---|---|---|---|---|
| `package-quality` / `pipeline-e2e` | `.github/workflows/package-quality.yml` | `python3 -m pytest tests/contracts/ -v --tb=short` | 470 | все 470 уже в `quality (contracts)` | тот же Linux; 3.12 совпадает с основным Python кита, 3.13 — отдельная версия. Джоба идёт и на черновике PR, где группы `quality` ещё не запускаются |
| `package-quality` / `pipeline-e2e` | тот же | `python3 -m pytest tests/unit/test_installer_bootstrap.py -q --tb=short` | 18 | все 18 уже в `fast` | на черновике PR это покрытие ещё не даёт `quality`; на 3.13 это другая версия Python |
| `package-quality` / `pipeline-e2e` | тот же | `python3 -m pytest tests/integration/bootstrap_probe.py -q -s --tb=short` | 1 | нет: файл не `test_*.py`, группы его не собирают | единственный уникальный node id сквозного прогона |
| `package-quality` / `smoke-macos` | `.github/workflows/package-quality.yml` | `python3 -m pytest -m critical_path -q` | 1073 | все 1073 уже в основном наборе | другая ОС; advisory, `continue-on-error` |
| `pr-smoke` / `windows-team-hook` | `.github/workflows/pr-smoke.yml` | четыре `python -m pytest` шага по хуку, установщику, 3.13 и слою | 206 | все 206 уже в основном наборе | другая ОС; обязательная проверка |
| `uv-pilot` / `smoke-uv` | `.github/workflows/uv-pilot.yml` | `uv run --no-sync python -m pytest tests/contracts/ -m critical_path --tb=short -q` | 86 | все 86 уже в `contracts` и входят в macOS `critical_path` | другое окружение: `uv sync --locked --extra dev` |
| `package-quality` / `lint` | `.github/workflows/package-quality.yml` | `python3 -m pytest tests/unit/test_strict_typing_probes.py -q` | 98 | имена уже в `fast` | без mypy все 98 пропускаются; группы `quality` mypy не ставят |
| `jsts-ast` | `.github/workflows/jsts-ast.yml` | `python3 -m pytest tests/unit/test_js_imports.py tests/unit/test_architecture_invariants.py -v --tb=short` | 31 | все 31 уже в `fast` | без грамматики 10 AST-тестов пропускаются; workflow ставит грамматику и `AI_OPS_JSTS_AST=1` |
| `container-smoke` | `.github/workflows/container-smoke.yml` | `python3 -m pytest tests/integration/test_reference_image_smoke.py` и `tests/integration/test_container_isolation_smoke.py` | 2 | оба имени уже в slow-группах | без `AI_OPS_IMAGE_SMOKE=1` оба пропускаются |
| `pr-smoke` / `smoke` | `.github/workflows/pr-smoke.yml` | `python3 -m pytest tests/contracts/test_pr_title_is_conventional.py -q` и `tests/contracts/test_dco_signed_off.py -q` | 9 и 7 | все имена уже в `contracts` | без `PR_TITLE` / `DCO_CHECK=1` событийные проверки заголовка и диапазона коммитов пропускаются; остальные проверки этих файлов основной набор исполняет |

Без pytest:

- `.github/workflows/docs.yml`: `mkdocs build --strict --site-dir /tmp/site` — обязательная сборка документации.
- `.github/workflows/shell-quality.yml`: `/bin/bash scripts/check-shell-quality.sh` — advisory shellcheck/shfmt.

`pr-smoke / smoke` больше не гоняет общий `critical_path`. Это держит `tests/unit/test_ci_no_duplicate_smoke.py`.

## 2. Мёртвый код в поставке

Замороженный дормантный список сейчас из одного имени: `ai_ops_kit.security.security_review_cascade`.
Он оставлен сознательно. Сторожа `tests/contracts/test_dormant_inventory.py` и
`tests/contracts/test_capability_reachability.py` на этом срезе зелёные. `UNWIRED_MODULES` пуст.

Поставляемые модули с нулём не-тестовых импортёров — 31, почти все процессные валидаторы плюс
шим `engine/ai_route.py`, `lifecycle/merge_memory.py`, `planning/plan_merge_driver.py` и
припаркованный каскад. У шима, merge-memory и merge-driver есть runtime-вызывающий путь.

Команды поставки: 23 файла `commands/**/*.md`. У 14 из них нет точного пути ни в манифесте, ни в
установщике, ни в другом поставляемом тексте вне тестов, `docs/`, `FILE_INDEX.md` и истории:

- `commands/engineering/ai-design-solution.md`, `ai-fix-bug.md`, `ai-refactor.md`
- `commands/maintenance/ai-audit-agents.md`, `ai-create-agent.md`, `ai-update-memory.md`
- `commands/product/ai-create-epic.md`, `ai-create-feature.md`, `ai-design-experiment.md`
- `commands/quality/ai-regression-check.md`, `ai-release-readiness.md`, `ai-review.md`
- `commands/task/ai-clarify-task.md`, `ai-discover.md`

Это кандидат на отдельную проверку, не доказательство, что агент их не читает. Каталог
`commands/**/*.md` входит в поставку целиком. Слэш-команды генерируются отдельно: в полной
установке 14 файлов в `.claude/commands/`.

Валидаторы, которых нет в гейтах, командах, CI-джобах и пути дочки по имени, при этом вызываются
тестами основного набора. Снимать их — снимать то, что CI уже гоняет. Часть parent-only
валидаторов (`validate_ai_first_*`) не едет в `.ai/managed`, но их зовёт установщик из дерева кита
при `ai-ops validate` и смоуке обновления.

Дублей уже проведённых модулей, которые можно снять без потери отдельной проверки, замер не нашёл.
Ранее снятые дубли (`artifact_reality_check`, `session_watch` и соседние) в поставке уже отсутствуют.

## 3. След установки

Реальная установка с `origin/main` в пустой репозиторий:

| Профиль | Файлы в истории проекта | Строки | Managed-файлы | Workflow |
|---|---|---|---|---|
| полный | 813 | 127552 | 715 | 12 |
| минимальный | 269 | 34161 | 231 | 0 |
| разница | 544 | 93391 | 484 | 12 |

Managed полного профиля = объявленный `managed_set` 713 плюс `.checksums.json` и `.provenance.json`.

Шаблоны поставки совпадают с 1282 файлами; фильтр runtime оставляет 713. Отсекается 569
parent-only файлов: `qualification/` 433, `ai_ops_kit/` 128, `containers/` 3, `registry/` 2,
`schemas/` 2, `context/` 1. В установленной копии этих путей нет. `validate_*` в полной установке
34, в минимальной 2. Непоставляемые parent-only валидаторы в managed не просочились.

README называет около 805 / 263 файлов. Это внутри уже существующего допуска 15% у
`tests/integration/test_install_footprint.py`. Числа README этим срезом не обновлялись.

Что ещё едет, хотя в дочке не доказан отдельный runtime-вызов по имени файла: 14 командных процедур
из списка выше, плюс прозаический слой `agents/`, `templates/`, `workflows/`, который поставка
включает как слой агента, а не как вызываемый модуль.

## 4. Почему на этом срезе ничего не снималось

Безопасный первый срез требует, чтобы проверка или файл были неиспользуемыми либо полностью
повторёнными другой обязательной проверкой, чтобы имена обязательных проверок и защита
Windows/macOS/выпуска/мутаций остались, и чтобы возврат дубля ловил тест.

Этого нет ни у одного оставшегося повтора:

- `pipeline-e2e (3.12)` повторяет контракты основного набора на том же Linux и том же Python, но
  остаётся обязательным контекстом, идёт на черновике PR и объявлен частью матрицы совместимости.
  Комментарий групп CI прямо оставляет совместимостные джобы полными. Сузить его набор — смена
  политики, не снятие неиспользуемой проверки.
- `pipeline-e2e (3.13)` — другая версия Python.
- Windows и macOS повторяют имена тестов на другой ОС. Снимать их — снимать платформенную защиту.
- `uv-pilot`, `jsts-ast`, `container-smoke` и typing-пробы `lint` совпадают именами, но исполняют
  то, что основной набор в обычном окружении пропускает или не собирает так же.
- Событийные проверки заголовка PR и DCO в `pr-smoke` основной набор без флагов события не исполняет.
- `docs` и `shell-quality` pytest не повторяют.
- Припаркованный `security_review_cascade` снимать нельзя.
- 14 командных файлов без точного вызывающего пути ещё не доказаны неиспользуемыми.

Первый срез, который станет безопасным только после отдельного решения владельца: перестать
гонять полный `tests/contracts/` в `pipeline-e2e (3.12)` на готовом PR, оставив уникальный
`bootstrap_probe`, матрицу 3.13, черновое покрытие и обязательное имя джобы. Пока такого решения
нет, набор не сужается.

Обязательные проверки, релизный полный гейт, мутационный гейт, Windows, macOS и CI пуша в `main`
для дочерних шаблонов этим замером не менялись. `VERSION`, `CHANGELOG.md`, защита ветки и
`planning/plan.yaml` не трогались.
