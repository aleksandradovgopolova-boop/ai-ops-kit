# Действия по ревью AI Ops Kit · 11.12.2026

Источник: `ai-ops-kit-review-2026-12-11.md` (ревизия кита `4dfb95f0`, dashboard-kit `6537ee8a`).

## Решение

Берём в работу **итерацию 1** по таблице §8 ревью — три параллельных P0. Когорта child-value (#1243) продолжается отдельно; приёмка по-прежнему owner-delegated после merge в дочке.

| P0 | Смысл | Статус |
|---|---|---|
| Приёмка файла | Сообщение «CSV» ≠ содержимое файла; усилить skill + проверку дочки + static-html evidence | дочка [#108](https://github.com/aleksandradovgopolova-boop/dashboard-kit/pull/108) → `3e8d1344` (17:24 МСК); parent [#1733](https://github.com/aleksandradovgopolova-boop/ai-ops-kit/pull/1733) CI |
| Доверенная поставка | validate/record/update: pin SHA, verify≠write, отзыв (#1647) | воркер `Trusted kit delivery` |
| Восстановление ревью | #1702 уже открыт (dirty vs main); живая приёмка после rebase | следующий слот после P0 приёмки |

Отложено на итерацию 2: пакетный журнал, прореживание status-dashboard, minimal bootstrap, A/B/C инструкций.

## Измеримость когорты (§2)

До новых расчётов ускорения: три спорные длительности dashboard-kit (#101/#103/#104) помечать «требует сверки»; T0 не переписывать. Delivery-метка = merge SHA+время из GitHub.