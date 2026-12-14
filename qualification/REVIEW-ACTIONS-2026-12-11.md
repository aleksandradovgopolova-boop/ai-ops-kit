# Действия по ревью AI Ops Kit · 11.12.2026

Источник: `ai-ops-kit-review-2026-12-11.md` (ревизия кита `4dfb95f0`, dashboard-kit `6537ee8a`).

## Решение

Итерация 1 (§8 ревью) — три P0. Когорта child-value (#1243) отдельно; приёмка owner-delegated после merge в дочке.

| P0 | Смысл | Статус |
|---|---|---|
| Приёмка файла | Сообщение «CSV» ≠ содержимое файла; skill + проверка дочки + static-html evidence | **готово**: дочка [#108](https://github.com/aleksandradovgopolova-boop/dashboard-kit/pull/108) → `3e8d1344`; parent [#1733](https://github.com/aleksandradovgopolova-boop/ai-ops-kit/pull/1733) → `5143ecc3` |
| Доверенная поставка | validate/record/update: pin version+SHA, verify≠write, отзыв в коде (#1647) | **готово**: [#1737](https://github.com/aleksandradovgopolova-boop/ai-ops-kit/pull/1737) → `6e5f8028` (19:16 МСК) |
| Восстановление ревью | rebase #1702; одна assignment → один результат; empty turn / resume | **влито**: [#1702](https://github.com/aleksandradovgopolova-boop/ai-ops-kit/pull/1702) → `6fc59366` (19:11 МСК). Живая приёмка empty-turn (900s) — отдельный follow-up |

## Итерация 2

| Тема | Статус |
|---|---|
| Прореживание status-dashboard | **готово**: [#1739](https://github.com/aleksandradovgopolova-boop/ai-ops-kit/pull/1739) → `0e498e13` |
| Метки спорных T0 в журнале | **готово**: [#1740](https://github.com/aleksandradovgopolova-boop/ai-ops-kit/pull/1740) → `51d308e7` |
| bootstrap `--minimal` | **готово**: [#1741](https://github.com/aleksandradovgopolova-boop/ai-ops-kit/pull/1741) → `6ece5cbe` |
| Пакетный журнал событий | PR [#1742](https://github.com/aleksandradovgopolova-boop/ai-ops-kit/pull/1742): `ai_ops_kit/devtools/child_value_events.py` |
| A/B/C инструкций | отложено (лабораторный протокол #1403/#1244) |

## Измеримость когорты (§2)

До новых расчётов ускорения: три спорные длительности dashboard-kit (#101/#103/#104) **помечены** «требует сверки» в журнале; T0 не переписан. Delivery-метка = merge SHA+время из GitHub.
