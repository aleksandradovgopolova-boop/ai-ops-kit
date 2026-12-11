"""Выпуск проверяется механизмом, а не памятью.

Работа `release-has-a-gate`. Повод — замер EV-1112: 236 версий за 40 календарных дней и НИ ОДНОГО
механизма, проверяющего выпуск; `CHANGELOG.md` правлен 401 раз — в 4.5 раза больше любого файла кода.
Находок поля этот класс не дал ни одной: механизма не было вовсе.

ТРИ ВОРОТ, И КАЖДЫЕ ЗАКРЫВАЮТ СВОЮ ДЫРУ:
  1. запись для CHANGELOG добавлена в этой ветке (`towncrier check` — единственный из шести
     рассмотренных инструментов с таким гейтом, EV-1137);
  2. формат новых коммитов (`cz check` от точки включения — только новые, решение владельца
     17.08.2026: в истории 72 коммита без conventional-префикса из 594);
  3. выпуск БЕЗ раздела CHANGELOG для своей версии отказывается — раньше он выходил «с краткими
     записками», то есть с пустой историей, и никто об этом не узнавал.

Согласованность версии (VERSION ↔ manifest ↔ release-claims) НЕ дублируется здесь: замер 18.08.2026
показал, что её уже проверяют `validate_ai_first_registry` (п. 7) и `validate_release_claims` (п. 1).
Второй механизм на то же место был бы второй правдой.
"""
import re
import hashlib
import shutil
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

KIT = Path(__file__).resolve().parents[2]


def _toml_table(text, table):
    """Значения одной таблицы pyproject без `tomllib`.

    ПОЧЕМУ НЕ `tomllib`: он в stdlib только с 3.11, а объявленный пол репозитория — 3.9, и это ловит
    собственная проверка `validate_python_compat`. Локально (3.11) тест был зелёным, CI на 3.9 упал
    `ModuleNotFoundError` — тот же класс «локально зелено, в CI красно», из-за которого версии
    инструментов здесь пинуются. Значения таблицы простые (строка/число), поэтому разбор строкой
    честнее новой зависимости."""
    body = text.split(f"[{table}]", 1)[1].split("\n[", 1)[0]
    out = {}
    for line in body.splitlines():
        m = re.match(r'\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+?)\s*$', line)
        if not m or line.lstrip().startswith("#"):
            continue
        raw = m.group(2)
        out[m.group(1)] = int(raw) if raw.isdigit() else raw.strip('"\'')
    return out


GATES = _toml_table((KIT / "pyproject.toml").read_text(encoding="utf-8"), "tool.ai_ops.release_gates")

pytestmark = pytest.mark.unit


def _lint_steps():
    wf = yaml.safe_load((KIT / ".github" / "workflows" / "package-quality.yml").read_text(encoding="utf-8"))
    return wf["jobs"]["lint"]["steps"]


class TestGatesAreWiredWhereTheyAreEnforced:
    def test_gates_live_in_an_already_required_job(self):
        """Новая джоба не попадает в обязательные статусы защиты ветки без действия владельца — то
        есть гейт исполнялся бы «по желанию». Поэтому шаги стоят в уже обязательной `lint`."""
        runs = " ".join(str(s.get("run", "")) for s in _lint_steps())
        assert "towncrier check" in runs, "гейт записи для CHANGELOG не вызывается в обязательной джобе"
        assert "commit_format_check" in runs, "гейт формата коммитов не вызывается в обязательной джобе"

    def test_versions_of_tools_are_pinned(self):
        """Тот же урок, что с ruff (12.08.2026): непинованный инструмент — это два разных инструмента
        локально и в CI, и «локально чисто / в CI красное»."""
        installs = [str(s.get("run", "")) for s in _lint_steps() if "pip install" in str(s.get("run", ""))]
        joined = " ".join(installs)
        assert "towncrier==" in joined and "commitizen==" in joined, joined

    def test_full_history_is_fetched_for_the_comparison(self):
        """`towncrier check --compare-with origin/main` на shallow-клоне не найдёт базу и молча не
        увидит diff — гейт стал бы зелёным всегда."""
        wf = yaml.safe_load((KIT / ".github" / "workflows" / "package-quality.yml").read_text(encoding="utf-8"))
        checkout = next(s for s in wf["jobs"]["lint"]["steps"] if "checkout" in str(s.get("uses", "")))
        assert str(checkout.get("with", {}).get("fetch-depth")) == "0", checkout

    def test_empty_range_is_tolerated_by_measured_code(self):
        """`cz check` на пустом диапазоне отдаёт 3 («No commit found with range») — ЗАМЕРЕНО. Это
        «проверять нечего», а не нарушение: гейт, краснеющий на пустоте, отключают целиком."""
        assert GATES["commit_format_empty_range_code"] == 3
        step = next(str(s["run"]) for s in _lint_steps() if "commit_format_check" in str(s.get("run", "")))
        assert "-eq 3" in step, "код пустого диапазона не обработан — джоба будет краснеть на пустоте"

    def test_switch_on_point_is_a_real_commit(self):
        """Точка включения — не строка «на глаз»: SHA обязан существовать в истории, иначе гейт
        сравнивает с ничем.

        ПРОПУСК, А НЕ ЗЕЛЁНОЕ, БЕЗ ИСТОРИИ: прогон мутационных проб копирует дерево БЕЗ `.git`
        (`devtools/mutation_probe.py -> SKIP`), и там проверить SHA нечем. Первая версия этого теста
        падала именно там и сделала базовый прогон проб красным — то есть две пробы остались
        НЕПРОВЕРЕННЫМИ. Честный пропуск с причиной лучше и красноты не по делу, и тихого успеха."""
        if not (KIT / ".git").exists():
            pytest.skip("нет истории git (копия дерева) — точку включения здесь проверить нечем")
        sha = GATES["commit_format_enforced_after"]
        r = subprocess.run(["git", "-C", str(KIT), "cat-file", "-e", f"{sha}^{{commit}}"],
                           capture_output=True, text=True)
        assert r.returncode == 0, f"точка включения {sha} не существует в истории"
        r = subprocess.run(["git", "-C", str(KIT), "merge-base", "--is-ancestor", sha, "HEAD"],
                           capture_output=True, text=True)
        assert r.returncode == 0, f"точка включения {sha} существует, но не принадлежит текущей линии"

    def test_switch_on_point_is_read_from_config_not_hardcoded(self):
        """Точку включения читают ДВА потребителя (CI и этот тест). Если она вписана в workflow
        строкой, второй потребитель её не видит, и они разъезжаются молча."""
        step = next(str(s["run"]) for s in _lint_steps() if "commit_format_check" in str(s.get("run", "")))
        assert "pyproject.toml" in step and "release_gates" in step, step
        assert GATES["commit_format_enforced_after"] not in step, \
            "SHA вписан в workflow — конфиг перестал быть единственным источником"


