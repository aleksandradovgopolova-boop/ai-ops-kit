#!/usr/bin/env python3
"""child_doctor.py — диагностика установки СИЛАМИ САМОЙ ДОЧКИ, без клона кита рядом.

ПОВОД — ЗАМЕР (аудит 19.08.2026). `./ai-ops doctor` в подключённом репозитории отвечал:

    Команда 'doctor' обслуживает сам кит, а его исходник рядом не найден.
    Укажите, где он лежит: AI_OPS_HOME=/путь/к/ai-ops-kit ./ai-ops doctor

Сообщение честное, а возможности нет: `installer/ai_ops.py` в поставку НЕ едет (он обновляет сам
кит, и ставить его в дочку значило бы дать ей себя же обновлять). Практическое следствие для
основы, на которую должны опираться чужие команды: **чтобы диагностировать свою установку, они
обязаны воспроизвести раскладку каталогов автора** — клон по пути `~/ai-ops-kit` или
`AI_OPS_HOME`. Второй человек и вторая машина этого не имеют.

ЧТО ЗДЕСЬ И ЧЕГО ЗДЕСЬ НЕТ — граница названа, а не размыта.

Дочка может проверить всё, что видно ИЗНУТРИ неё: зоны, целостность managed-слоя, заполненность
конфига, каркасы направления и плана, рабочие проверки child-валидатора, наличие точки входа.
Дочка НЕ может проверить то, для чего нужен сам пакет: свежа ли установленная версия относительно
источника, из выпуска ли она поставлена, есть ли `.pth`-пояс в окружении разработчика кита. Эти
пункты здесь не имитируются и не молчат — они называются как «нужен кит рядом», потому что
«не проверено» и «в порядке» — разные ответы, и путать их здесь дороже всего.

ВТОРОЙ ПРАВДЫ НЕ ЗАВОДИМ. Полный `doctor` установщика остаётся единственным полным; этот модуль
покрывает его child-подмножество и говорит, чего в подмножестве нет.
"""
from __future__ import annotations

import json
import re
import os
import subprocess
import sys
from pathlib import Path

import yaml

from ai_ops_kit.lifecycle import project_session

PKG = next((_p for _p in Path(__file__).resolve().parents if (_p / "VERSION").is_file()),
           Path(__file__).resolve().parents[2])

ZONES = ("managed", "project", "custom", "generated", "runtime")
_VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(?:[.-][0-9A-Za-z.-]+)?$")

# Отозванные выпуски (#1647 / trusted delivery). Список — константа в коде, НЕ registry-файл:
# правка release-claims.yaml в одном PR с кодом ломает parallel-safety, а отдельный yaml
# поднимал бы потолок поставки. Пустой frozenset — норма; добавлять версию в том же релизе,
# который несёт отзыв. Child-CI зовёт assert_not_revoked с PYTHONPATH=доверенный пин.
REVOKED_RELEASES: frozenset[str] = frozenset()
# Пример: frozenset({"4.15.0"})


# ─── Пин доставки кита (#1647): SHA/VERSION/отзыв — в ЭТОМ модуле, без нового файла поставки ─

def load_revoked(revoked: frozenset[str] | set[str] | None = None) -> set[str]:
    """Множество отозванных версий (по умолчанию — REVOKED_RELEASES этого модуля)."""
    return set(REVOKED_RELEASES if revoked is None else revoked)


def assert_not_revoked(version: str, revoked: frozenset[str] | set[str] | None = None) -> None:
    ver = version.strip().lstrip("v")
    if ver in load_revoked(revoked):
        raise RuntimeError(
            f"выпуск v{ver} отозван (ai_ops_kit.lifecycle.child_doctor.REVOKED_RELEASES) — "
            "поставка отказана"
        )


