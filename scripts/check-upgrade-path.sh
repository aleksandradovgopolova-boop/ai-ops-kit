#!/usr/bin/env bash
# Обновление версия -> версия: САМЫЙ ЧАСТЫЙ сценарий дочки, не проверенный ничем (аудит 19.08.2026).
#
# ЗАЧЕМ. `check-clean-install.sh` проверяет установку С НУЛЯ. Но с нуля дочка ставится один раз, а
# обновляется каждый день: `ai-ops-update.yml` включён по умолчанию. Именно на этом пути и жили
# самые дорогие находки поля:
#   F-030 — правило «закрытая работа живёт в history» приехало к дочкам БЕЗ миграции, и после
#           обновления `./ai-ops next` отказывался отвечать, печатая по ошибке на каждую работу;
#   F-032 — точка входа обновлялась на релиз позже кита;
#   гейт отставания — репозиторий с 15.08 лгал о своей версии: объявлена 3.36.10, установлена
#           3.36.12, содержимое разошлось на 49 файлов.
# Каждая из них ломала не установку, а ОБНОВЛЕНИЕ — и ни одна проверка кита туда не смотрела.
#
# ЧТО ИМЕННО ПРОВЕРЯЕТСЯ: ставим ПРЕДЫДУЩИЙ выпуск, обновляем до текущего дерева и требуем, чтобы
# после обновления дочка отвечала на вопросы владельца, версия и содержимое сходились, а файлы
# ВЛАДЕЛЬЦА остались нетронутыми.
#
# КРИТЕРИЙ — успешный код И РАБОТА (тот же урок, что в check-clean-install): команда, которая
# ничего не делает, возвращает 0 и выглядит успехом; текст ошибки тоже не означает успеха.
# ПРОВЕРКА УМЕЕТ КРАСНЕТЬ — ЗАМЕРЕНО, А НЕ ОБЪЯВЛЕНО (19.08.2026). Зелёная проверка ничего не
# значит, пока не показано, что она ловит то, ради чего написана. Два мутанта, оба убиты:
#   1. `bump_child_config` перестаёт обновлять версию (класс F-032, «копия лжёт о себе»)
#      -> FAIL на шаге 3/4;
#   2. `deliver_assets` правит файл владельца
#      -> «UPGRADE-PATH FAIL: обновление изменило файл владельца src/app.ts».
# Реестр `quality/mutation-probes.yaml` сюда не подходит: он целится в pytest-тесты, а это
# отдельный прогон в чистом окружении — тот же образец, что `check-clean-install.sh`.
set -euo pipefail

KIT="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

export PYTHONDONTWRITEBYTECODE=1
unset PYTHONPATH || true

fail() {
  echo "UPGRADE-PATH FAIL: $*" >&2
  exit 1
}
note() { echo "OK  $*"; }

# ------------------------------------------------------------------ 1. с какой версии обновляемся
# Предыдущий выпуск берём из тегов САМОГО репозитория, а не вписываем числом: вписанное устаревает
# на следующем релизе и проверка начинает мерить не то.
CURRENT="$(tr -d '[:space:]' <"$KIT/VERSION")"
# Базой берём НОВЕЙШИЙ релизный тег репозитория. Прежде отсюда исключался тег текущей версии, но
# после намеренной чистки истории на stable (2026-09-08) единственный тег — v4.0.0, и он равен
# текущему номеру: рабочее дерево ушло вперёд на десятки коммитов при том же номере, поэтому
# обновление с v4.0.0 ПЕРЕ-ДОСТАВЛЯЕТ весь managed-слой (равная версия — не понижение). Пусто = ни
# одного релизного тега (а такого быть не должно — на stable остаётся минимум v4.0.0).
PREV_TAG="$(git -C "$KIT" tag --list 'v[0-9]*' --sort=-v:refname | head -1 || true)"
[ -n "$PREV_TAG" ] || fail "в репозитории нет ни одного релизного тега vX.Y.Z — не от чего обновляться (после чистки истории на stable должен остаться минимум v4.0.0)"
if [ "$PREV_TAG" = "v${CURRENT}" ]; then
  note "обновляем ${PREV_TAG} -> ${CURRENT} (рабочее дерево ушло вперёд при том же номере — пере-доставка managed-слоя)"
else
  note "обновляем ${PREV_TAG} -> ${CURRENT} (рабочее дерево)"
fi

# Копия кита на предыдущем теге. `git archive` вместо клона: нужен слепок файлов, а не история.
mkdir -p "$WORK/kit-prev"
git -C "$KIT" archive "$PREV_TAG" | tar -x -C "$WORK/kit-prev"
[ -f "$WORK/kit-prev/installer/ai_ops.py" ] || fail "в теге $PREV_TAG нет установщика"

# ------------------------------------------------------------------ 2. дочка с файлами ВЛАДЕЛЬЦА
mkdir -p "$WORK/child/src"
printf 'export const answer = 42\n' >"$WORK/child/src/app.ts"
printf '{"name":"demo","version":"0.1.0"}\n' >"$WORK/child/package.json"
git -C "$WORK/child" init -q .
git -C "$WORK/child" config user.email ci@example.com
git -C "$WORK/child" config user.name ci
git -C "$WORK/child" add -A
git -C "$WORK/child" commit -qm init
OWNER_SHA_BEFORE="$(shasum "$WORK/child/src/app.ts" | cut -d' ' -f1)"