class TestTheGateJudgesThisPrAndItsMergeMessage:
    """ЗАМЕР 20.08.2026, цена прямая. PR #211 слили squash'ем: сообщением коммита стал ЗАГОЛОВОК PR
    («Ночной обзор v0: …»), без conventional-префикса. `main` покраснел на `664c3f0`, и красное
    унаследовал КАЖДЫЙ следующий PR — потому что диапазон считался от точки включения до HEAD, то
    есть включал чужие коммиты, уже лежащие в main. Автор невиновного PR не мог сделать НИЧЕГО:
    нарушение лежало в его предках. Тот же класс, что у потолка поставки — «мерим очередь, а не
    размер».

    Вторая половина той же дыры — что коммита, попадающего в main, во время проверок ещё нет (его
    сообщение это заголовок PR) — закрыта отдельной работой (#215, джоба `pr-smoke` и
    `tests/contracts/test_pr_title_is_conventional.py`). Здесь она намеренно НЕ проверяется второй
    раз: два механизма на одну работу — это когда ни одна проба не может доказать, какой работает.
    """

    def _range_step(self):
        return next(str(s["run"]) for s in _lint_steps()
                    if "commit_format_check" in str(s.get("run", "")))

    def _measured_range(self, tmp_path, base_sha, *, workdir=None):
        """ИСПОЛНИТЬ скрипт шага и вернуть диапазон, который он реально передал `cz`.

        ПЕРВАЯ ВЕРСИЯ ЭТИХ ТЕСТОВ БЫЛА ТЕКСТОВОЙ («в шаге упомянут base.sha») и НЕ ПОКРАСНЕЛА на
        мутации, вернувшей диапазон к точке включения: строка осталась в условии `if`, а присваивание
        уже считало другое. Проверка присутствия подстроки не является проверкой поведения — тот же
        класс, что весь этот файл и стережёт. Поэтому шаг здесь запускается: `${{ }}` подставляется,
        `cz` подменяется стабом, который печатает полученные аргументы."""
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir(exist_ok=True)
        cz = bin_dir / "cz"
        cz.write_text('#!/bin/sh\necho "$*" > "$CZ_PROBE_LOG"\necho "CZ_ARGS: $*"\nexit 0\n', encoding="utf-8")
        cz.chmod(0o755)
        # Здесь измеряется выбор диапазона, в том числе в mutation-copy БЕЗ .git.
        # Отказ missing/unrelated anchors проверен отдельно реальным Git ниже.
        # Непустой список коммитов — данные этой фикстуры: он проводит диапазон
        # через commit_format_check до cz, не требует истории у mutation-copy.
        git = bin_dir / "git"
        real_git = shutil.which("git") or "git"
        git.write_text(
            f'''#!/bin/sh
if [ "$1" = "-C" ]; then REPO="$2"; shift 2; fi
if [ "$1" = "merge-base" ] && [ "$2" = "--is-ancestor" ]; then exit 0; fi
if [ "$1" = "cat-file" ]; then exit 0; fi
if [ "$1" = "log" ] && [ "$2" = "--no-merges" ] && [ "$3" = "--format=%H" ]; then
  echo aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
  exit 0
fi
exec "{real_git}" ${{REPO:+-C "$REPO"}} "$@"
''',
            encoding="utf-8",
        )
        git.chmod(0o755)
        script = self._range_step().replace(
            "${{ github.event.pull_request.base.sha }}", base_sha)
        # ТОЧКА ВКЛЮЧЕНИЯ ПОДСТАВЛЯЕТСЯ, А НЕ ВЫЧИСЛЯЕТСЯ. Шаг берёт её из pyproject через
        # `tomllib`, а он в stdlib только с 3.11 — при объявленном поле 3.9 запуск скрипта падает
        # `ModuleNotFoundError`. Так и вышло: локально (3.11) тест был зелёным, джоба
        # `python39-compat` покраснела — тот же класс, что этот файл документирует про `_toml_table`,
        # и та же ловушка, в которую кит уже дважды себя ловил. Здесь проверяется ВЫБОР ДИАПАЗОНА;
        # чтение точки включения из конфига проверяет `test_switch_on_point_is_read_from_config...`,
        # и дублировать его запуском интерпретатора не нужно.
        marker = "FROM=$(python3 -c"
        assert marker in script, (
            "шаг больше не вычисляет точку включения этой строкой — подстановка ниже молча "
            f"перестала бы работать, и тест проверял бы не то: {script}")
        head, _, tail = script.partition("\n")
        assert marker in head, f"вычисление точки включения не в первой строке шага: {head}"
        script = 'FROM="%s"\n%s' % (GATES["commit_format_enforced_after"], tail)
        env = dict(os.environ, PATH=f"{bin_dir}:{os.environ.get('PATH', '')}", PYTHONPATH=str(KIT),
                   CZ_PROBE_LOG=str(tmp_path / "cz-invocations.log"))
        r = subprocess.run(["bash", "-c", script], cwd=str(workdir or KIT), capture_output=True,
                           text=True, env=env)
        assert r.returncode in (0, 3), f"скрипт шага не исполнился: {r.stderr}"
        joined = r.stdout + r.stderr
        assert "диапазон" in joined, f"commit_format_check не запустился: {joined}"
        return joined

    def test_pr_is_judged_by_its_own_commits(self, tmp_path):
        """ЗАПУСК, а не чтение: диапазон, который шаг реально передаёт проверке, обязан начинаться с
        базы этого PR. Иначе чужой коммит в main снова сделает красным PR, который гейт не нарушал."""
        if not (KIT / ".git").exists():
            pytest.skip("нет истории git — диапазон PR здесь не измерить")
        pr_base = subprocess.check_output(["git", "-C", str(KIT), "rev-parse", "HEAD~1"],
                                          text=True).strip()
        out = self._measured_range(tmp_path, pr_base)
        assert f"{pr_base}..HEAD" in out, (
            f"шаг судит не коммиты этого PR: {out}. Автор невиновного PR не сможет это исправить — "
            f"нарушение лежит в его предках")
        assert GATES["commit_format_enforced_after"] not in out, (
            f"в диапазон PR попала точка включения, то есть чужая история: {out}")

    def test_outside_a_pr_the_switch_on_point_still_rules(self, tmp_path):
        """КОНТРОЛЬ и вторая половина пары: сужение касается ТОЛЬКО PR. На push в main и ручном
        запуске HEAD и есть история — там точка включения обязана остаться, иначе это ослабление."""
        out = self._measured_range(tmp_path, "")
        assert f"{GATES['commit_format_enforced_after']}..HEAD" in out, (
            f"вне PR диапазон от точки включения потерян — гейт ослаблен: {out}")

    def test_range_control_executes_cz_without_git_history(self, tmp_path):
        work = tmp_path / "without-history"
        work.mkdir()
        out = self._measured_range(tmp_path, "", workdir=work)
        assert f"{GATES['commit_format_enforced_after']}..HEAD" in out
        expected = "check --rev-range " + "a" * 40 + "^.." + "a" * 40 + "\n"
        assert (tmp_path / "cz-invocations.log").read_text() == expected

