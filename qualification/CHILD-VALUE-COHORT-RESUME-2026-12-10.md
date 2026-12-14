# Возобновление полевого набора child-value

**Дата:** 10.12.2026 (МСК).  
**Решение владельца:** снята пауза от 10.11.2026; полевые наблюдения по протоколу v2 снова ведутся.

**11.12.2026 — автономный контур:** когорту **не блокировать** на 24h fix-window; после доставки (merge в дочке) координатор фиксирует `T_useful` по чеклисту issue + evidence PR/CI (`owner-delegated`), владелец может уточнить ретро.

## Что не меняется

- Протокол: [CHILD-VALUE-PROTOCOL-2026-10-05.md](CHILD-VALUE-PROTOCOL-2026-10-05.md), карточка [CHILD-VALUE-JOURNAL-TEMPLATE.md](CHILD-VALUE-JOURNAL-TEMPLATE.md), экономика [#1276](ACCEPTED-WORK-ECONOMICS-PROTOCOL-2026-10-09.md).
- Когорта: до **24** новых работ (целевой баланс **12+12** в **ii-sreda** и второй дочке); минимум **20**, не менее **10** в каждой.
- **11.12.2026:** вторая дочка для набора — **`aleksandradovgopolova-boop/dashboard-kit`** вместо ai-ops-cockpit (решение владельца; исторический пул baseline для cockpit остаётся справочным, не цель набора).
- Период набора: **28 календарных дней** от первого зарегистрированного **T0** по когорте (не от этой даты).
- Работы parent-репозитория кита **не входят** в основную когорту дочек (как и раньше в [журнале ии-среды](CHILD-VALUE-JOURNAL-2026-10-06.md)); допускаются только как **exploratory** с явным stratum.

## Состояние на возобновление

| Дочка | Когорта (зарегистрировано / завершено) | Примечание |
|---|---|---|
| ii-sreda | 10 / 10 | Works 1–10 accepted (посл. `a1cf6084` work10 #1446 chip clip) |
| dashboard-kit | 8 / 8 | incl. #110 threshold label (посл. `88682b32`) |
| ai-ops-cockpit | — | Вне текущего набора 12+12 (заменён dashboard-kit 11.12.2026) |
| Exploratory | 1 (ii-sreda #1143/#1146) | Не в основной когорте; см. [interim JSON](child-value-interim-2026-10-16.json) |

Машиночитаемый снимок interim: `qualification/child-value-interim-2026-10-16.json` (status `insufficient_observations` до обновления).

**Окно набора открыто:** `recruitment_started_at` = **2026-12-10T13:53:45Z** (T0 первой включённой работы [ii-sreda #1265](CHILD-VALUE-WORK-2026-12-10-ii-sreda-1265.md)); дедлайн когорты +28 дней от этой метки, если набор не закрыт раньше.

## События волны (пакетный журнал)

С 14.12.2026 факты старта/доставки/приёмки пишутся сразу в
`qualification/child-value-events.jsonl`, а markdown-сводку журнала публикуют
**одним PR за волну** (ревью 11.12 §3). Повтор `work_start` не меняет T0; повтор
факта PR без расхождений — no-op; конфликт помечает метрику «требует сверки».

```bash
python3 -m ai_ops_kit.devtools.child_value_events --path qualification/child-value-events.jsonl \
  record-start --work-id … --request-id … --project … --kit-sha … --at …
python3 -m ai_ops_kit.devtools.child_value_events --path qualification/child-value-events.jsonl \
  record-delivery --work-id … --repo … --pr-number … --kind pr_merged --at … --sha …
python3 -m ai_ops_kit.devtools.child_value_events --path qualification/child-value-events.jsonl render
```

## Следующий шаг исполнения

1. **Work 2:** [карточка](CHILD-VALUE-WORK-2026-12-11-ii-sreda-1335-form-scroll.md) — PR в ii-sreda, затем приёмка.
2. **Work 3+:** сначала дожать срезы **#1335** в ii-sreda; параллельно **dashboard-kit** — update Kit, затем первая включённая work.
3. Баланс **12+12**: ii-sreda ↔ dashboard-kit (не cockpit).
4. Parent dogfood — [KIT-GROK-DOGFOOD-2026-12-10.md](KIT-GROK-DOGFOOD-2026-12-10.md), exploratory, вне 12+12.

Связь с планом: work `child-value-twenty-real-works` (#1243), milestone `m4-owner-use-and-child-value`.