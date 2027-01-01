# CI Configuration

Здесь — CI самого AI Ops Kit: обязательные проверки PR, наблюдательные проверки и выпуск.
Полный `package-quality` работает на готовом PR; обычный push в main не повторяет этот набор.
Как кит живёт в вашем продукте: [дочерний репозиторий](child-repo.md).

## Обязательные статус-проверки защиты main

Настройка branch protection живёт в GitHub. **Источник истины для обязательных контекстов**
(required status checks) — `quality/required-contexts.yaml`; для точных имён джоб premerge —
`quality/premerge-checks.json`. Валидатор `validate_required_contexts.py` сверяет декларацию
с `.github/workflows/*`: отсутствующая джоба — ошибка, необязательная — предупреждение.

Полный пакетный набор охватывает lint, быстрые и медленные pytest-группы, контракты,
чистую установку, обновление, совместимость Python, security-scan и объём поставки.
Отдельные workflow проверяют данные PR (включая DCO), Windows-хуки и документацию.
Зелёный результат на старом SHA не заменяет проверки итогового head.

### Оговорки по событиям

- Обязательный `package-quality` не гоняется на каждом push в main: обычные PR-гейты
  выполняются до слияния, релизный гейт — по правилам ниже. Для кандидата истории есть
  отдельная ветка `ci/history-cutover-qualification`, сохранены ручной и reusable-входы.
- `security-scan` и `delivered-footprint` выполняются только на PR; `docs / build` —
  также при push в main и вручную.
- `pipeline-e2e` проверяет Python 3.12 и 3.13; в branch protection обязателен контекст 3.12,
  применимый 3.13 проверяется перед слиянием тоже.

## Advisory-гейты (не блокируют слияние)

