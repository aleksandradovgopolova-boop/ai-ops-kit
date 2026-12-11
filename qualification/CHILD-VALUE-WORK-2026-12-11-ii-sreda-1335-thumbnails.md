# Когорта primary — work 3 из 24: ii-sreda #1335 (миниатюры материалов)

Третья включённая работа; срез пункта **4** обхода 02.12 ([#1335](https://github.com/Proektnyy-ofis/ii-sreda/issues/1335)).

## До T0

| Поле | Значение |
|---|---|
| **work_id** | `cv-2026-12-11-ii-sreda-1335-thumbnails` |
| **cohort** | primary / ii-sreda |
| **protocol_version** | CHILD-VALUE-PROTOCOL v2 |
| **дата регистрации** | 2026-12-11 |
| **Дочка** | Proektnyy-ofis/ii-sreda |
| **исходный SHA** | `4ffbb7fe0a8ad0f240f827fd636ddebfcf5fa4ee` (main после #1433) |
| **Запрос** | #1335 п.4 — серые заглушки вместо миниатюр на карточках «Материалы» |
| **Тип / сложность** | fix / small–extended (зависит от причины: URL, CDN, компонент) |
| **Приёмка** | на сетке материалов видны миниатюры или осмысленный fallback не «серый квадрат» |
| **historical_match** | unmatched |

## T0

**2026-12-11T09:15:00Z** — автономное продолжение когорты (без ожидания окна приёмки work 2).

## События

| ISO | Событие |
|---|---|
| 2026-12-11T09:15:00Z | T0; старт work 3 |
| 2026-12-11T~09:25Z | PR https://github.com/Proektnyy-ofis/ii-sreda/pull/1434 ([ii-sreda work 3 thumbnails](bc-3d1bde1f-74f0-5ef1-9711-ed6a32149a18)); lazy-load fix MaterialThumbnail |
| 2026-12-11T~09:45Z | Worker thumbnails упал на `beforeSubmitPrompt` (managed hook без no-op); merge поручен [Ii-sreda merge 1434](bc-2b9e71a9-abbd-54dd-bb50-53f37b82f39a) |
| 2026-12-11T~09:55Z | **T_delivered** — #1434 squash в main `74740f1f` ([Ii-sreda merge 1434](bc-2b9e71a9-abbd-54dd-bb50-53f37b82f39a); self-hosted test + e2e-app + локальные тесты 6/6) |
| 2026-12-11T09:55:00Z | **T_useful** — owner-delegated (#1335 п.4, evidence #1434 / main `74740f1f`) |