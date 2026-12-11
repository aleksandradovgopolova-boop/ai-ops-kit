# Утрата локальной задачи: прекращение без приёмки и новая квалификация

Experimental CLI первого среза работает на POSIX. Обычные Windows hooks и intake
не требуют этого пути. Он не восстанавливает принятую задачу, не подтверждает
личность человека, не является ApprovalRecord и не разрешает обход gates.

## Когда применим

Сохранились общий Git, единственная сырая запись active-work, точная copy-claim,
именная ветка, её commit, index и admin linked worktree. Сам `.git` утраченной
рабочей папки, её `active.json` и JSON прежнего request отсутствуют. Владелец,
машина и UID совпадают, PID известен и завершён. Прежние AGENTS/config/managed
могут отсутствовать: это unknown, они не восстанавливаются. CAS включает полные
source/config/managed/index действующего target и только реально сохранившийся
footprint прежней папки. Генерируемые `node_modules`/Python cache не входят в
source proof; они не считаются сохранёнными зависимостями или старой приёмкой.
В source proof учитывается Git stage0 alias mode120000: только нормализованная относительная ссылка
на отслеживаемый обычный файл того же checkout. Сохраняются отпечаток текста/режим ссылки и
отпечаток её цели; оба входят в CAS и лимит чтения. Родители и листья открываются
без следования ссылкам, идентичность ссылки, цели и повторно открытых родителей проверяется до/после чтения. Внешние,
неотслеживаемые, висячие, цепочечные, foreign/hardlink/oversize цели и подмена во
время чтения блокируются. Это не разрешение ссылок для config/admin/runtime/claims:
их fingerprint остаётся строгим. Отсутствующий старый source остаётся unknown.
Новая квалификация проверяет зависимости по своему lockfile заново. Одного завершённого PID мало:
оператор обязан установить отсутствие writers и объявить исключительное окно.
Стандартные raw claim не содержат runtime. В capture он честно помечен
`operator-declared-from-owner-evidence`: оператор сверяет его с доверенным
сохранённым handoff/планом; это не восстановленное hook evidence. Owner session,
машина, UID и admin/claim измеряются. Если состояние живо, принадлежит другому
владельцу, неизвестно или противоречит
этим условиям, команда отказывает. Она не вызывает `finish` и не удаляет claim.

## Операция

Команды выполняет владелец из доверенного установленного Кита. `REPO` —
действующий checkout того же общего Git; `OLD` — прежняя orphan-папка. Значения
`RUNTIME`, `SESSION`, `REQUEST` берутся из сверенного исходного состояния,
`SNAPSHOT` — новый приватный файл вне проекта. Не публикуйте его: он содержит
локальные пути и хэши исходников и конфигурации, хотя сами payload не копируются.

```sh
python3 -m ai_ops_kit.cli.project_session loss capture --project "$REPO" \
  --old-root "$OLD" --runtime "$RUNTIME" --session "$SESSION" --request "$REQUEST" \
  --snapshot "$SNAPSHOT" --quiescent-window
python3 -m ai_ops_kit.cli.project_session loss apply --project "$REPO" \
  --snapshot "$SNAPSHOT" --snapshot-sha256 "$SNAPSHOT_SHA256" --quiescent-window
```

Capture ничего не записывает в проект. В приватный snapshot CLI пишет один новый
файл. Полный CAS перед apply проверяет source, managed/config, runtime, admin,
index, все refs и общий реестр/claims. Блокировки совпадают с canonical registry и
old request/preparation/migration locks. Это кооперативная защита; она не способна
остановить произвольный внешний редактор, поэтому окно оператора обязательно.

Apply создаёт только новый common-sidecar `ai-ops/session-loss/<request>/`:
immutable `intent.json`, `receipt.json`, затем `commit.json` последним. Итог
`lost_not_accepted`, `accepted=false`, `models=0`. Старые bytes, modes, claim,
runtime/history, branch/index и настройки сохраняются. Team view проецирует старую
запись как `superseded` с причиной `lost_not_accepted`, никогда `done`;
`persist_reconciliation` не записывает эту проекцию обратно в сырой реестр.

Ошибка/обрыв требует установить исход операции. Не повторяйте apply. Только для
известного intent и нового окна:

```sh
python3 -m ai_ops_kit.cli.project_session loss reconcile --project "$REPO" \
  --request "$REQUEST" --quiescent-window
```

Reconcile проверяет известный intent, включая полные временные bytes после SIGKILL
до atomic link; capture повторно не создаётся. Повреждённый или неоднозначный
временный intent не используется. Созданные lock-файлы — инфраструктура, они не
подменяют неизвестный прежний runtime. Если запись
осталась частичной или повреждённой, обычная координация закрывается с отказом.
Никакого автоматического rollback старой истории или переиздания request нет.

## Новая постановка

