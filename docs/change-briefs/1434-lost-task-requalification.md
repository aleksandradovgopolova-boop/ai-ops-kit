# #1434 — утрата состояния и новая квалификация

Результат: утраченная локальная задача получает проверяемое `lost_not_accepted`, после чего оператор явно сохраняет новую постановку с lineage; прежняя приёмка не восстанавливается.

Затрагиваемые пути: orphan Git worktree → read-only capture → полный CAS под common/request locks → immutable loss receipt → derived coordination view → явный canonical intake → журнал/commit новой постановки → обычные load/run/review/gates.

Инварианты: прежние claim/runtime/history/branch/index/config неизменны; accepted=false, models=0; отсутствующее состояние не синтезируется; без явного receipt штатные guards прежние. Финальный commit создаётся последним, частичный исход требует reconcile известной операции.

Failure modes: чужая/живая задача; подмена fingerprint/receipt; прерывание записи; повтор создаёт второй request; derived статус попадает в сырой реестр.

Доказательство: реальные Git linked-worktree fixtures, positive capture/apply/intake; fail-closed owner/locks/CAS/tamper/reappearance; side-effect proof неизменности bytes/modes/refs/index; interruption/reconcile каждого write; обычные lifecycle regression и CLI/docs/layer checks.

Не входит: live takeover, модели, история прежней приёмки, обход security gates, продуктовый UI, actual recovery рабочего проекта. Административный capture/apply первого среза — POSIX; обычные Windows hooks не меняются.