class TestHistoryQualificationFragmentBase:
    """Реальный Git/Bash: новый корень не отключает fragment gate и не меняет PR baseline."""

    def _fixture(self, tmp_path, fragment=True):
        repo, env, root = TestHistoryAnchorFailsClosed()._repo(tmp_path)
        (repo / "change.txt").write_text("Изменение исходников.\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "change.txt"], env=env,
                       capture_output=True, check=True)
        if fragment:
            folder = repo / "newsfragments"
            folder.mkdir()
            (folder / "new.chore.md").write_text("Изменение для владельца.\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "newsfragments"], env=env,
                           capture_output=True, check=True)
        subprocess.run(["git", "-C", str(repo), "-c", "commit.gpgsign=false", "commit",
                        "--allow-empty", "-m", "chore: pending change"], env=env,
                       capture_output=True, check=True)
        unrelated = subprocess.check_output(["git", "-C", str(repo), "commit-tree", "HEAD^{tree}",
                                             "-m", "unrelated original main"], env=env,
                                            text=True).strip()
        subprocess.run(["git", "-C", str(repo), "update-ref", "refs/remotes/origin/main", unrelated],
                       env=env, capture_output=True, check=True)
        return repo, env, root, unrelated

    def _run(self, tmp_path, repo, env, anchor, qualification):
        step = next(s for s in _lint_steps() if "towncrier check" in str(s.get("run", "")))
        script = str(step["run"])
        pinned = re.search(r"(?m)^  BASE=([0-9a-f]{40})$", script)
        assert pinned, "qualification должен иметь проверяемую точную baseline"
        script = script.replace(pinned.group(1), anchor)
        folder = tmp_path / "bin"
        folder.mkdir()
        towncrier = folder / "towncrier"
        towncrier.write_text('''#!/bin/sh
set -e
echo "TC_BASE:$3"
files=$(git diff --name-only "$3"...HEAD)
case "$files" in *newsfragments/new.chore.md*) exit 0 ;; *) exit 1 ;; esac
''', encoding="utf-8")
        towncrier.chmod(0o755)
        return subprocess.run(["bash", "-c", script], cwd=repo, capture_output=True, text=True,
                              env=dict(env, PATH=f"{folder}:{env.get('PATH', '')}",
                                       HISTORY_QUALIFICATION=qualification))

    def test_qualification_checks_fragment_against_compacted_baseline(self, tmp_path):
        repo, env, root, _ = self._fixture(tmp_path)
        result = self._run(tmp_path, repo, env, root, "true")
        assert result.returncode == 0, result.stderr
        assert "TC_BASE:" + root in result.stdout

    def test_qualification_without_new_fragment_fails(self, tmp_path):
        repo, env, root, _ = self._fixture(tmp_path, fragment=False)
        result = self._run(tmp_path, repo, env, root, "true")
        assert result.returncode != 0
        assert "TC_BASE:" in result.stdout

    def test_missing_qualification_baseline_stops_before_towncrier(self, tmp_path):
        repo, env, _, _ = self._fixture(tmp_path)
        result = self._run(tmp_path, repo, env, "0" * 40, "true")
        assert result.returncode != 0
        assert "TC_BASE:" not in result.stdout

    def test_unrelated_qualification_baseline_stops_before_towncrier(self, tmp_path):
        repo, env, _, unrelated = self._fixture(tmp_path)
        result = self._run(tmp_path, repo, env, unrelated, "true")
        assert result.returncode != 0
        assert "TC_BASE:" not in result.stdout

    def test_ordinary_pr_keeps_origin_main_comparison(self, tmp_path):
        repo, env, root, _ = self._fixture(tmp_path)
        subprocess.run(["git", "-C", str(repo), "update-ref", "refs/remotes/origin/main", root],
                       env=env, capture_output=True, check=True)
        result = self._run(tmp_path, repo, env, "0" * 40, "false")
        assert result.returncode == 0, result.stderr
        assert "TC_BASE:origin/main" in result.stdout

    def test_qualification_flag_is_limited_to_exact_push_ref(self):
        step = next(s for s in _lint_steps() if "towncrier check" in str(s.get("run", "")))
        assert step["env"]["HISTORY_QUALIFICATION"] == (
            "${{ github.event_name == 'push' && "
            "github.ref == 'refs/heads/ci/history-cutover-qualification' }}")