def verify_kit_checkout(kit_root: Path, expected_version: str) -> str:
    """Сверить VERSION и exact-tag; вернуть полный SHA. Несовпадение — fail-closed."""
    root = Path(kit_root)
    expected = expected_version.strip().lstrip("v")
    if not _VERSION_RE.fullmatch(expected):
        raise ValueError(f"ожидалась версия вида X.Y.Z, получено: {expected_version!r}")
    actual = "".join((root / "VERSION").read_text(encoding="utf-8").split())
    if actual != expected:
        raise RuntimeError(f"VERSION кита {actual!r} не совпадает с объявленной {expected!r}")
    tag = subprocess.run(
        ["git", "-C", str(root), "describe", "--tags", "--exact-match"],
        capture_output=True, text=True, timeout=30, check=False,
    )
    if tag.returncode == 0 and tag.stdout.strip() and tag.stdout.strip() != f"v{expected}":
        raise RuntimeError(f"тег checkout {tag.stdout.strip()!r} не совпадает с v{expected}")
    sha_run = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        capture_output=True, text=True, timeout=30, check=False,
    )
    if sha_run.returncode != 0:
        raise RuntimeError(f"не удалось получить SHA кита: {sha_run.stderr.strip()}")
    sha = sha_run.stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise RuntimeError(f"ожидался полный SHA (40 hex), получено: {sha!r}")
    return sha


def kit_cache_key(version: str, sha: str) -> str:
    ver = version.strip().lstrip("v")
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError(f"в ключе кэша нужен полный SHA, получено: {sha!r}")
    return f"v{ver}-{sha}"


def assert_kit_cache_matches(cache_root: Path, expected_version: str, expected_sha: str) -> None:
    root = Path(cache_root)
    if not root.is_dir():
        raise RuntimeError(f"кэша нет: {root}")
    sha = verify_kit_checkout(root, expected_version)
    if sha != expected_sha:
        raise RuntimeError(f"кэш {root} содержит {sha}, ожидался пин {expected_sha} — отказ")

# ЗАМЕЧАНИЕ — НЕ ОТКАЗ (правка 19.08.2026, поймано сквозным тестом пути владельца).
# Первая редакция возвращала 1 на ЛЮБОЙ несошедшийся пункт, и свежая установка сразу давала
# ненулевой код: `project.name` в ней по построению ещё заготовка. Полный `doctor` установщика так
# не делает и говорит «Работать можно, но есть замечания» — смешивать «кит сломан» и «допишите имя
# проекта» значит обесценить оба ответа.
# Блокирует только то, после чего кит НЕ РАБОТАЕТ; остальное — замечание, видимое и не мешающее.
BLOCKING = {"зона managed", "версия установленной копии", "точка входа ./ai-ops",
            "ai_managed_checksums", "validate_ai_ops_child", "проектное подключение Claude/Codex",
            "установка завершена", "слой Claude Code доставлен"}

# #1634: отметку ставит `init` в начале и снимает в конце. Осталась — установка прервана.
INSTALL_IN_PROGRESS = ".ai/runtime/install-in-progress"
LINT_HOOK_MARKER = "ai-ops-kit:lint-hook"      # = installer/lint_hook_setup.MARKER

# Пункты, которых в child-подмножестве нет, и почему. Список ОБЪЯВЛЕН, а не подразумевается:
# молчаливое отсутствие пункта неотличимо от пройденного пункта.
NEEDS_THE_KIT = {
    "версия против источника": "сравнить установленную версию с пакетом можно только имея пакет",
    "происхождение установки": "из выпуска или из рабочей ветки — знает источник, не копия",
    "пояса путей импорта": "проверяются в окружении, где стоит кит, а не в дочке",
}


def _zone_state(root: Path) -> list:
    out = []
    for z in ZONES:
        p = root / ".ai" / z
        out.append({"check": f"зона {z}", "ok": p.is_dir(),
                    "detail": "" if p.is_dir() else "каталог отсутствует"})
    return out