Эти гейты не внесены в branch protection; перевод в required status checks — решение владельца.
Advisory здесь означает отсутствие блокировки GitHub, а не разрешение игнорировать
применимые проверки перед слиянием (см. [AGENTS.md](https://github.com/aleksandradovgopolova-boop/ai-ops-kit/blob/main/AGENTS.md)).

| Job | Workflow | Статус |
|-----|----------|--------|
| `parallel-safety` | `pr-smoke.yml` | `--strict` (краснеет на PR, смешавшем код с координационным файлом — `planning/plan.yaml`, `history/plan-history.yaml`, `decisions/registry.yaml`, `registry/release-claims.yaml`), не в required — красный виден, но GitHub сам слияние не блокирует |
| `pr-size` | `pr-smoke.yml` | Advisory (без `--strict`): «одна работа = один малый PR», потолки из `quality/pr-budget.yaml`; только печатает отчёт |

Оба job идут только при PR: им нужен дифф против `origin/main`.
`smoke-uv` — отдельный PR-пилот среды; `image-smoke` — контейнерный smoke по применимым
путям. Их результаты не заменяют обязательные проверки.

`smoke-macos` — отдельный наблюдательный workflow. Очередь или отмена до получения runner
не удерживает PR или выпуск и не считается PASS. Реальный обнаруженный дефект оценивают по
риску до поставки. Тайм-аут 10 минут относится к выполнению джобы, а не ожиданию runner.
Обязательный тайм-аут не засчитывается; автоповтор — только при подтверждённой
инфраструктурной отмене до шагов.

## Draft PR

На draft-PR группы `quality (*)`, `smoke`, `windows-team-hook` и `smoke-macos`
пропускаются; остальные применимые jobs (включая lint, чистую установку, совместимость
и документацию) могут выполняться. Группы качества и smoke включаются при
`ready_for_review` или новом non-draft head.

## Nightly (вне пути PR)

Тяжёлое снято с обратной связи каждого PR (замер #462: два теста держали стену — мутационный
гейт ~6 мин и агрегатный bench ~2.5 мин). Nightly работает по расписанию и вручную
(`workflow_dispatch`), не на каждом push в main (решение владельца 16.12.2026) и не блокирует PR.

| Workflow | Job | Когда | Что |
|----------|-----|-------|-----|
| `nightly-quality.yml` | `heavy-gates` | cron ~03:37 UTC, вручную | Мутационный гейт + агрегатный bench (`-m nightly`) |
| `nightly-coverage.yml` | `coverage` | cron ~03:17 UTC, вручную | Покрытие обычных fast/slow/contracts без nightly/release_gate, цели `ai_ops_kit` + `installer`, пол 70%; снято с обязательных 2026-09-03 |

Процент покрытия относится к этому обычному набору; исторические 71% полного набора не являются
его замером. Ошибка теста, отсутствие данных или результат ниже 70% оставляют проверку красной.
Выпуск дополнительно исполняет actual mutation на точном релизном коммите до тега — джобой
`mutation-gate` в трёх частях параллельно (`AI_OPS_MUTATION_SHARD=K/3`).

<a id="release"></a>

## Выпуск

`release.yml` на push в main или вручную: дешёвая джоба `check` сверяет VERSION и наличие тега.
Если выпуск нужен, полный набор `package-quality`
(`full-gate`) не повторяется, если дерево файлов main совпадает с головой PR и фактическим checkout
всех обязательных jobs последнего PR-прогона package-quality. Полный однозначный набор берётся из
`quality/premerge-checks.json`, включая jobs вне матрицы; привязка проверяется по run/attempt/head,
готовым native checkout logs и неизменяемому коммиту (`ai_ops_kit/devtools/release_pr_gate.py`).
Нет доступа к logs, список неполон/неоднозначен или tested tree не подтверждён — `reuse=false`,
штатный полный гейт; доступ автоматически не расширяется. Тег ставит `release` только после успеха полного набора (здесь или в PR на том
же дереве), репетиции в поле и всех частей мутационного гейта. Чтение готовых logs не запускает CI заново.

Веса групп `fast` обновляются по свежему замеру: прогнать набор с `--junitxml` и
`python3 -m ai_ops_kit.devtools.ci_shard refresh отчёт.xml [...]`.

## Слияние

Зелёный PR вливается squash-слиянием (`gh pr merge --squash` / кнопка «Squash and merge»)
после успеха существующих применимых проверок на точном head (оговорка macOS выше).
Кит **не** привязан к GitHub merge queue:
очередь слияния недоступна для личных репозиториев и привязала бы кит к фиче конкретного форджа
(фордж-нейтральный пивот 04.09.2026). Ранее объявленный триггер `merge_group:` в обоих workflow
и его обвязка (draft-фильтр под merge_group, «капкан статусов») сняты — механизм был мёртв, потому
что очередь так и не включалась.

**Дрейф main против итога слияния держит сам кит, на чистом git.** Проблема, ради которой
рассматривалась очередь (гейты меряют ветку PR, а параллельный дрейф main всплывает падением на
СЛЕДУЮЩЕМ PR — footprint main тихо ушёл 490→498 файлов между слияниями), закрыта примитивом
`gate-measures-merge-result`: `ai_ops_kit/gates/merge_preview.py` строит ДЕРЕВО СЛИЯНИЯ base+head
через `git merge-tree --write-tree` (git 2.38+) и меряет объём ИТОГА, а не ветки. Он fail-closed
(не посчитали итог — не зелёный) и не зависит ни от какой фордж-фичи. Пробы — в
`tests/unit/test_merge_preview.py`.

## Локальный запуск

```bash
# Группы package-quality
bash .github/ci-groups/fast-1.sh   # … fast-4.sh
bash .github/ci-groups/selftests-a.sh
bash .github/ci-groups/selftests-m.sh
bash .github/ci-groups/selftests-u.sh
bash .github/ci-groups/selftests-p.sh
bash .github/ci-groups/contracts.sh

# Только тесты
python3 -m pytest tests/ -v
```
