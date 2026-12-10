# Возобновление полевого набора child-value

**Дата:** 10.12.2026 (МСК).  
**Решение владельца:** снята пауза от 10.11.2026; полевые наблюдения по протоколу v2 снова ведутся.

## Что не меняется

- Протокол: [CHILD-VALUE-PROTOCOL-2026-10-05.md](CHILD-VALUE-PROTOCOL-2026-10-05.md), карточка [CHILD-VALUE-JOURNAL-TEMPLATE.md](CHILD-VALUE-JOURNAL-TEMPLATE.md), экономика [#1276](ACCEPTED-WORK-ECONOMICS-PROTOCOL-2026-10-09.md).
- Когорта: до **24** новых работ (целевой баланс **12+12** в **ii-sreda** и **ai-ops-cockpit**); минимум **20**, не менее **10** в каждой дочке.
- Период набора: **28 календарных дней** от первого зарегистрированного **T0** по когорте (не от этой даты).
- Работы parent-репозитория кита **не входят** в основную когорту дочек (как и раньше в [журнале ии-среды](CHILD-VALUE-JOURNAL-2026-10-06.md)); допускаются только как **exploratory** с явным stratum.

## Состояние на возобновление

| Дочка | Когорта (зарегистрировано / завершено) | Примечание |
|---|---|---|
| ii-sreda | 0 / 0 | Журнал подготовлен 06.10.2026; T0 когорты ещё не было |
| ai-ops-cockpit | 0 / 0 | Обновление до общей версии Kit с v4.9.2 — предусловие общей когорты (протокол) |
| Exploratory | 1 (ii-sreda #1143/#1146) | Не в основной когорте; см. [interim JSON](child-value-interim-2026-10-16.json) |

Машиночитаемый снимок interim: `qualification/child-value-interim-2026-10-16.json` (status `insufficient_observations`, `recruitment_started_at`: null).

## Следующий шаг исполнения

1. До **T0** первой включённой работы в дочке — запись в журнале (запрос, приёмка, outcome, Kit SHA, исполнитель/runtime).
2. Параллельно: согласовать обновление **cockpit** до той же опорной версии Kit, что и **ii-sreda**, если когорта остаётся общей.
3. Parent dogfood (Grok/Cursor на ai-ops-kit) — отдельная exploratory-карточка [KIT-GROK-DOGFOOD-2026-12-10.md](KIT-GROK-DOGFOOD-2026-12-10.md), не увеличивает счётчик 12+12.

Связь с планом: work `child-value-twenty-real-works` (#1243), milestone `m4-owner-use-and-child-value`.