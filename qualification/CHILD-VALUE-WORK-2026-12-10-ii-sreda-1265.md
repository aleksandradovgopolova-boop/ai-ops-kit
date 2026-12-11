# Когорта primary — work 1 из 24: ii-sreda #1265 (RR-SE)

Первая **включённая** работа после снятия паузы 10.12.2026. Открывает 28-дневное окно набора когорты (протокол v2).

## До T0 (зарегистрировано до начала исполнения)

| Поле | Значение |
|---|---|
| **work_id** | `cv-2026-12-10-ii-sreda-1265` |
| **cohort** | primary / ii-sreda |
| **protocol_version** | CHILD-VALUE-PROTOCOL v2 |
| **дата регистрации** | 2026-12-10 (МСК) |
| **Дочка** | Proektnyy-ofis/ii-sreda |
| **исходный SHA дочки** | `8e8e7f22642ec91fa0f8a2d7d7445478c4890fcd` (main) |
| **Запрос / backlog** | `rr-content-search-errors` → GitHub [#1265](https://github.com/Proektnyy-ofis/ii-sreda/issues/1265) |
| **Пользователь** | сотрудник (библиотека материалов, UC-05/07) |
| **Включена** | yes (primary cohort) |
| **Owner-led** | да / **знакомство с Kit:** высокое |
| **Исполнитель** | cloud agent (Cursor/Grok) по поручению владельца |
| **runtime-model-version** | cursor-grok cloud agent |
| **Kit на дочке** | 4.18.3 (из merge #1429 на main) |
| **Тип / сложность** | feature / small (ограниченный UI-срез поиска) |
| **Полезное поведение** | при сбое content-search пользователь видит ошибку, подписанный title/type fallback, retry; запрос и прежние результаты не теряются |
| **Приёмка** | чеклист issue #1265 + RV-09; UI preview согласован до кода |
| **Outcome** | fix-подобный UX: воспроизводимая проверка synthetic failure/retry; окно 24 ч после доставки (default для fix-типа UX) |
| **historical_match** | `unmatched` (подбор historical_work_id — до первого cutoff) |
| **UI approval** | **GRANTED** 10.12.2026 — [UI-PREVIEW-ii-sreda-1265-content-search.md](UI-PREVIEW-ii-sreda-1265-content-search.md) |

## T0

**`2026-12-10T13:53:45Z`** — регистрация карточки и старт фазы «UI preview» (до изменений в `MaterialsPage.tsx`).

## Фаза исполнения (текущая)

**Доставка:** merge #1430 в main ii-sreda (`bd567e64`, 10.12.2026 ~17:40 МСК).

**Окно приёмки (fix-тип):** 24 ч с доставки — чеклист #1265; после него фиксируем `T_useful` / решение владельца.

1. ~~UI preview и merge в ii-sreda~~ — сделано.
2. Журналировать вмешательства при приёмке (если будут).
3. По закрытии окна — outcome и готовность к work 2 когорты.

## События (заполняется по ходу)

| ISO | Событие |
|---|---|
| 2026-12-10T13:53:45Z | T0: enrollment + выбор работы владельцем («любую сам выберешь») |
| 2026-12-10T~14:00Z | UI approval: владелец «ок» на формулировку баннера и «Повторить» |
| 2026-12-10T~14:30Z | Cloud worker [ii-sreda search error UI](bc-9e9e183c-246d-5876-8d9c-f4950bb9c4b9): ошибка AI Ops cwd — задача не принята, PR в ii-sreda нет |
| 2026-12-10T~14:45Z | Повтор: worker [ii-sreda #1265 UI fix](bc-16ed614b-53ed-50a0-b47a-9c137fe1095c), без ai-ops CLI в дочке |
| 2026-12-10T~15:10Z | Тот же сбой `cwd` у [ii-sreda #1265 UI fix](bc-16ed614b-53ed-50a0-b47a-9c137fe1095c) — hook team_session, не код MaterialsPage |
| 2026-12-10T~15:15Z | Фикс в ките: fallback cwd в `project_session` (PR kit); worker [ii-sreda 1265 with hook patch](bc-7710870e-558e-56f4-af64-52c8c97ed180) патчит `.ai/managed` и делает #1265 |
| 2026-12-10T~15:45Z | [ii-sreda 1265 with hook patch](bc-7710870e-558e-56f4-af64-52c8c97ed180): hook в main ii-sreda (`f8d07565`), PR https://github.com/Proektnyy-ofis/ii-sreda/pull/1430 (`Fixes #1265`) |
| 2026-12-10T~17:40Z | #1430 в main ii-sreda — merge владельцем (`bd567e64`, squash, Fixes #1265) |
| 2026-12-10T~14:40Z | **T_delivered** (UTC): доставка в main ii-sreda; старт 24h fix-window |
| 2026-12-11T08:30:20Z | #1431 в main ii-sreda — merge владельцем (`a2b31d67`): managed hook Kit 4.18.3 (cwd + beforeSubmitPrompt) для Cloud |
| | T_useful: — (после окна приёмки #1265) |
| | Продукт: #1430; инфра dogfood: #1431 |