Создайте обычным Git новый исправный checkout того же common repository. Не
восстанавливайте `.git` прежней папки ради обхода. Нужны прежние runtime/session и
новый дословный пользовательский запрос, разрешающий продолжение. В новом checkout
должны быть штатно установленный Кит и исправная конфигурация. `RECEIPT` и его
SHA256 берутся из результата apply. Поддержан явный initial intake Codex:

```sh
printf '%s' '{"prompt":"Дословная новая постановка"}' | \
  python3 -m ai_ops_kit.cli.project_session loss intake --project "$NEW" \
    --runtime codex --session "$SESSION" --after-loss "$RECEIPT" \
    --receipt-sha256 "$RECEIPT_SHA256" --quiescent-window
```

Используется общий canonical fresh-task constructor. Новый UUID, prompt, binding
и structured lineage фиксируются в immutable `intake-intent.json` ДО создания
новой task JSON и pointer; `intake-commit.json` создаётся последним. Lineage
содержит старый request/candidate и точный digest loss receipt. Старые spec, review,
execution и verification не наследуются. Затем выполняется обычный `run`, gates и
независимое review новой задачи. Административный exit 0 означает только успешную
операцию; это не workflow acceptance и не готовность результата.

При обрыве ни обычный load, ни новый intake не чинят pointer молча. В новом окне:

```sh
python3 -m ai_ops_kit.cli.project_session loss intake-reconcile --project "$NEW" \
  --after-loss "$RECEIPT" --receipt-sha256 "$RECEIPT_SHA256" --quiescent-window
```

Reconcile использует только заранее выделенный ID и payload, отвергает изменённый
source/config до commit и чужие файлы. Повтор после commit читает ту же задачу;
второй request не создаётся. SIGKILL внутри atomic create task JSON или pointer
оставляет временные файлы: reconcile допускает только точные bytes/mode выделенных
файлов с частными UUID-именами; пара hardlink допустима только с соответствующим
canonical leaf. Временные файлы сохраняются, чужие или изменённые блокируют запись.
Один оставшийся intake commit без исходного intent закрывает guards с отказом,
даже если у task удалён lineage; утраченный journal автоматически не создаётся.
Последующие законные refs, строки новых задач и index
новой рабочей папки не заморожены прежним CAS. Старые claim/row/branch, исходники,
receipt и отсутствие старых JSON продолжают проверяться: подмена или появление
старой задачи приводит к отказу. Проверки fixture не заменяют живую приёмку.

## Закрепление проверенной новой квалификации

После реального штатного исполнения/finalize и успешного `verify` той же новой
задачи агент явно выполняет:

```sh
python3 -m ai_ops_kit.cli.project_session loss qualify --project "$NEW" \
  --runtime codex --session "$SESSION" --after-loss "$RECEIPT" \
  --receipt-sha256 "$RECEIPT_SHA256" --quiescent-window
```

Команда берёт текущую именно allocated task под common/request/migration locks и
сама вызывает canonical verify: требуются фактическое execution, checked files
и применимый model-completion report. Передать success/verdict параметром нельзя.
Ручного `status=accepted` недостаточно. Команда не выполняет процесс или модель.
Она сохраняет immutable `qualification-intent.json` с новым operation ID, точным
request ID, digests loss/intake, accepted task и bounded evidence, затем
`qualification-receipt.json` и `qualification-commit.json` последним.

Выход `status=verified_qualification`, `accepted=true` относится только к новой
квалификации. `models=0` — число вызовов модели самой административной командой,
а не характеристика уже исполненной задачи. Прежний loss receipt остаётся
`lost_not_accepted`, `accepted=false`, `models=0` навсегда. Успех операции не
подтверждает доставку результата или живую приёмку независимых аккаунтов.

До целого seal ordinary replacement запрещён. Неизвестные, изменённые или
частичные документы/временные файлы не исправляются обычным load/intake. После
обрыва сначала установите исход, затем используйте известную операцию:

```sh
python3 -m ai_ops_kit.cli.project_session loss qualify-reconcile --project "$NEW" \
  --runtime codex --session "$SESSION" --after-loss "$RECEIPT" \
  --receipt-sha256 "$RECEIPT_SHA256" --quiescent-window
```

Без единственного известного intent команда отказывает; новый operation/request
не создаётся. До commit снова выполняется canonical verify, поэтому stale
execution/source/evidence не закрепляется. Временные файлы после SIGKILL
сохраняются; допустимы только точные bytes/mode/UUID-имена и штатная atomic-link
пара. При подмене команда отказывает до записи. Повтор для полного seal читает
тот же результат, включая после перехода к следующей обычной задаче.

После полного seal новые source, HEAD, refs и index могут законно меняться.
Later guards сверяют исторические accepted task/evidence и сохранённый
model completion, не вызывая verify против уже нового checkout binding.
Исторические task и evidence надо сохранять: их утрата или изменение блокирует
продолжение. Это узкий протокол квалификации после loss, не новый способ approval
и не замена обычным gates.
