"""Целостность установленной копии: чек-суммы, дрейф managed-слоя, провенанс, снимок/откат footprint, смоук-валидаторы и гейт отставания (lag_report).

Под-хаб установщика (вынесен из монолита `installer/ai_ops.py`). `installer/` — НЕ пакет: модуль
грузит фасад `installer/core.py` ленивым sibling-импортом и проставляет сюда живые глобалы
работающего экземпляра установщика (`_AO_NS`). Глобалы и мелкие хелперы установщика
(`PKG`/`AI_DIR`/`REPO_ROOT`/`MANAGED`/`CHILD_CONFIG`/`CI`, `ChildConfigError`, загрузчики сателлитов
`_plan_merge_setup`/`_ci_setup`/`_child_scaffolding`) читаются через `_ao()`; хаб-функции из ДРУГИХ
под-хабов — через `_core().X` (фасад находит нужный под-хаб). Функции этого же под-хаба зовутся по
имени. Дробление на под-хабы <700 строк держит хаб ниже ратчета размера модуля — монолит не
возрождается одним core.py.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

_HERE = Path(__file__).resolve()
_AO_NS = None


class _AoView:
    """Атрибутный доступ (чтение и запись) к namespace-словарю установщика (`ai_ops.__dict__`)."""
    __slots__ = ("_d",)

    def __init__(self, d):
        object.__setattr__(self, "_d", d)

    def __getattr__(self, name):
        try:
            return self._d[name]
        except KeyError:
            raise AttributeError(name) from None

    def __setattr__(self, name, value):
        self._d[name] = value


def _ao():
    """Модуль установщика через живой экземпляр, хранимый на ФАСАДЕ (`core._AO_NS`) — ЕДИНЫЙ источник
    истины. Своя копия `_AO_NS` замораживалась бы, если бы ссылку на функцию под-хаба кто-то закэшировал
    в обход фасадного `__getattr__` (так делает monkeypatch на фасаде в тестах) — тогда `_load` не
    переставил бы её, и под-хаб читал бы устаревший экземпляр установщика. Фасад же переставляется на
    КАЖДОМ обращении `ai_ops.__getattr__`/`_core()`."""
    if str(_HERE.parent) not in sys.path:
        sys.path.insert(0, str(_HERE.parent))
    import core
    ns = core._AO_NS
    if ns is not None:
        return _AoView(ns)
    import ai_ops
    return ai_ops


def _core():
    """Фасад хаба (installer/core.py) — маршрутизирует к соседним под-хабам."""
    return _ao()._core()


META = {".checksums.json", ".provenance.json", ".update-lock"}


def sha256(p: Path):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _dir_signature(d: Path):
    """Множество {относительный путь: sha256} файлов каталога — для сравнения содержимого."""
    sig = {}
    if d.is_dir():
        for p in sorted(d.rglob("*")):
            if p.is_file():
                sig[p.relative_to(d).as_posix()] = sha256(p)
    return sig


# Что кит ПОСТАВИЛ в прошлый раз: {id навыка: отпечаток каталога}. Без этой записи копию в дочке
# сравнить не с чем, кроме НОВОЙ версии пакета, — и каждый выпуск, менявший навык, читался как
# «локальная правка» в каждой дочке (#1224, ии-среда 4.8.0 -> 4.9.0: в «резервную копию» ушёл текст
# самого кита). Тот же приём, что отпечатки CI-шаблонов (`.ai/runtime/ci-templates.json`): файл
# принадлежит киту, лежит рядом с ними и коммитится — иначе свежий клон снова ничего не знал бы.
# Путь — ОТ ПЕРЕДАННОГО КОРНЯ, не от глобального REPO_ROOT (урок отпечатков CI).
SKILL_PRINTS_REL = ".ai/runtime/skill-prints.json"


def _signature_print(sig: dict) -> str:
    """Один отпечаток на каталог: sha256 от упорядоченного {путь: sha256}."""
    return hashlib.sha256(json.dumps(sig, sort_keys=True).encode("utf-8")).hexdigest()


def _skill_prints(child_root: Path) -> dict:
    p = Path(child_root) / SKILL_PRINTS_REL
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}                                   # битая запись = «не знаю», а не «правили»
    return data if isinstance(data, dict) else {}


def _backup_skill(child_root: Path, sid: str, dst_dir: Path) -> Path:
    backup = child_root / ".ai" / "runtime" / "backups" / "skills" / sid
    if backup.exists():
        shutil.rmtree(backup)
    backup.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(dst_dir, backup)
    return backup.relative_to(child_root)


# У СТАРЫХ УСТАНОВОК ЗАПИСИ НЕТ, а прежний текст навыка — есть: это выпуск кита, который стоит в
# дочке (`installed_version`), и в клоне кита он лежит под тегом `v<версия>`. Сверка идёт по
# идентификаторам объектов git (`ls-tree`), поэтому годится и частичный клон `--filter=blob:none`
# из ai-ops-update.yml. В `.ai/managed/` навыков нет (их нет в `update_policy.managed_set`), так что
# другого источника прежнего текста в дочке не существует. Совпадение с выпуском — доказательство
# «не трогали»; НЕсовпадение правкой НЕ называется: переводы строк при checkout, другой формат
# объектов git — и честная формулировка «не могу отличить» надёжнее ложного «вы правили».
def _release_ref(version):
    """Тег прежнего выпуска в клоне кита (`PKG`) или None, если сверить не с чем."""
    if not version:
        return None
    pkg = Path(_ao().PKG).resolve()
    try:
        top = subprocess.run(["git", "-C", str(pkg), "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        if top.returncode != 0 or Path(top.stdout.strip()).resolve() != pkg:
            return None                             # PKG — не корень клона кита (напр. чужой репозиторий)
        tag = f"v{version}"
        ok = subprocess.run(["git", "-C", str(pkg), "rev-parse", "--verify", "-q", f"{tag}^{{tree}}"],
                            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return tag if ok.returncode == 0 else None


def _git_blob_id(p: Path) -> str:
    data = p.read_bytes()
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def _matches_release(dst_dir: Path, rel_dir: str, ref) -> bool:
    """Копия в дочке побайтно совпадает с каталогом навыка в выпуске `ref`."""
    if not ref:
        return False
    try:
        r = subprocess.run(["git", "-C", str(_ao().PKG), "ls-tree", "-r", "-z", ref, "--", rel_dir + "/"],
                           capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    released = {}
    for rec in r.stdout.decode("utf-8", "replace").split("\0") if r.returncode == 0 else []:
        meta, _, path = rec.partition("\t")
        parts = meta.split()
        if len(parts) == 3 and parts[1] == "blob" and len(parts[2]) == 40:
            released[path[len(rel_dir) + 1:]] = parts[2]
    if not released:
        return False
    here = {k: _git_blob_id(dst_dir / k) for k in _dir_signature(dst_dir)}
    return here == released


def _guard_skill_copy(child_root: Path, sid: str, dst_dir: Path, src_sig: dict, delivered,
                      rel_dir: str = "", release_ref=None):
    """Перед перезаписью: сохранить копию в дочке, если её нельзя считать своей нетронутой.

    Совпадает с новой версией или с тем, что кит поставил в прошлый раз, — перезаписываем молча:
    терять нечего. Разошлась с поставленным — это правка в репозитории: копия + предупреждение.
    Записи о поставке нет (установка старше неё) — сверяем с прежним выпуском кита; совпала —
    молча, иначе отличить правку от прежнего текста кита нельзя: копию сохраняем, но правкой это
    не называем."""
    cur = _dir_signature(dst_dir)
    if cur == src_sig or (delivered is not None and _signature_print(cur) == delivered):
        return
    if delivered is None and _matches_release(dst_dir, rel_dir, release_ref):
        return
    backup = _backup_skill(child_root, sid, dst_dir)
    if delivered is None:
        print(f"навык '{sid}': не могу отличить вашу правку от прежней версии кита — установка "
              f"старше записи о том, что кит ставил. Копию сохранил на всякий случай в {backup} и "
              f"поставил новую версию. Со следующего обновления кит будет различать это сам.")
    else:
        print(f"⚠ навык '{sid}': его правили в репозитории после установки. Вашу версию сохранил "
              f"в {backup}, на её место поставил новую из кита. Свои навыки держите в .ai/custom/ "
              f"— туда кит не пишет.")


def _deliver_selected_skill(src, dst, signature):
    if dst.exists():
        if _dir_signature(dst) != signature:
            raise ValueError(f"существующий навык {dst.name} отличается от поставки")
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    # Materialize outside the runtime discovery directory until the copy is complete.
    with tempfile.TemporaryDirectory(prefix=".skill-delivery-", dir=dst.parent.parent) as tmp:
        staged = Path(tmp) / dst.name
        shutil.copytree(src, staged)
        if _dir_signature(staged) != signature or dst.exists():
            raise ValueError(f"содержимое навыка {dst.name} изменилось при поставке")
        staged.rename(dst)


def sync_skills(child_root: Path, previous_version=None, *, selected=None):
    """Скопировать поставляемые китом скиллы в <child>/.claude/skills/<id>/.
    Скиллы грузятся раннером из .claude/skills/ (registry/runtimes.yaml).
    shipped-скиллы — managed assets: перезаписываются из пакета. Локальную правку НЕ теряем
    молча: копию, разошедшуюся с тем, что кит ПОСТАВИЛ в прошлый раз (`SKILL_PRINTS_REL`),
    сохраняем в .ai/runtime/backups/skills/<id>/ и предупреждаем (кастомные скиллы — в .ai/custom/).
    `previous_version` — выпуск кита, стоявший ДО этого обновления: по нему сверяются навыки старых
    установок, у которых записи ещё нет. Возвращает список синхронизированных id."""
    child_root = Path(child_root)
    synced = []
    prints = _skill_prints(child_root)
    new_prints = dict(prints)
    release_ref = None                              # тег ищем лениво — только если он понадобится
    skills_filter = selected if selected is not None else _core()._surface_filter("skills")   # v3.14.0: репозиторий выбирает, что экспортировать
    for sk in (_core().manifest().get("skills", {}) or {}).get("shipped", []) or []:
        sid = sk.get("id")
        src_path = _ao().PKG / sk.get("path", "")
        src_dir = src_path.parent
        if not sid or not src_dir.is_dir():
            continue
        if skills_filter is not None and sid not in skills_filter:
            continue                                # не в выбранной поверхности — не экспортируем
        dst_dir = child_root / ".claude" / "skills" / sid
        src_sig = _dir_signature(src_dir)
        if selected is not None:
            _deliver_selected_skill(src_dir, dst_dir, src_sig)
        else:
            if dst_dir.exists():
                if sid not in prints and release_ref is None and previous_version:
                    release_ref = _release_ref(previous_version) or ""
                _guard_skill_copy(child_root, sid, dst_dir, src_sig, prints.get(sid),
                                  rel_dir=src_dir.relative_to(_ao().PKG).as_posix(),
                                  release_ref=release_ref or None)
                shutil.rmtree(dst_dir)
            shutil.copytree(src_dir, dst_dir)
        new_prints[sid] = _signature_print(src_sig)
        synced.append(sid)
    if new_prints != prints:                        # повторный прогон файл не трогает
        p = child_root / SKILL_PRINTS_REL
        p.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(new_prints, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        if selected is None:
            p.write_text(text, encoding="utf-8", newline="\n")
        else:
            with tempfile.TemporaryDirectory(prefix=".skill-prints-", dir=p.parent) as work:
                temp = Path(work) / "new.json"
                temp.write_text(text, encoding="utf-8", newline="\n")
                if p.exists():
                    shutil.copymode(p, temp)
                os.replace(temp, p)
    return synced


def installed_version():
    if not _ao().CHILD_CONFIG.exists():
        return None
    return str((_core()._read_child_cfg().get("parent") or {}).get("installed_version", ""))


def detect_drift(root=None):
    if root is None:
        root = _ao().MANAGED
    cs = root / ".checksums.json"
    if not cs.exists():
        return None
    # cross-OS: старые .checksums.json (снятые на Windows) имеют ключи со '\'. Нормализуем
    # к POSIX при чтении — иначе `root / 'a\b'` на POSIX не резолвится и даёт ложный дрейф.
    recorded = {k.replace("\\", "/"): v
                for k, v in json.loads(cs.read_text(encoding="utf-8")).get("files", {}).items()}
    drift = []
    for rel, digest in recorded.items():
        p = root / rel
        if not p.exists():
            drift.append({"path": rel, "kind": "removed"})
        elif sha256(p) != digest:
            drift.append({"path": rel, "kind": "changed",
                          "checksum_expected": digest, "checksum_actual": sha256(p)})
    for p in sorted(root.rglob("*")):
        # Байткод не часть managed-слоя: он появляется от любого запуска и дрейфом не является.
        # Всплыло при переходе групп CI на pytest — прогон создавал __pycache__ внутри
        # тестовой установки, и проверка целостности рапортовала «ДРИФТ (11 файлов)».
        if "__pycache__" in p.parts or p.suffix in (".pyc", ".pyo"):
            continue
        if p.is_file() and p.name not in META and p.name != ".gitkeep":
            rel = p.relative_to(root).as_posix()
            if rel not in recorded and p.name != "README.md" or (rel not in recorded and p.name == "README.md" and rel != "README.md"):
                if rel not in recorded:
                    drift.append({"path": rel, "kind": "added"})
    return drift


def build_diff():
    """Сравнить пакет с установленным managed-слоем."""
    changes = []
    pkg_files = {rel: src for src, rel in _core().managed_set()}
    installed = {}
    if _ao().MANAGED.exists():
        for p in _ao().MANAGED.rglob("*"):
            if p.is_file() and p.name not in META:
                installed[p.relative_to(_ao().MANAGED).as_posix()] = p
    for rel, src in sorted(pkg_files.items()):
        if rel not in installed:
            changes.append({"path": f".ai/managed/{rel}", "action": "add", "reason": "новый managed-файл"})
        elif hashlib.sha256(_core().managed_content(rel, src.read_bytes())).hexdigest() != sha256(installed[rel]):
            changes.append({"path": f".ai/managed/{rel}", "action": "replace", "reason": "обновлён в пакете"})
    for rel in sorted(installed):
        if rel not in pkg_files and rel != "README.md":
            changes.append({"path": f".ai/managed/{rel}", "action": "remove", "reason": "исключён из managed_set"})
    return changes


def write_checksums(root=None):
    if root is None:
        root = _ao().MANAGED
    files = {}
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.name not in META and p.name != ".gitkeep":
            files[p.relative_to(root).as_posix()] = sha256(p)
    doc = {"schema_version": 1, "algorithm": "sha256", "managed_root": root.name, "files": files}
    (root / ".checksums.json").write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    return len(files)


def source_identity(pkg_root=None) -> dict:
    """Откуда кит себя ставит: путь, ветка, коммит и ВЫПУСК ли это. -> dict.

    ПОВОД (наблюдение владельца 14.08.2026). Кит ставился в дочку из локальной копии, стоявшей на
    ЧЕРНОВОЙ ветке, а не на выпуске, — и не сказал об этом ни слова, хотя знает, откуда себя берёт:
    в провенансе стояла литеральная заглушка `git+<ai-ops-kit-repo-url>`. Практическое следствие уже
    случилось: у дочки не оказалось правил игнорирования, и первый же коммит утащил в историю три
    десятка служебных файлов. «Работает и работает» — не оправдание: владелец вправе знать, что у
    него стоит непроверенная версия.
    """
    root = Path(pkg_root or _ao().PKG)
    def _git(*a):
        try:
            r = subprocess.run(["git", "-C", str(root), *a], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
            return r.stdout.strip() if r.returncode == 0 else ""
        except (OSError, subprocess.TimeoutExpired):
            return ""
    sha = _git("rev-parse", "HEAD")
    branch = _git("rev-parse", "--abbrev-ref", "HEAD")
    tag = _git("describe", "--exact-match", "--tags", "HEAD")
    return {"path": str(root), "sha": sha[:12], "branch": branch or None, "tag": tag or None,
            "is_release": bool(tag), "origin": _core().public_git_url(_git("remote", "get-url", "origin"))}


def write_provenance(version, root=None, note=""):
    if root is None:
        root = _ao().MANAGED
    # Локальный путь клона (на Windows — C:\\Users\\<имя>\\AppData\\...) в репозиторий дочки не пишем:
    # это имя пользователя и временный каталог. Происхождение задают origin, sha, ветка и тег.
    src = {k: v for k, v in source_identity().items() if k != "path"}
    doc = {"schema_version": 1, "package": "ai-first-system",
           "source": src.get("origin") or "local-checkout", "source_identity": src,
           "installed_version": version,
           "installed_at": None, "managed_root": ".ai/managed", "presets": [],
           "checksums_file": ".checksums.json",
           "note": note or "Installed/updated by ai-ops CLI."}
    (root / ".provenance.json").write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def restore_managed_from(backup: Path):
    """Атомарно вернуть managed-слой к состоянию backup (rollback)."""
    if _ao().MANAGED.exists():
        shutil.rmtree(_ao().MANAGED)
    shutil.copytree(backup, _ao().MANAGED)


_DEFERRED_ROOT_ENV = "_AI_OPS_DEFERRED_UPDATE_ROOT"


def deferred_update_env(worktree):
    """Область записи вложенного update — только созданное для ветки дерево."""
    env = os.environ.copy()
    env.pop("CODEX_HOME", None)  # prompts владельца не входят в Git-ветку
    env[_DEFERRED_ROOT_ENV] = str(Path(worktree).resolve())
    return env


def _preparing_branch(root):
    return os.environ.get(_DEFERRED_ROOT_ENV) == str(Path(root).resolve())


def asset_inventory(root, refresh_ci=False):
    """Шаг поставки и его footprint объявляются ВМЕСТЕ; delivery и snapshot читают это место."""
    root, core, ao = Path(root), _core(), _ao()
    scaffolding = ao._child_scaffolding()
    pom = (core.manifest().get("session_orchestration") or {}).get("product_operating_model") or {}
    ci = ao._ci_setup()
    ci_paths = [ci._ci_dst(root, name) for name in core.CI_TEMPLATES]
    reg = ao.PKG / "registry" / "artifact-registry.yaml"
    artifacts = (yaml.safe_load(reg.read_text(encoding="utf-8")) or {}).get("artifacts", []) if reg.is_file() else []
    # (report key, action, paths). Нет второго списка footprint в snapshot/restore.
    return [
        ("context_backfilled", lambda: scaffolding._backfill_required_context(root),
         [root / ".ai/project/context" / doc for doc in scaffolding._required_context_docs()]),
        ("ci_workflows", lambda: ci.sync_ci_workflows(root, refresh=refresh_ci),
         ci_paths + [p.with_suffix(p.suffix + ".before-ai-ops-update") for p in ci_paths]
         + [root / core.CI_PRINTS_REL]),
        ("zone_markers", lambda: core.ensure_zone_markers(root),
         [root / ".ai" / zone / "README.md" for zone in core._ZONE_WHY]),
        ("gitignore", lambda: core.ensure_gitignore(root), [root / ".gitignore", root / ".ai/runtime/.gitignore"]),
        ("gitattributes", lambda: core.ensure_gitattributes(root), [root / ".gitattributes"]),
        ("plan_merge_driver", lambda: "deferred" if _preparing_branch(root)
         else ao._plan_merge_setup().ensure_plan_merge_driver(root), []),
        ("entry_point", lambda: core._install_entry_point(root), [root / core.ENTRY_NAME]),
        ("communication_adapter", lambda: core._install_communication_adapter(root), [root / "CLAUDE.md"]),
        ("cursor_runtime_adapter", lambda: core._install_cursor_runtime_adapter(root),
         [root / "AGENTS.md", root / ".cursor" / "rules" / "ai-ops-kit.mdc"]),
        ("team_session", lambda: core.ensure_team_session(root),
         [root / p for p in ("AGENTS.md", "CLAUDE.md", ".claude/settings.json", ".codex/hooks.json")]),
        ("lint_hook", lambda: ao._lint_hook_setup().ensure_lint_hook(root), [root / ".claude/settings.json"]),
        ("codex_lint_hook", lambda: ao._lint_hook_setup().ensure_lint_hook(
            root, runtime="codex", active="codex" in (core._configured_runtimes() or [])),
         [root / ".codex/hooks.json"]),
        ("roadmap_migrated", lambda: scaffolding._migrate_legacy_roadmap(root),
         [root / a["artifact"] for a in scaffolding._migrate_legacy_roadmap(root, dry=True)]),
        ("architecture_migrated", lambda: scaffolding._migrate_legacy_architecture(root), [root / "ARCHITECTURE.md"]),
        ("planning_seeded", lambda: scaffolding._seed_planning_contour(root),
         [root / rel for rel in pom.get("required_repo_artifacts", [])]),
        ("product_layer_seeded", lambda: scaffolding._seed_product_layer(root),
         [root / a["path"] for a in artifacts if a.get("path")]),
    ]


def _footprint_paths():
    root = _ao().REPO_ROOT
    paths = [_ao().MANAGED, root / ".claude/skills", root / ".claude/commands",
             root / ".qwen/commands", root / ".cursor/commands", _ao().AI_DIR / "generated",
             root / SKILL_PRINTS_REL,
             # Миграция 3.36-to-3.37 переносит закрытые работы в историю вне managed.
             root / "planning/plan.yaml", root / "history/plan-history.yaml",
             _ao().AI_DIR / "runtime/backups/skills", _ao().CHILD_CONFIG]
    if os.environ.get("CODEX_HOME"):
        paths.append(Path(os.environ["CODEX_HOME"]).resolve() / "prompts")
    paths += [p for _, _, footprint in asset_inventory(root) for p in footprint]
    # Убираем вложенные области, иначе новый файл внутри восстановленного каталога удалится повторно.
    unique = sorted(set(paths), key=lambda p: (len(p.parts), str(p)))
    return [p for p in unique if not any(parent in unique for parent in p.parents)]


def _merge_driver_config(root, values=None):
    """Только два локальных ключа доставки; чужой config и глобальные настройки не копируются."""
    # Git config общий у linked worktrees. В ветке его нельзя и восстанавливать:
    # между снимком и ошибкой свои настройки мог поменять владелец.
    if _preparing_branch(root) or not (Path(root) / ".git").exists():
        return {}
    out = {}
    for suffix in ("name", "driver"):
        key = f"merge.{_ao()._plan_merge_setup().DRIVER_NAME}.{suffix}"
        args = ["git", "-C", str(root), "config", "--local"]
        if values is None:
            r = subprocess.run(args + ["--null", "--get-all", key], capture_output=True, check=False)
            if r.returncode not in (0, 1):
                raise OSError(f"не прочитан локальный ключ {key}")
            out[key] = r.stdout.decode("utf-8").split("\0")[:-1]
        else:
            r = subprocess.run(args + ["--unset-all", key], capture_output=True, check=False)
            if r.returncode not in (0, 5):
                raise OSError(f"не восстановлен локальный ключ {key}")
            for value in values[key]:
                subprocess.run(args + ["--add", key, value], capture_output=True, check=True)
    return out


def _owner_skill_alias(path, skills_root, shipped_ids, root):
    # sync_skills пишет только в .claude/skills/<shipped id>. Другие прямые псевдонимы
    # остаются нетронутыми; снимок/откат копирует саму ссылку, сохраняя цель владельца.
    if path.parent != skills_root or path.name.rstrip(" .").casefold() in shipped_ids or Path(os.readlink(path)).is_absolute():
        return False
    try:
        target = path.resolve(strict=True)
    except (OSError, RuntimeError):
        return False
    return root in target.parents and target.is_dir()


def _footprint_symlink(paths, *, preserve_owner_skill_aliases=False):
    """Не следовать по ссылкам ни в областях записи, ни среди их родителей в репозитории."""
    root = _ao().REPO_ROOT
    skills_root = root / ".claude/skills"
    shipped_ids = set()
    if preserve_owner_skill_aliases:
        skills = _core().manifest().get("skills") or {}
        shipped_ids = {skill["id"].casefold() for skill in skills.get("shipped") or []
                       if isinstance(skill.get("id"), str)}
    for p in paths:
        candidates = [p] + [parent for parent in p.parents if root in parent.parents]
        link = next((candidate for candidate in candidates if candidate.is_symlink()), None)
        if link is None and p.is_dir():
            link = next((candidate for candidate in p.rglob("*")
                         if candidate.is_symlink()
                         and not (preserve_owner_skill_aliases and p == skills_root
                                  and _owner_skill_alias(candidate, skills_root, shipped_ids, root))), None)
        if link is not None:
            return link
    return None


def snapshot_footprint(dest: Path):
    """Снимок областей inventory, их отсутствовавших родителей и локальных ключей Git.

    Нумерованные backup-пути позволяют сохранять и явно заданный внешний CODEX_HOME/prompts,
    не подставляя абсолютные пути в dest. Фактический manifest передаётся откату в памяти.
    """
    paths = _footprint_paths()
    # Delivery может писать сквозь ссылки. Исключение — прямые локальные псевдонимы
    # навыков владельца, пути которых sync_skills не открывает.
    link = _footprint_symlink(paths + [_ao().AI_DIR / "runtime/last-update-report.json"],
                              preserve_owner_skill_aliases=True)
    if link is not None:
        raise OSError(f"В install footprint есть символическая ссылка: {link}; запись не начата.")
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)
    man = {"paths": {}, "absent_parents": [], "git_config": _merge_driver_config(_ao().REPO_ROOT)}
    for i, p in enumerate(paths):
        existed = p.exists() or p.is_symlink()
        man["paths"][str(p)] = {"existed": existed, "backup": str(i)}
        for parent in p.parents:
            if parent.exists():
                break
            man["absent_parents"].append(str(parent))
        if existed:
            b = dest / str(i)
            b.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(p, b, symlinks=True) if p.is_dir() and not p.is_symlink() else shutil.copy2(p, b, follow_symlinks=False)
    (dest / ".footprint.json").write_text(
        json.dumps(man, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
    return man


def restore_footprint(dest: Path, man: dict):
    """Транзакционный откат всего footprint к снимку: восстановить бывшее, удалить новое."""
    for path, entry in man["paths"].items():
        p = Path(path)
        if p.exists() or p.is_symlink():
            shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink()
        if entry["existed"]:
            b = dest / entry["backup"]
            p.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(b, p, symlinks=True) if b.is_dir() and not b.is_symlink() else shutil.copy2(b, p, follow_symlinks=False)
    _merge_driver_config(_ao().REPO_ROOT, man["git_config"])
    for path in sorted(set(man["absent_parents"]), key=lambda p: len(Path(p).parts), reverse=True):
        p = Path(path)
        if p.is_dir() and not any(p.iterdir()):
            p.rmdir()


SMOKE_CHECKS = [
    ["validate_ai_ops_child.py"], ["validate_ai_first_registry.py"],
    ["validate_ai_first_providers.py"], ["validate_ai_first_workflows.py"],
]


def bump_child_config(version):
    """Обновить только parent.installed_version в .ai-ops.yaml (единственное разрешённое поле)."""
    text = _ao().CHILD_CONFIG.read_text(encoding="utf-8")
    new = re.sub(r"(installed_version:\s*)\S+", rf"\g<1>{version}", text, count=1)
    _ao().CHILD_CONFIG.write_text(new, encoding="utf-8", newline="\n")


def widen_allowed_range(version):
    """Расширить parent.allowed_version_range в .ai-ops.yaml до диапазона под мажор version.

    ТОЛЬКО для осознанного мажор-перехода (`update --force` через границу мажора). Замер
    06.09.2026 (дочка cockpit, `update --force` 3.39.0 -> 4.0.0): `bump_child_config` поднимал
    installed_version до 4.0.0, но диапазон оставался '>=3.0.0 <4.0.0' — installed оказывалась
    ВНЕ своего же allowed_version_range. Следствие: следующий штатный in-range апдейт молча
    «пропускался» как вне диапазона (см. `cmd_update`: soft-skip при target ∉ allowed), а
    `doctor` рапортовал «в порядке» — тихая заморозка обновлений.

    Способ — тот же, что `cmd_init` (re.sub по полю), чтобы форматирование конфига владельца не
    переписывалось целиком. -> новый диапазон (str), либо None, если поля в конфиге нет.
    """
    text = _ao().CHILD_CONFIG.read_text(encoding="utf-8")
    new_range = _core().compatible_range_for(version)
    new_text, n = re.subn(r'(allowed_version_range:\s*)"[^"]*"',
                          rf'\g<1>"{new_range}"', text, count=1)
    if n == 0:
        return None
    _ao().CHILD_CONFIG.write_text(new_text, encoding="utf-8", newline="\n")
    return new_range


def run_validators(names):
    # Дочку проверяет её же managed: при update_policy: pr PYTHONPATH от ./ai-ops указывает на СТАРЫЙ.
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONPATH=os.pathsep.join([str(_ao().MANAGED), os.environ.get("PYTHONPATH", "")]))
    results = []
    for n in names:
        cmd = [sys.executable, str(_ao().CI / n[0])] + n[1:]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
        results.append({"check": " ".join(n), "status": "pass" if r.returncode == 0 else "fail"})
    return results


def write_report(report):
    out = _ao().AI_DIR / "runtime" / "last-update-report.json"
    # Отказ по ссылке в .ai/runtime не должен сам записать отчёт сквозь эту же ссылку.
    if _footprint_symlink([out]) is not None:
        print("Отчёт не записан: символическая ссылка в пути отчёта; внешние файлы сохранены.")
        return None
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    return out


def lag_report():
    """Отстала ли установленная копия от пакета. -> dict (решение и его основания).

    ПОВОД — ЗАМЕР (EV-1110): второй по размеру класс находок поля — «исправление живёт в ките и не
    доезжает до установленной копии»: 8 находок из 48. F-032 показал форму точнее всего: в дочке
    лежали ОБЕ версии точки входа, а отчёт обновления об этом молчал.
    ЧЕГО НЕ ХВАТАЛО ИМЕННО: не механизма обновления (он есть) и не миграций (есть с 17.08), а ГЕЙТА —
    команды, которая ПАДАЕТ, когда копия отстала. `status` считает то же самое, но возвращает 0 при
    любой разнице версий: отчёт, который никого не останавливает, надеется на внимание человека.

    ТРИ ОСНОВАНИЯ, И ОНИ РАЗНЫЕ ПО СМЫСЛУ:
      · declared_vs_managed — объявленная в `.ai-ops.yaml` версия против ФАКТИЧЕСКИ установленного
        managed-слоя (расхождение в любую сторону — это расхождение, а не «новее значит лучше»);
      · pending — содержимое разошлось при ТЕХ ЖЕ номерах версий (B2-17: `status` говорил «актуально»,
        а `diff` тут же перечислял 20 изменений);
      · drift — managed-слой правили на месте, и обновление поверх него затрёт правку молча.

    «Не знаю» отделено от «актуально» намеренно: нет конфига, нет чек-сумм, сравнение не удалось —
    всё это `unknown`, а не `ok`.
    """
    out = {"schema_version": 1, "kind": "lag-report", "verdict": "ok",
           "declared": None, "managed": None, "pending": None, "drift": None, "reasons": [],
           "unknown": []}
    # ЭТО ВООБЩЕ УСТАНОВЛЕННАЯ КОПИЯ? Кит НЕ ставится в себя (копия в `.ai/managed/` дала бы рекурсию
    # и вечный дрейф чек-сумм), поэтому в самом ките сравнивать нечего: `build_diff` там честно
    # показывает все 565 файлов пакета как «ещё не установленные», и без этой проверки гейт объявлял
    # бы «ОТСТАЛА» на репозитории, который отставать не может. Такой ответ — не строгость, а шум:
    # гейт, который краснеет всегда, отключают целиком.
    # ЗАПУЩЕНО ИЗ САМОЙ УСТАНОВЛЕННОЙ КОПИИ? Тогда сравнивать не с чем: пакет и копия — один и тот
    # же каталог, `build_diff` даст ноль, и гейт объявил бы «актуально» ВСЕГДА. Это была бы худшая из
    # возможных форм — зелёный гейт вместо отсутствующего. Честный ответ: «не знаю» и как узнать.
    try:
        _inside_managed = _ao().MANAGED.resolve() in (_ao().PKG.resolve(), *_ao().PKG.resolve().parents)
    except OSError:
        _inside_managed = False
    if _inside_managed:
        out["verdict"] = "unknown"
        out["unknown"].append(
            "гейт запущен из установленной копии (.ai/managed) — сравнивать её саму с собой "
            "бессмысленно. Запустите гейт из клона кита: "
            "`python3 <клон-кита>/installer/ai_ops.py check-update` в корне этого репозитория")
        return out
    if not _ao().CHILD_CONFIG.exists() or not _ao().MANAGED.exists():
        out["verdict"] = "not_installed"
        out["unknown"].append(
            "это не установленная копия AI Ops (нет .ai-ops.yaml и/или .ai/managed/) — "
            "отставать нечему; гейт предназначен для репозитория, куда кит установлен")
        return out
    try:
        out["declared"] = installed_version() or None
    except _ao().ChildConfigError as e:
        out["unknown"].append(f"конфиг не читается: {e}")
    try:
        out["managed"] = _core().pkg_version()
    except OSError as e:
        out["unknown"].append(f"версия установленного слоя не читается: {e}")

    if out["declared"] and out["managed"] and out["declared"] != out["managed"]:
        out["reasons"].append(
            f"объявлена версия {out['declared']}, установлена {out['managed']} — копия и её описание "
            "разошлись")
    elif not out["declared"]:
        out["unknown"].append("в .ai-ops.yaml нет parent.installed_version — сравнивать нечего")

    try:
        pend = build_diff()
        out["pending"] = len(pend)
        if pend:
            out["reasons"].append(
                f"содержимое разошлось на {len(pend)} файл(ов) при том же номере версии — "
                "нужен `ai-ops update`")
    except Exception as e:                             # noqa: BLE001 — сравнить не вышло: это «не знаю»
        out["unknown"].append(f"сравнение содержимого не выполнено: {type(e).__name__}: {e}")

    drift = detect_drift()
    if drift is None:
        out["unknown"].append("нет .ai/managed/.checksums.json — целостность копии не проверена")
    else:
        out["drift"] = len(drift)
        if drift:
            out["reasons"].append(
                f"managed-слой правили на месте: {len(drift)} файл(ов) — обновление затрёт правку")

    out["verdict"] = "behind" if out["reasons"] else ("unknown" if out["unknown"] else "ok")
    return out