def _run_validator(root: Path, name: str, *args, target: str = None) -> dict:
    """Запустить шипнутый валидатор ПРОЦЕССОМ — так же, как это делает CI дочки.

    Импортом звать нельзя: валидаторы двурежимны и рассчитаны на запуск процессом (зона-исключение
    в AGENTS.md). Плюс процесс изолирует падение: сбой одного валидатора не уносит весь отчёт.
    """
    script = root / ".ai" / "managed" / "ai_ops_kit" / "validation" / f"{name}.py"
    if not script.is_file():
        return {"check": name, "ok": None, "detail": "валидатор не поставлен — проверить нечем"}
    try:
        # ЦЕЛЬ У ВАЛИДАТОРОВ РАЗНАЯ, И ЭТО НЕ МЕЛОЧЬ: `ai_managed_checksums verify` ждёт каталог,
        # где лежит `.checksums.json` (то есть `.ai/managed`), остальные — корень репозитория.
        # Первая редакция подавала всем корень, и на ИСПРАВНОЙ установке проверка целостности
        # краснела «нет .checksums.json» — ложный красный из собственной ошибки вызова.
        # #1642: вывод валидатора — UTF-8 в обе стороны, независимо от кодировки локали и
        # PYTHONIOENCODING человека (cp1251 у ребёнка и UTF-8 у родителя роняли doctor).
        r = subprocess.run([sys.executable, str(script), *args, target or str(root)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=120, cwd=str(root), env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    except (OSError, subprocess.SubprocessError) as e:
        return {"check": name, "ok": None, "detail": f"не запустился ({type(e).__name__}: {e})"}
    tail = (r.stdout + r.stderr).strip().splitlines()
    return {"check": name, "ok": r.returncode == 0,
            "detail": tail[-1][:200] if tail else f"код {r.returncode}, вывод пуст"}


# #678: валидаторы формы РЕАЛЬНЫХ политик дочки, проведённые к живому пути. Раньше форму AFP/KLP
# сверял только parent-CI по примерам кита — форму политики САМОЙ дочки не проверял никто (built≠wired).
# Оба теперь едут в поставку (RUNTIME_VALIDATORS) и зовутся ПРОЦЕССОМ (слой-инвариант: рантайм не
# импортит validation). Advisory: политика опциональна (deny-by-default при отсутствии), поэтому
# замечание о форме НЕ входит в BLOCKING и doctor не роняет — проверяем только существующий файл.
_POLICY_FORM_VALIDATORS = (
    (".ai/policies/access-filter.yaml", "validate_access_filter"),
    (".ai/policies/key-lifecycle.yaml", "validate_key_lifecycle"),
)


def _policy_form_checks(root: Path) -> list:
    """Сверить форму РЕАЛЬНЫХ политик дочки валидаторами, которые раньше не звал никто у дочки (#678).
    Только существующие файлы: отсутствие политики легально (deny-by-default), это не замечание."""
    out = []
    for rel, vname in _POLICY_FORM_VALIDATORS:
        if (root / rel).is_file():
            c = _run_validator(root, vname, target=str(root / rel))
            c["check"] = f"{vname} ({rel})"
            out.append(c)
    return out


def _layer_checks(root: Path) -> list:
    """#1634: то, что обещает установка, на месте. Без этого doctor был зелёным при пустом слое."""
    unfinished = (root / INSTALL_IN_PROGRESS).is_file()
    out = [{"check": "установка завершена", "ok": not unfinished,
            "detail": "прервана — повторите `ai-ops setup <путь>`: он доведёт установку" if unfinished else ""}]
    try:
        cfg = yaml.safe_load((root / ".ai-ops.yaml").read_text(encoding="utf-8")) or {}
        lint = (cfg.get("standard") or {}).get("lint_hook", True) if isinstance(cfg, dict) else True
    except (OSError, yaml.YAMLError, AttributeError) as exc:
        # Что обещано, решает конфиг; не прочитан — «не проверено», а не «в порядке» и не «провал».
        return out + [{"check": "слой Claude Code доставлен", "ok": None,
                       "detail": f"не запустился: не прочитан .ai-ops.yaml: {exc}"}]
    problems = []
    skills = root / ".claude" / "skills"
    if not skills.is_dir() or not any(skills.iterdir()):
        problems.append(".claude/skills: навыки кита не доставлены")
    if (lint.lower() if isinstance(lint, str) else lint) not in (False, 0, "off", "false", "no", "disabled"):
        try:
            doc = json.loads((root / ".claude" / "settings.json").read_text(encoding="utf-8"))
            groups = (doc.get("hooks") or {}).get("PostToolUse") or []
            if doc.get("disableAllHooks") is True:
                problems.append(".claude/settings.json: хуки отключены")
            elif LINT_HOOK_MARKER not in json.dumps(groups, ensure_ascii=False):
                problems.append(".claude/settings.json: нет хука линта при правке (standard.lint_hook включён)")
        except (OSError, ValueError, AttributeError):
            problems.append(".claude/settings.json: нет или не читается — хуки кита не подключены")
    out.append({"check": "слой Claude Code доставлен", "ok": not problems,
                "detail": "; ".join(problems) + ("; повторите `./ai-ops update --in-place`" if problems else "")})
    return out


def assess(child_root) -> dict:
    """Отчёт о состоянии установки. -> dict.

    `ok` у пункта: True — сошлось, False — не сошлось, **None — не проверено**. Третье значение
    существует намеренно: «не смогли проверить» не сворачивается в «в порядке» (тот же инвариант,
    что `unknown != not_changed` в модели контуров и `unavailable != 0` в учёте стоимости).
    """
    root = Path(child_root).resolve()
    checks = []
    managed = root / ".ai" / "managed"

    if not managed.is_dir():
        return {"schema_version": 1, "kind": "ChildDoctorReport", "root": str(root),
                "installed": False, "checks": [],
                "not_covered": NEEDS_THE_KIT,
                "verdict": "кит в этот репозиторий не установлен (нет .ai/managed)"}

    checks += _zone_state(root)

    ver = (managed / "VERSION")
    checks.append({"check": "версия установленной копии", "ok": ver.is_file(),
                   "detail": ver.read_text(encoding="utf-8").strip() if ver.is_file()
                   else "файл VERSION не поставлен"})

    entry = root / "ai-ops"
    checks.append({"check": "точка входа ./ai-ops", "ok": entry.is_file(),
                   "detail": "" if entry.is_file() else "обёртка отсутствует — подсказки кита не исполнимы"})

    checks.append(_run_validator(root, "ai_managed_checksums", "verify", target=str(managed)))
    checks.append(_run_validator(root, "validate_ai_ops_child"))
    checks.append(_run_validator(root, "validate_child_config_filled"))
    checks += _policy_form_checks(root)
    checks += _layer_checks(root)
    try:
        team_required = project_session.required(root)
    except OSError as exc:
        checks.append({"check": "проектное подключение Claude/Codex", "ok": None,
                       "detail": f"не запустился: не прочитан .ai-ops.yaml: {exc}"})
    except (yaml.YAMLError, AttributeError, TypeError, ValueError) as exc:
        checks.append({"check": "проектное подключение Claude/Codex", "ok": False,
                       "detail": f"некорректный .ai-ops.yaml: {exc}"})
    else:
        if team_required:
            problems = project_session.configuration_problems(root)
            checks.append({"check": "проектное подключение Claude/Codex", "ok": not problems,
                           "detail": "; ".join(problems) or "файлы целы; доверие runtime ещё не проверено"})

    auto = release_decision(root)
    checks.append({"check": "автовыпуск", "ok": True,
                   "detail": {True: "включён", False: "выключен"}.get(
                       auto, "не решено — спросите участника команды: ./ai-ops auto-release yes|no")})

    bad = [c for c in checks if c["ok"] is False]
    blockers = [c for c in bad if c["check"] in BLOCKING]
    unknown = [c for c in checks if c["ok"] is None]
    if blockers:
        verdict = (f"работать нельзя: {len(blockers)} — "
                   + "; ".join(c["check"] for c in blockers[:3]))
    elif bad:
        verdict = f"работать можно, но есть замечания: {len(bad)}"
    elif unknown:
        verdict = f"работать можно; не проверено пунктов: {len(unknown)} — это не «в порядке»"
    else:
        verdict = "установка в порядке по тем пунктам, которые видны изнутри репозитория"
    return {"schema_version": 1, "kind": "ChildDoctorReport", "root": str(root),
            "installed": True, "checks": checks, "not_covered": NEEDS_THE_KIT,
            "blocking": [c["check"] for c in blockers], "verdict": verdict}


def render(report: dict) -> str:
    lines = []
    if not report.get("installed"):
        return report["verdict"]
    mark = {True: "✓", False: "✗", None: "?"}
    for c in report["checks"]:
        d = f" — {c['detail']}" if c.get("detail") else ""
        lines.append(f"{mark[c['ok']]} {c['check']}{d}")
    lines.append("")
    lines.append(report["verdict"])
    lines.append("Чего эта проверка НЕ покрывает (нужен сам кит рядом):")
    for k, v in report["not_covered"].items():
        lines.append(f"  · {k}: {v}")
    return "\n".join(lines)


def check_update_source(root, installer) -> tuple[int, str]:
    package = Path(installer).resolve().parents[1]
    try:
        target = (package / "VERSION").read_text(encoding="utf-8").strip()
        cfg = yaml.safe_load((Path(root) / ".ai-ops.yaml").read_text(encoding="utf-8"))
        installed = cfg["parent"]["installed_version"]
        versions = (target, installed)
        if not all(isinstance(v, str) and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", v) for v in versions):
            raise ValueError("ожидались версии Кита вида X.Y.Z")
    except (OSError, KeyError, TypeError, ValueError, yaml.YAMLError) as exc:
        return 2, f"Не удалось сверить версии для {package}: {exc}"
    revision = "неизвестен"
    if (package / ".git").exists():
        try:
            git = subprocess.run(["git", "-C", str(package), "rev-parse", "--verify", "HEAD"],
                                 capture_output=True, text=True, timeout=5)
            if git.returncode == 0:
                revision = git.stdout.strip()
        except (OSError, subprocess.TimeoutExpired) as exc:
            revision = f"неизвестен ({exc})"
    source = f"Источник обновления: {package}, версия {target}, коммит {revision}"
    try:
        # Отзыв — из КОДА доверенного пакета (не registry): parallel-safety + без нового файла.
        pin_mod = Path(package) / "ai_ops_kit" / "lifecycle" / "child_doctor.py"
        if pin_mod.is_file():
            import importlib.util
            spec = importlib.util.spec_from_file_location("_trusted_delivery_pin", pin_mod)
            mod = importlib.util.module_from_spec(spec) if spec else None
            if spec and spec.loader and mod is not None:
                spec.loader.exec_module(mod)
                mod.assert_not_revoked(target)
            else:
                assert_not_revoked(target)
        else:
            assert_not_revoked(target)
    except RuntimeError as exc:
        return 2, f"{source}\n{exc}"
    available, current = (tuple(map(int, v.split("."))) for v in versions)
    if available < current:
        return 2, (f"{source}\nУстановлен Кит {installed}. Обновление до {target} привело бы к откату. "
                   "Укажите AI_OPS_HOME или обновите ~/ai-ops-kit.")
    return 0, source


# ─── Автовыпуск — решение участника команды, а не кита (#1548) ───────────────────────────────
# Workflow ai-ops-release.yml ставится выключенным: тег и GitHub Release выходят от имени проекта,
# включать их молча нельзя. Кит СПРАШИВАЕТ после установки и обновления, пока в .ai-ops.yaml нет
# release.enabled; ответ записывает `./ai-ops auto-release yes|no`. Запись правит конфиг построчно
# (комментарии владельца целы) и отказывает, если кроме release.enabled изменилось бы что-то ещё.
# Живёт здесь, а не отдельным модулем: работает силами дочки в любом профиле и не растит поставку.
RELEASE_CONFIG = ".ai-ops.yaml"
RELEASE_QUESTION = (
    "Собирать выпуски проекта автоматически? Когда в main приходит новая версия (VERSION, package.json, "
    "pyproject.toml или Cargo.toml) без тега, CI прогонит сборку и тесты и сам поставит тег vX.Y.Z "
    "с описанием из CHANGELOG.md. Не прошла проверка — тега нет. "
    "«Да» — ./ai-ops auto-release yes, «нет» — ./ai-ops auto-release no (больше не спрошу).")
RELEASE_ANSWERS = {"yes": True, "да": True, "on": True, "no": False, "нет": False, "off": False}


def release_decision(root) -> bool | None:
    """True/False — решено; None — не решено (поля нет) или конфиг не читается."""
    try:
        cfg = yaml.safe_load((Path(root) / RELEASE_CONFIG).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError, UnicodeError):
        return None
    value = (cfg.get("release") or {}).get("enabled") if isinstance(cfg, dict) else None
    return value if isinstance(value, bool) else None


def release_offer(root) -> str | None:
    """Вопрос, если решения ещё нет и дочка установлена. -> текст | None."""
    if not (Path(root) / RELEASE_CONFIG).is_file() or release_decision(root) is not None:
        return None
    return RELEASE_QUESTION


def _with_enabled(text: str, value: bool) -> str:
    flag = "true" if value else "false"
    lines = text.splitlines(keepends=True)
    start = next((i for i, line in enumerate(lines) if re.match(r"release:\s*(#.*)?$", line.rstrip("\r\n"))), None)
    if start is None:
        sep = "" if not text or text.endswith("\n") else "\n"
        return f"{text}{sep}release:\n  enabled: {flag}\n"
    end = start + 1
    while end < len(lines) and (not lines[end].strip() or lines[end][:1] in " \t#"):
        end += 1
    for i in range(start + 1, end):
        m = re.match(r"(\s+)enabled:\s*[^#\r\n]*?(\s*#.*)?(\r?\n)?$", lines[i])
        if m:
            lines[i] = f"{m.group(1)}enabled: {flag}{m.group(2) or ''}{m.group(3) or ''}"
            return "".join(lines)
    newline = "\r\n" if lines[start].endswith("\r\n") else "\n"
    lines.insert(start + 1, f"  enabled: {flag}{newline}")
    return "".join(lines)


def _without_enabled(text):
    data = yaml.safe_load(text) or {}
    if isinstance(data, dict) and isinstance(data.get("release"), dict):
        data["release"] = {k: v for k, v in data["release"].items() if k != "enabled"}
    if isinstance(data, dict) and not data.get("release") and "release" in data:
        data.pop("release")                     # пустой блок и отсутствие блока — одно и то же
    return data


def record_release(root, value: bool) -> str:
    path = Path(root) / RELEASE_CONFIG
    before = path.read_bytes()
    text = before.decode("utf-8")
    new = _with_enabled(text, value)
    # Кроме release.enabled не меняется ничего — иначе отказ (например, `release: {…}` в одну строку:
    # второй блок `release:` молча перекрыл бы первый вместе с настройками владельца).
    if _without_enabled(new) != _without_enabled(text) or sum(
            1 for line in new.splitlines() if re.match(r"release\s*:", line)) > 1:
        raise ValueError(f"разметку release в {RELEASE_CONFIG} не удалось править безопасно — впишите "
                         f"release.enabled: {'true' if value else 'false'} вручную")
    path.write_bytes(new.encode("utf-8"))
    if release_decision(root) is not value:
        path.write_bytes(before)
        raise ValueError(f"не удалось записать release.enabled в {RELEASE_CONFIG} — файл оставлен как был")
    return ("Автовыпуск включён: release.enabled: true. Закоммитьте .ai-ops.yaml — с этого коммита в main "
            "новая версия без тега будет проверена и выпущена." if value else
            "Автовыпуск выключен: release.enabled: false. Больше не спрошу; включить — ./ai-ops auto-release yes.")


def auto_release_cli(root, args) -> tuple[int, str, object]:
    """`./ai-ops auto-release [yes|no]` -> (код, текст, поток). Печатает единственный print в main()."""
    root = Path(root)
    if not (root / RELEASE_CONFIG).is_file():
        return 2, f"нет {RELEASE_CONFIG} в {root} — кит здесь не установлен", sys.stderr
    if not args:
        state = release_decision(root)
        return 0, {True: "Автовыпуск включён.", False: "Автовыпуск выключен."}.get(state, RELEASE_QUESTION), sys.stdout
    answer = str(args[0]).lower()
    if answer not in RELEASE_ANSWERS:
        return 2, "Использование: ./ai-ops auto-release [yes|no]", sys.stderr
    try:
        return 0, record_release(root, RELEASE_ANSWERS[answer]), sys.stdout
    except (OSError, UnicodeError, ValueError) as exc:
        return 1, f"ОШИБКА: {exc}", sys.stderr


def main(argv):
    # #1642: ✓/✗ нет в cp1251 — вывод в канал на русской Windows ронял doctor UnicodeEncodeError.
    # Кодировку не меняем (консоль человека её ждёт), непредставимый символ заменяется.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    if len(argv) == 4 and argv[1] == "--check-update-source":
        code, message = check_update_source(argv[2], argv[3])
        stream = sys.stderr
    elif len(argv) >= 3 and argv[1] == "--auto-release":
        code, message, stream = auto_release_cli(argv[2], argv[3:])
    else:
        root = next((arg for arg in argv[1:] if not arg.startswith("-")), ".")
        rep = assess(root)
        code = 1 if rep.get("blocking") else 0
        message = json.dumps(rep, ensure_ascii=False, indent=2) if "--json" in argv else render(rep)
        stream = sys.stdout
    print(message, file=stream)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv))