class TestHistoryAnchorFailsClosed:
    """Реальный Bash/Git: отсутствующий и чужой anchor не превращаются в успех cz."""

    def _repo(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                   GIT_AUTHOR_NAME="Fixture", GIT_AUTHOR_EMAIL="fixture@example.invalid",
                   GIT_COMMITTER_NAME="Fixture", GIT_COMMITTER_EMAIL="fixture@example.invalid")
        subprocess.run(["git", "init", "--initial-branch=main", str(repo)],
                       capture_output=True, check=True, env=env)
        for message in ("chore: root", "chore: next"):
            subprocess.run(["git", "-C", str(repo), "-c", "commit.gpgsign=false", "commit",
                            "--allow-empty", "-m", message], capture_output=True, check=True, env=env)
        root = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD^"],
                                       text=True, env=env).strip()
        return repo, env, root

    def _run(self, tmp_path, repo, env, anchor, base="", cz_code=0):
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        cz = bin_dir / "cz"
        cz.write_text('#!/bin/sh\necho "CZ_ARGS: $*"\nexit %d\n' % cz_code, encoding="utf-8")
        cz.chmod(0o755)
        real_git = shutil.which("git") or "git"
        git = bin_dir / "git"
        git.write_text(
            f'''#!/bin/sh
if [ "$1" = "-C" ]; then REPO="$2"; shift 2; fi
if [ "$1" = "merge-base" ] && [ "$2" = "--is-ancestor" ]; then
  if [ "$3" = "0000000000000000000000000000000000000000" ]; then
    exit 1
  fi
fi
exec "{real_git}" ${{REPO:+-C "$REPO"}} "$@"
''',
            encoding="utf-8",
        )
        git.chmod(0o755)
        step = next(str(s["run"]) for s in _lint_steps()
                    if "commit_format_check" in str(s.get("run", "")))
        first, _, tail = step.partition("\n")
        assert first.startswith("FROM=$(python3 -c")
        script = ('FROM="%s"\n%s' % (anchor, tail)).replace(
            "${{ github.event.pull_request.base.sha }}", base)
        env = dict(env, PATH=f"{bin_dir}:{env.get('PATH', '')}",
                   PYTHONPATH=str(KIT))
        return subprocess.run(["bash", "-c", script], cwd=str(repo), env=env,
                              capture_output=True, text=True)

    def test_missing_anchor_stops_before_cz(self, tmp_path):
        repo, env, _ = self._repo(tmp_path)
        result = self._run(tmp_path, repo, env, "0" * 40)
        assert result.returncode != 0
        assert "commit_format_check" not in result.stdout

    def test_existing_unrelated_anchor_stops_before_cz(self, tmp_path):
        repo, env, _ = self._repo(tmp_path)
        tree = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD^{tree}"],
                                       text=True, env=env).strip()
        raw = (f"tree {tree}\nauthor Fixture <fixture@example.invalid> 1 +0000\n"
               "committer Fixture <fixture@example.invalid> 1 +0000\n\nunrelated fixture\n")
        orphan = subprocess.check_output(["git", "-C", str(repo), "hash-object", "-t", "commit",
                                          "-w", "--stdin"], input=raw, text=True, env=env).strip()
        subprocess.run(["git", "-C", str(repo), "cat-file", "-e", orphan + "^{commit}"],
                       capture_output=True, check=True, env=env)
        result = self._run(tmp_path, repo, env, orphan)
        assert result.returncode != 0
        assert "commit_format_check" not in result.stdout

    def test_ancestor_anchor_checks_the_full_range(self, tmp_path):
        repo, env, root = self._repo(tmp_path)
        result = self._run(tmp_path, repo, env, root)
        assert result.returncode == 0, result.stderr
        assert f"диапазон {root}..HEAD" in result.stdout

    def test_actual_zero_prefixed_ancestor_is_not_a_missing_anchor(self, tmp_path):
        repo, env, _ = self._repo(tmp_path)
        tree = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD^{tree}"],
                                       text=True, env=env).strip()
        for nonce in range(4096):
            raw = (f"tree {tree}\nauthor Fixture <fixture@example.invalid> 1 +0000\n"
                   f"committer Fixture <fixture@example.invalid> 1 +0000\n\nchore: zero anchor {nonce}\n")
            payload = raw.encode("utf-8")
            digest = hashlib.sha1(b"commit " + str(len(payload)).encode() + b"\0" + payload).hexdigest()
            if digest.startswith("0"):
                break
        else:
            pytest.fail("deterministic fixture did not find a zero-prefixed commit")
        anchor = subprocess.check_output(["git", "-C", str(repo), "hash-object", "-t", "commit",
                                          "-w", "--stdin"], input=raw, text=True, env=env).strip()
        assert anchor == digest and anchor.startswith("0")
        child = subprocess.check_output(["git", "-C", str(repo), "commit-tree", tree, "-p", anchor],
                                         input="chore: descendant\n", text=True, env=env).strip()
        subprocess.run(["git", "-C", str(repo), "update-ref", "HEAD", child], check=True, env=env)
        subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", anchor, "HEAD"],
                       check=True, env=env)
        result = self._run(tmp_path, repo, env, anchor)
        assert result.returncode == 0, result.stdout + result.stderr
        assert f"диапазон {anchor}..HEAD" in result.stdout

    def test_pr_keeps_its_own_base_range(self, tmp_path):
        repo, env, root = self._repo(tmp_path)
        result = self._run(tmp_path, repo, env, "0" * 40, base=root)
        assert result.returncode == 0, result.stderr
        assert f"диапазон {root}..HEAD" in result.stdout

    def test_empty_range_code_remains_accepted(self, tmp_path):
        repo, env, head = self._repo(tmp_path)
        bin_dir = tmp_path / "bin2"
        bin_dir.mkdir()
        cz = bin_dir / "cz"
        cz.write_text('#!/bin/sh\nexit 3\n', encoding="utf-8")
        cz.chmod(0o755)
        git = bin_dir / "git"
        git.write_text(r'''#!/bin/sh
case "$*" in
  *cat-file*e*|*merge-base*is-ancestor*) exit 0 ;;
  *log*--no-merges*) exit 0 ;;
  *) exit 2 ;;
esac
''', encoding="utf-8")
        git.chmod(0o755)
        step = next(str(s["run"]) for s in _lint_steps() if "commit_format_check" in str(s.get("run", "")))
        script = step.replace("${{ github.event.pull_request.base.sha }}", "")
        script = ('FROM="%s"\n%s' % (head, script.partition("\n")[2]))
        env = dict(env, PATH=f"{bin_dir}:{os.environ.get('PATH', '')}",
                   PYTHONPATH=str(KIT))
        result = subprocess.run(["bash", "-c", script], cwd=str(repo), env=env,
                                capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
        assert "проверять нечего" in result.stdout

    @pytest.mark.parametrize("cz_code", [1, 2, 128])
    def test_cz_failures_never_become_success(self, tmp_path, cz_code):
        repo, env, root = self._repo(tmp_path)
        result = self._run(tmp_path, repo, env, root, cz_code=cz_code)
        assert result.returncode != 0


class TestChangelogFragmentsAreConfigured:
    def test_fragment_types_include_service_changes(self):
        """Гейт строгий (решение владельца), поэтому у служебных изменений — плана, истории, реестра
        решений — обязан быть свой тип. Иначе строгий гейт заставляет придумывать «новость» там, где
        её нет, и его начинают обходать."""
        text = (KIT / "pyproject.toml").read_text(encoding="utf-8")
        dirs = set(re.findall(r'\[\[tool\.towncrier\.type\]\]\s*\ndirectory = "([^"]+)"', text))
        assert {"feat", "fix", "quality", "chore"} <= dirs, dirs

    def test_fragments_directory_exists_with_instructions(self):
        d = KIT / GATES["changelog_fragments_dir"]
        assert d.is_dir(), "каталога фрагментов нет — гейт не с чем сравнивать"
        assert (d / "README.md").is_file(), \
            "нет объяснения, как называть фрагмент: гейт, требующий угадать формат, обходят"

    def test_towncrier_build_is_never_called_in_ci(self):
        """Ретро-миграция 364 КБ истории не нужна и не делается: старый CHANGELOG.md остаётся как
        есть. `build` перезаписал бы его — поэтому в CI его нет нигде."""
        for wf in (KIT / ".github" / "workflows").glob("*.yml"):
            text = wf.read_text(encoding="utf-8")
            assert "towncrier build" not in text, f"{wf.name}: вызов towncrier build перезапишет CHANGELOG"


@pytest.mark.slow
class TestGatesActuallyFailAndPass:
    """Поведение, а не объявление: оба гейта проверяются в ОБОИХ состояниях."""

    def _repo_with_gates(self, tmp_path):
        root = tmp_path / "repo"
        root.mkdir()
        shutil.copy(KIT / "pyproject.toml", root / "pyproject.toml")
        (root / "CHANGELOG.md").write_text("# CHANGELOG\n\n## [0.1.0] — 2026-01-01\n\nначало\n",
                                           encoding="utf-8")
        (root / "newsfragments").mkdir()
        (root / "a.txt").write_text("x\n", encoding="utf-8")
        for a in (["init", "-q", "-b", "main"], ["config", "user.email", "t@t"],
                  ["config", "user.name", "t"], ["add", "-A"], ["commit", "-qm", "chore: init"]):
            subprocess.run(["git", *a], cwd=root, capture_output=True, check=False)
        # база для сравнения: towncrier сравнивает с ветвью, а не с рабочим деревом
        subprocess.run(["git", "branch", "base"], cwd=root, capture_output=True)
        return root

    def _towncrier(self, root, *args):
        exe = shutil.which("towncrier", path=str(Path(sys.executable).parent))
        if not exe:
            pytest.skip("towncrier не установлен в этом окружении — гейт проверяется в CI")
        return subprocess.run([exe, "check", "--compare-with", "base", *args],
                              cwd=root, capture_output=True, text=True, timeout=120)

    def test_branch_without_fragment_fails(self, tmp_path):
        root = self._repo_with_gates(tmp_path)
        (root / "a.txt").write_text("изменено без записи\n", encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=root, capture_output=True)
        subprocess.run(["git", "commit", "-qm", "fix: правка без записи"], cwd=root, capture_output=True)
        r = self._towncrier(root)
        assert r.returncode != 0, f"ветка без записи прошла гейт:\n{r.stdout}{r.stderr}"
        assert "newsfragment" in (r.stdout + r.stderr).lower()

    def test_branch_with_fragment_passes(self, tmp_path):
        """КОНТРОЛЬ: та же ветка с записью проходит. Без этой половины первый тест доказывал бы лишь
        то, что инструмент умеет краснеть."""
        root = self._repo_with_gates(tmp_path)
        (root / "a.txt").write_text("изменено с записью\n", encoding="utf-8")
        (root / "newsfragments" / "something.fix.md").write_text("правка описана\n", encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=root, capture_output=True)
        subprocess.run(["git", "commit", "-qm", "fix: правка с записью"], cwd=root, capture_output=True)
        r = self._towncrier(root)
        assert r.returncode == 0, f"ветка с записью не прошла гейт:\n{r.stdout}{r.stderr}"


class TestReleaseRefusesWithoutChangelogSection:
    """Третьи ворота — на самом выпуске. Логика извлекается ИЗ workflow и исполняется, а не
    пересказывается: пересказ проверял бы мои слова, а не то, что поедет в CI."""

    def _release_snippet(self):
        wf = yaml.safe_load((KIT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8"))
        step = next(s for s in wf["jobs"]["release"]["steps"]
                    if "CHANGELOG" in str(s.get("name", "")) and s.get("run"))
        body = str(step["run"])
        # отрезаем всё после подготовки записок: `gh release create` в тесте не зовём
        cut = body.index("PRERELEASE=")
        return body[:cut]

    def _run(self, tmp_path, changelog, version):
        script = self._release_snippet()
        script = script.replace("/tmp/notes.md", str(tmp_path / "notes.md"))
        (tmp_path / "CHANGELOG.md").write_text(changelog, encoding="utf-8")
        # Версия и тег приходят в шаг через env (в shell ничего не подставляется выражением), а
        # тело собирает `release_bump --release-notes` — ему нужен пакет кита на пути (#1210).
        env = {**os.environ, "VERSION": version, "TAG": f"v{version}", "PYTHONPATH": str(KIT),
               "GITHUB_SERVER_URL": "https://github.com", "GITHUB_REPOSITORY": "o/r"}
        return subprocess.run(["bash", "-e", "-c", script], cwd=tmp_path, env=env,
                              capture_output=True, text=True, timeout=60)

    def test_missing_section_refuses_with_a_named_reason(self, tmp_path):
        r = self._run(tmp_path, "# CHANGELOG\n\n## [1.0.0] — 2026-01-01\n\nстарое\n", "9.9.9")
        assert r.returncode != 0, "выпуск без раздела CHANGELOG прошёл — как это было до 18.08.2026"
        out = r.stdout + r.stderr
        assert "нет раздела" in out and "9.9.9" in out, out
        assert "перезапустите" in out, f"отказ без выхода — это тупик: {out}"

    def test_present_section_is_used_as_notes(self, tmp_path):
        """КОНТРОЛЬ: раздел есть — выпуск идёт, и записки берутся из него."""
        r = self._run(tmp_path, "# CHANGELOG\n\n## [9.9.9] — 2026-08-18\n\nчто изменилось\n\n"
                                "## [1.0.0] — 2026-01-01\n\nстарое\n", "9.9.9")
        assert r.returncode == 0, r.stdout + r.stderr
        notes = (tmp_path / "notes.md").read_text(encoding="utf-8")
        assert "что изменилось" in notes and "старое" not in notes, notes

    def test_the_release_step_is_actually_wired(self):
        """ШОВ: ворота на выпуске существуют, только если выпуск ПРИВЯЗАН к зелёному полному набору
        на релизном SHA. Проверку потребовал сам кит (`validate_mutation_probes`: «есть охранные
        пробы, но НЕТ пробы шва»), и он прав — снятие привязки не поймал бы ни один тест выше.

        2026-10-26 (#1376): дубль полного набора PR↔merge снят — package-quality больше не гоняется
        на КАЖДЫЙ push в main. Финальный полный гейт на точном релизном SHA перенесён в release.yml:
        джоба `full-gate` вызывает ТОТ ЖЕ package-quality как reusable (`workflow_call`), а джоба
        `release` зависит от неё и идёт только при её успехе. Per-step `if` заменён условием джобы.
        """
        wf = yaml.safe_load((KIT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8"))
        job = wf["jobs"]["release"]
        # ИНВАРИАНТ ШВА (сильнее прежнего): тег выходит только когда выпуск нужен И полный
        # обязательный набор ЗЕЛЁНЫЙ на релизном SHA. Оба условия — в `if` джобы release.
        job_if = str(job.get("if"))
        assert "needs.check.outputs.needed == 'true'" in job_if, \
            f"release перестал быть условным на нужде выпуска: {job_if!r}"
        assert "needs.full-gate.result == 'success'" in job_if, \
            f"release больше не привязан к зелёному полному набору на релизном SHA: {job_if!r}"
        # Полный набор на релизном SHA — вызов того же package-quality, что отдаёт обязательные
        # контексты на PR (одно определение job'ов, релизный гейт не расходится с PR-гейтом).
        full = wf["jobs"]["full-gate"]
        assert str(full.get("uses", "")).endswith("package-quality.yml"), full
        assert "full-gate" in job["needs"], job["needs"]
        # full-gate поднимается ТОЛЬКО когда выпуск нужен — обычные merge полный набор не платят.
        assert "needs.check.outputs.needed == 'true'" in str(full.get("if")), full.get("if")
        # Триггер — push в main (каждый merge рассматривается дешёвой джобой check); привязка к
        # зелёному набору держится через needs/if выше, а не через слепой workflow_run.
        trig = wf.get("on") or wf.get(True) or {}
        assert "push" in trig and "main" in str(trig["push"].get("branches")), trig

    def test_the_old_shrug_is_gone(self):
        """Проверяем ИСПОЛНЯЕМЫЕ строки, а не текст файла: первая версия этого теста поймала мой же
        комментарий, который цитирует прежнюю формулировку, — то есть проверяла слова, а не код."""
        text = (KIT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        code = "\n".join(l for l in text.splitlines() if not l.strip().startswith("#"))
        assert "AI Ops Kit $TAG\" > " not in code, \
            "прежнее поведение вернулось: пустые записки вместо отказа"
        assert "записки будут краткими" not in code, \
            "прежнее поведение вернулось: выпуск снова выходит с пустой историей"


class TestMutationGateIsAPreconditionOfRelease:
    """Четвёртые ворота — мутационный гейт СИНХРОННО перед выпуском (работа `mutation-gate-on-release`).

    ЗАМЕР: `test_every_declared_probe_of_the_kit_kills_its_mutant` (~6 мин) доказывает, что тесты кита
    вообще ловят регрессии. Он жил ТОЛЬКО в nightly-quality.yml (cron + push в main), а release.yml
    раньше триггерился по `workflow_run` от package-quality и его не дожидался — то есть тег/Release
    могли выйти на коммите, для которого гейт не прогонялся (ночь на расписании может лечь на другой
    SHA). Ждать nightly нельзя: расписание не гарантирует прогон ИМЕННО релизного коммита. Значит гейт
    обязан гнаться в самом release.yml, синхронно, на релизном SHA, и его падение обязано ронять джобу.

    2026-10-26 (#1376): release.yml теперь триггерится по push в main и сам вызывает полный набор на
    релизном SHA (джоба `full-gate`, `workflow_call`); мутационный гейт по-прежнему стоит синхронно в
    джобе `release` на том же релизном коммите. Вся джоба условна на нужде выпуска, поэтому per-step
    `if` на мутационном шаге больше не нужен — 6 минут не тратятся на обычных merge.

    2026-12-07: гейт вынесен из `release` в джобу `mutation-gate` (3 части реестра параллельно, ~3.5 мин
    вместо ~10.5 мин после full-gate). Предусловие держится зависимостью: `release` ждёт `mutation-gate`
    и требует его success.

    Проверяется СТРУКТУРА workflow (какая джоба, с каким `if`, от чего зависит), а не текст файла:
    достаточно, чтобы снятие условия, зависимости или самого шага поймал хотя бы один assert."""

    def _jobs(self):
        wf = yaml.safe_load((KIT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8"))
        return wf["jobs"]

    def _gate(self):
        return self._jobs()["mutation-gate"]

    def _mutation_step(self):
        for s in self._gate()["steps"]:
            if "pytest" in str(s.get("run", "")) and "test_mutation_probe" in str(s.get("run", "")):
                return s
        raise AssertionError("в release.yml нет шага, вызывающего мутационный гейт")

    def test_release_job_runs_the_mutation_gate(self):
        """Мутационный гейт вызывается тем же тестом, что и в nightly — не пересказом, а прогоном."""
        run = str(self._mutation_step()["run"])
        assert "test_mutation_probe.py" in run, run
        assert "-m nightly" in run, (
            f"гейт зовётся не тем маркером, что в nightly-quality — гарантии синхронности нет: {run}")

    def test_the_mutation_gate_is_conditional_on_need_release(self):
        """Минуты не тратятся, когда выпуск не нужен: джоба гейта условна на нужде выпуска."""
        assert "needs.check.outputs.needed == 'true'" in str(self._gate().get("if")), self._gate().get("if")

    def test_the_tag_waits_for_every_shard_of_the_gate(self):
        """ПОРЯДОК — суть предусловия: тег создаёт `release`, а она ждёт гейт и требует его success.
        Результат матричной джобы — success, только если прошли ВСЕ части."""
        release = self._jobs()["release"]
        assert "mutation-gate" in release["needs"], release["needs"]
        assert "needs.mutation-gate.result == 'success'" in str(release["if"]), release["if"]

    def test_shards_cover_the_whole_registry(self):
        """Части матрицы — 1..N одного N: ни одна треть реестра не выпала."""
        shards = self._gate()["strategy"]["matrix"]["shard"]
        n = int(shards[0].split("/")[1])
        assert sorted(shards) == [f"{k}/{n}" for k in range(1, n + 1)], shards
        assert self._mutation_step()["env"]["AI_OPS_MUTATION_SHARD"] == "${{ matrix.shard }}"

    def test_the_gate_shares_the_release_commit(self):
        """Гейт гонится на релизном SHA: checkout на `github.sha` — релизный merge-коммит."""
        checkout = next(s for s in self._gate()["steps"] if "checkout" in str(s.get("uses", "")))
        assert "github.sha" in str(checkout.get("with", {}).get("ref", "")), checkout


@pytest.mark.unit
def test_the_pr_title_is_gated_by_the_same_pattern_as_commits():
    """Заголовок PR — это тема будущего коммита, и правило обязано действовать ТАМ, где решается.

    ЗАМЕР 20.08.2026. PR #211 влит squash'ем; его человекочитаемый заголовок стал темой коммита на
    main. `cz check` в ветке смотрел коммиты ВЕТКИ — там всё было по формату — и о заголовке не
    знал ничего. После мержа main покраснел на lint, и КАЖДАЯ ветка от него унаследовала красный.
    Переписать защищённую историю нельзя, значит правило существовало и не исполнялось там, где
    решалось: то есть не работало.

    Проба стережёт ПАРУ. Точка включения сдвинута на один коммит только потому, что причина
    закрыта воротами на заголовок; сдвиг без ворот был бы дешёвым зелёным, а ворота без сдвига
    оставили бы main красным навсегда.
    """
    wf = (KIT / ".github" / "workflows" / "pr-smoke.yml").read_text(encoding="utf-8")
    assert "pull_request.title" in wf, "заголовок PR не проверяется — squash пронесёт его на main"
    assert "test_pr_title_is_conventional.py" in wf, (
        "шаг не зовёт пробу: проверка объявлена в workflow и не исполняется")
    probe = KIT / "tests" / "contracts" / "test_pr_title_is_conventional.py"
    assert probe.is_file(), "ворота ссылаются на пробу, которой нет"


@pytest.mark.unit
def test_moving_the_enforcement_point_carries_its_reason():
    """Точка включения формата — не число, которое двигают, когда мешает.

    Каждый её сдвиг обязан нести рядом записанную причину. Без этого правила гейт превращается в
    счётчик, который переставляют при каждом покраснении, и перестаёт значить что-либо.
    """
    txt = (KIT / "pyproject.toml").read_text(encoding="utf-8")
    i = txt.index("commit_format_enforced_after =")
    head = txt[max(0, i - 1400):i]
    assert "#" in head, "точка сдвинута без записанной причины"
    assert "squash" in head.lower() or "СДВИНУТО" in head, (
        "причина сдвига не названа рядом с самой точкой")
