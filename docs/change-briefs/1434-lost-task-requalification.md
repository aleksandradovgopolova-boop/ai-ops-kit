# #1434 — утрата состояния и новая квалификация

Результат: утраченная локальная задача получает проверяемое `lost_not_accepted`, после чего оператор явно сохраняет новую постановку с lineage; прежняя приёмка не восстанавливается.

Затрагиваемые пути: orphan Git worktree → read-only capture → полный CAS под common/request locks → immutable loss receipt → derived coordination view → явный canonical intake → журнал/commit новой постановки → обычные load/run/review/gates.

Инварианты: прежние claim/runtime/history/branch/index/config неизменны; accepted=false, models=0; отсутствующее состояние не синтезируется; без явного receipt штатные guards прежние. Финальный commit создаётся последним, частичный исход требует reconcile известной операции.

Failure modes: чужая/живая задача; подмена fingerprint/receipt; прерывание записи; повтор создаёт второй request; derived статус попадает в сырой реестр.

Доказательство: реальные Git linked-worktree fixtures, positive capture/apply/intake; fail-closed owner/locks/CAS/tamper/reappearance; side-effect proof неизменности bytes/modes/refs/index; interruption/reconcile каждого write; обычные lifecycle regression и CLI/docs/layer checks.

Не входит: live takeover, модели, история прежней приёмки, обход security gates, продуктовый UI, actual recovery рабочего проекта. Административный capture/apply первого среза — POSIX; обычные Windows hooks не меняются.

## Исправление двух P1 независимого review c4a610a5

Оставшийся commit без исходного intake journal не должен превращать allocated task
в ordinary: все guards учитывают commit и временный commit как evidence; утраченный
intent не синтезируется. SIGKILL внутри atomic create task/pointer разрешает explicit
reconcile только при точных именах, bytes, mode и доказанной паре hardlink с
canonical leaf. Временные файлы сохраняются; чужое/изменённое состояние блокирует
до записи. Проверки: красные 5 real-process regressions, затем positive recovery
четырёх seams и negative preservation для подмен/ссылок/режимов.

## Исправление настоящих fast-2 отказов #1708

Повторены оба красных CI-сценария: selector conservatively выбирает full из-за
нового coordination-read → intake/CLI → dynamic nightly-review → conftest ребра;
новые fixture сами статические. Чтение loss/journal не должно импортировать
intake/controller. Чистые marker/evidence/commit проверки опускаются в store,
обычный load вызывает свой intake validator напрямую. Migration store использует
собственный read-phase и bounded Git root primitive вместо обратного импорта
project_session; normalization/errors/timeout/barrier сохраняются.

Четыре новых child runtime файла требуют учтённого роста file budget: замеры
штатного init на d3fa и94, дата, точные файлы и их роли; минимальный строгий предел,
без запаса, изменения volume/19-package/700-line потолков и без изменения selector.
Доказательство: прежний affected-selector снова affected с ненулевым scanner scope;
loss/recovery + migration/prepared/Windows/read-phase регрессии и бюджетные guards.

Дополнительный R3: retained loss receipt своего runtime/session не позволяет
ordinary task, если пропала вся allocation-пара и удалён lineage. Оба отсутствующих
документа — unknown; восстановление не синтезируется. Later ordinary сохраняется
только после целого committed allocation и того же accepted record. Fixture
prepared-update явно доставляет и session_migration_store при overlay текущего
project_session поверх git archive HEAD, чтобы не собирать несовместимые версии.

## Исправление R4: статус не заменяет фактическую квалификацию

Сквозной путь: canonical finalize/run → accepted task → explicit `loss qualify`
→ canonical `_verify` под прежними locks → qualification intent/receipt/commit
последним → ordinary intake. Этот seal относится только к новой задаче;
старый loss receipt навсегда `accepted=false`. Вызов не принимает success/verdict
от caller и не запускает процесс или модель. Он закрепляет hash-bound accepted
record и bounded evidence, включая сохранённый model-completion report.

Failure modes: status-only без execution; failed/stale evidence; чужая
root/session или удалённый lineage; неизвестный/частичный/подменённый seal;
прерывание до/после atomic link. После известного intent explicit
`qualify-reconcile` использует тот же operation/request ID и снова вызывает
canonical verify до commit. Полный seal проверяет historical task/evidence и
model completion без замораживания будущих source/HEAD/refs/index. Отсутствие seal
не разрешает ordinary replacement, даже если task вручную помечена accepted.

Доказательство: исходный RED status-only; controlled real fixture process →
verify → seal → ordinary → source/HEAD/refs/index edits; no extra process calls;
реальные SIGKILL до/после link всех трёх документов и same-ID reconcile;
negative preservation. Fixture не является живой приёмкой двух аккаунтов.

Eligibility P1 независимого review e141: отсутствующий retained old index
недопустим уже при old identity, а не сохраняется как null. Missing-index
регрессия проверяет refusal до journal и неизменность old/common bytes/modes;
штатный positive capture/apply/intake сохраняется. Контракт не расширяется.