cd "$WORK/child"
python3 "$WORK/kit-prev/installer/ai_ops.py" init . >"$WORK/init.log" 2>&1 \
  || {
    tail -30 "$WORK/init.log" >&2
    fail "установка предыдущего выпуска не прошла"
  }
git add -A && git commit -qm "ai-ops init $PREV_TAG"
note "установлен $PREV_TAG"

INSTALLED_BEFORE="$(python3 -c "import yaml;print(yaml.safe_load(open('.ai-ops.yaml'))['parent']['installed_version'])")"
[ -n "$INSTALLED_BEFORE" ] || fail "конфиг дочки без installed_version"

# ------------------------------------------------------------------ 3. ОБНОВЛЕНИЕ
# `--in-place`: путь CI. Политика `pr` уводит обновление в ветку, и это правильно для владельца, но
# здесь нам нужно проверить САМО обновление, а не механизм его доставки (его проверяет отдельно
# `test_installer`).
#
# МАЖОР-ПЕРЕХОД требует ОСОЗНАННОГО `--force`: guard `allowed_version_range` НАМЕРЕННО не даёт
# major авто-обновлять дочку (breaking-изменение — решение владельца, не побочный эффект). Здесь
# моделируем документированный путь major-обновления (MIGRATION_GUIDE_4.0.md): при смене мажора
# обновляемся с `--force`, при минор/патч — как обычно.
PREV_MAJOR="${PREV_TAG#v}"
PREV_MAJOR="${PREV_MAJOR%%.*}"
CUR_MAJOR="${CURRENT%%.*}"
# #1649: обновление идёт из рабочего дерева кита, а не с тега выпуска — осознанно.
UPDATE_FLAGS=(--in-place --allow-untagged)
if [ "${CUR_MAJOR}" -gt "${PREV_MAJOR}" ]; then
  UPDATE_FLAGS=(--in-place --force --allow-untagged)
  note "major-переход ${PREV_MAJOR}.x -> ${CUR_MAJOR}.x: обновление с --force (осознанный major)"
fi
python3 "$KIT/installer/ai_ops.py" update "${UPDATE_FLAGS[@]}" >"$WORK/update.log" 2>&1 \
  || {
    tail -40 "$WORK/update.log" >&2
    fail "обновление вернуло ненулевой код"
  }
grep -q . "$WORK/update.log" || fail "обновление ничего не напечатало — код возврата не показатель"
note "обновление прошло: $(head -1 "$WORK/update.log" | cut -c1-70)"

# ------------------------------------------------------------------ 4. версия и содержимое сошлись
INSTALLED_AFTER="$(python3 -c "import yaml;print(yaml.safe_load(open('.ai-ops.yaml'))['parent']['installed_version'])")"
[ "$INSTALLED_AFTER" = "$CURRENT" ] \
  || fail "после обновления конфиг объявляет $INSTALLED_AFTER, а пакет $CURRENT — копия лжёт о себе (класс F-032)"
note "объявленная версия сошлась с пакетом: $INSTALLED_AFTER"

python3 .ai/managed/ai_ops_kit/validation/ai_managed_checksums.py verify >"$WORK/drift.log" 2>&1 \
  || {
    tail -20 "$WORK/drift.log" >&2
    fail "целостность managed-слоя после обновления нарушена"
  }
note "целостность managed-слоя: сошлась"

# ------------------------------------------------------------------ 5. дочка ОТВЕЧАЕТ владельцу
# Ровно то, что сломала F-030: после обновления `next` отказывался отвечать. Требуем непустой
# вывод И успешный код возврата. Все четыре вызова ниже требуют 0: next/status/model
# возвращают 1 при недостоверном ответе, doctor — при проблемах диагностики установки.
# Это отказ upgrade-гейта, а не допустимый успех (docs/api/public-surface.md, exit_codes).
answers() {
  local label="$1"
  shift
  local out rc
  out="$("$@" 2>&1)" && rc=0 || rc=$?
  if [ "$rc" -ne 0 ]; then
    printf '%s\n' "$out" | tail -20 >&2
    fail "$label: команда завершилась с кодом $rc после обновления"
  fi
  [ -n "${out//[[:space:]]/}" ] || fail "$label: пустой вывод после обновления"
  case "$out" in
    *"Traceback"*)
      printf '%s\n' "$out" | tail -20 >&2
      fail "$label: трейсбек после обновления"
      ;;
  esac
  note "$label: $(printf '%s' "$out" | head -1 | cut -c1-64)"
}

answers "ai-ops next" python3 .ai/managed/ai_ops_kit/cli/ai_ops_cli.py next .
answers "ai-ops status" python3 .ai/managed/ai_ops_kit/cli/ai_ops_cli.py status .
answers "ai-ops model" python3 .ai/managed/ai_ops_kit/cli/ai_ops_cli.py model .
answers "doctor" python3 "$KIT/installer/ai_ops.py" doctor

# ------------------------------------------------------------------ 6. файлы ВЛАДЕЛЬЦА не тронуты
OWNER_SHA_AFTER="$(shasum "$WORK/child/src/app.ts" | cut -d' ' -f1)"
[ "$OWNER_SHA_BEFORE" = "$OWNER_SHA_AFTER" ] \
  || fail "обновление изменило файл владельца src/app.ts"
[ -f "$WORK/child/package.json" ] || fail "обновление удалило файл владельца package.json"
note "файлы владельца не тронуты"

echo "UPGRADE-PATH OK: $PREV_TAG -> $CURRENT — дочка отвечает, версия сошлась, владелец не задет"
