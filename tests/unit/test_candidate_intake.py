"""Автонарезка задач-кандидатов и приёмка пачкой (эпик auto-slice-candidates).

Доказывает семь свойств на ФИКСТУРАХ (чистые, без живого плана репозитория):
  1. непокрытое направление роадмапа (исходы есть, работ нет) даёт кандидата;
  2. покрытое направление (под ним есть работа) кандидата НЕ даёт;
  3. открытая находка из findings/from-children даёт кандидата — union обоих источников её включает;
  4. plan.yaml НЕ меняется листингом/сухим прогоном (байт-в-байт);
  5. после приёмки (apply) принятый кандидат — work item плана, а комментарии/работы уцелели;
  6. повторная приёмка того же кандидата дубля не создаёт (идемпотентность);
  7. закрытая находка (became_work) кандидата НЕ даёт.

Приёмка — ЕДИНСТВЕННОЕ место, что пишет план; без apply=True не пишется ничего (предохранитель:
кит сам активную работу не дописывает — решает владелец).
"""
from __future__ import annotations

import yaml
import pytest

from ai_ops_kit.engops import kit_feedback
from ai_ops_kit.intelligence import roadmap_candidates as rc
from ai_ops_kit.planning import candidate_intake as ci
from ai_ops_kit.planning import delivery_plan as dp
from ai_ops_kit.cli.candidates_cli import gather_candidates

pytestmark = pytest.mark.unit


# Комментарий-канарейка: приёмка обязана его сохранить (plan.yaml насыщен комментариями, ruamel нет).
_CANARY = "# CANARY-KEEP-ME: этот комментарий обязан пережить приёмку кандидатов"

_PLAN_TEXT = f"""# planning/plan.yaml — фикстура авто-нарезки кандидатов.
schema_version: 1
kind: delivery-plan

goals:
  - id: covered-direction
    title: Покрытое направление
    outcome:
      shipped_thing: false
  - id: uncovered-direction
    title: Непокрытое направление
    outcome:
      new_thing: false

work:
  {_CANARY}
  - id: existing-work
    title: Существующая работа под покрытым направлением
    type: engineering
    goal: covered-direction
    status: todo
    owner_role: engineer
    write_scope: [src/]
"""


def _fixture_repo(tmp_path):
    (tmp_path / "planning").mkdir(parents=True, exist_ok=True)
    (tmp_path / "planning" / "plan.yaml").write_text(_PLAN_TEXT, encoding="utf-8")
    return tmp_path


def _write_obs(kit_root, oid, *, state, cls="defect", child="bnbm"):
    d = kit_root / kit_feedback.KIT_DIR
    d.mkdir(parents=True, exist_ok=True)
    doc = {"schema_version": 1, "kind": "KitObservation", "id": oid,
           "at": "2026-09-21T00:00:00+00:00", "statement": f"наблюдение {oid} из прогона",
           "observation_class": cls, "severity": "p1", "state": state,
           "child": {"name": child, "path": f"/tmp/{child}"},
           "evidence": [{"kind": "note", "text": "e"}]}
    (d / f"{oid}.yaml").write_text(yaml.safe_dump(doc, allow_unicode=True), encoding="utf-8")


# ── 1 + 2: направления роадмапа ──────────────────────────────────────────────────────────────────

def test_uncovered_direction_yields_candidate(tmp_path):
    repo = _fixture_repo(tmp_path)
    proj = rc.project_uncovered_directions(repo)
    assert proj["readable"] is True
    ids = [c["id"] for c in proj["candidates"]]
    assert "cand-dir-uncovered-direction" in ids
    c = next(c for c in proj["candidates"] if c["id"] == "cand-dir-uncovered-direction")
    assert c["source"] == "roadmap-direction"
    assert c["source_goal"] == "uncovered-direction"
    assert c["status"] == "draft" and c["active"] is False
    assert c["requires_human_decision"] is True


def test_covered_direction_yields_no_candidate(tmp_path):
    repo = _fixture_repo(tmp_path)
    ids = [c["id"] for c in rc.project_uncovered_directions(repo)["candidates"]]
    assert "cand-dir-covered-direction" not in ids


def test_missing_plan_is_honest_unknown_not_empty(tmp_path):
    """Плана нет — честное «не знаю» (readable: false), а НЕ пустой список как «всё покрыто»."""
    proj = rc.project_uncovered_directions(tmp_path)  # без planning/plan.yaml
    assert proj["readable"] is False
    assert proj["candidates"] == []
    assert proj.get("note")


# ── 3 + 7: находки и union источников ────────────────────────────────────────────────────────────

def test_union_includes_open_finding_and_roadmap_direction(tmp_path):
    repo = _fixture_repo(tmp_path)
    _write_obs(repo, "obs-open", state="delivered")
    cands = gather_candidates(repo)
    ids = [c["id"] for c in cands]
    assert "cand-dir-uncovered-direction" in ids          # источник роадмапа
    assert any(c.get("source_observation") == "obs-open" for c in cands)  # источник находок


def test_closed_finding_yields_no_candidate(tmp_path):
    repo = _fixture_repo(tmp_path)
    _write_obs(repo, "obs-closed", state="became_work")
    cands = gather_candidates(repo)
    assert not any(c.get("source_observation") == "obs-closed" for c in cands)


# ── 4: сухой прогон не пишет ─────────────────────────────────────────────────────────────────────

def test_dry_run_does_not_touch_plan_file(tmp_path):
    repo = _fixture_repo(tmp_path)
    p = repo / "planning" / "plan.yaml"
    before = p.read_bytes()
    rep = ci.accept_candidates(repo, ["cand-dir-uncovered-direction"],
                               rc.project_uncovered_directions(repo)["candidates"], apply=False)
    assert rep["applied"] is False
    assert len(rep["to_add"]) == 1
    assert p.read_bytes() == before          # байт-в-байт


# ── 5: приёмка добавляет работу и сохраняет комментарии/работы ───────────────────────────────────

def test_accept_adds_work_and_preserves_comments(tmp_path):
    repo = _fixture_repo(tmp_path)
    p = repo / "planning" / "plan.yaml"
    cands = rc.project_uncovered_directions(repo)["candidates"]
    rep = ci.accept_candidates(repo, ["cand-dir-uncovered-direction"], cands, apply=True)
    assert rep["applied"] is True
    assert [it["id"] for it in rep["to_add"]] == ["uncovered-direction"]

    text = p.read_text(encoding="utf-8")
    assert _CANARY in text                                  # комментарий уцелел
    assert "id: existing-work" in text                      # прежняя работа уцелела

    plan = dp.load(repo)
    work_ids = {w["id"] for w in dp.items(plan)}
    assert "uncovered-direction" in work_ids and "existing-work" in work_ids
    new = next(w for w in dp.items(plan) if w["id"] == "uncovered-direction")
    assert new["status"] == "todo"
    assert new["goal"] == "uncovered-direction"
    assert new["source"] == "roadmap-direction"

    # Итоговый план обязан проходить validate (валидные type/owner_role/goal/status).
    report = dp.validate(plan, root=repo)
    assert report["errors"] == [], report["errors"]


# ── 6: идемпотентность ───────────────────────────────────────────────────────────────────────────

def test_reaccept_is_idempotent(tmp_path):
    repo = _fixture_repo(tmp_path)
    cands = rc.project_uncovered_directions(repo)["candidates"]
    ci.accept_candidates(repo, ["cand-dir-uncovered-direction"], cands, apply=True)

    # Второй прогон: кандидат уже стал работой — дубля быть не должно.
    rep2 = ci.accept_candidates(repo, ["cand-dir-uncovered-direction"], cands, apply=True)
    assert rep2["to_add"] == []
    assert "uncovered-direction" in rep2["skipped_existing"]

    plan = dp.load(repo)
    ids = [w["id"] for w in dp.items(plan)]
    assert ids.count("uncovered-direction") == 1            # ровно одна, не две


# ── F1: кандидат-находка без source_goal в МНОГОЦЕЛЕВОМ плане ─────────────────────────────────────

_FINDING_CAND = {
    "id": "cand-obs-x", "title": "Разобрать наблюдение из прогона", "type": "investigation",
    "owner_role": "product-manager", "status": "draft", "active": False,
    "requires_human_decision": True, "source": "child-finding",
    "source_observation": "obs-x", "rationale": "наблюдение из прогона дочки",
}


def test_finding_without_goal_in_multigoal_plan_is_skipped_not_written(tmp_path):
    """Кандидат-находка без направления в многоцелевом плане НЕ пишется молча (иначе work item без
    goal — ошибка валидатора): уходит в skipped_no_goal, план не тронут, валидатор проходит."""
    repo = _fixture_repo(tmp_path)                 # фикстура многоцелевая (2 цели)
    p = repo / "planning" / "plan.yaml"
    before = p.read_bytes()
    rep = ci.accept_candidates(repo, ["cand-obs-x"], [_FINDING_CAND], apply=True)
    assert rep["to_add"] == []
    assert rep["applied"] is False
    assert any(s["id"] == "cand-obs-x" for s in rep["skipped_no_goal"])
    assert p.read_bytes() == before                # байт-в-байт: ничего не записано
    assert dp.validate(dp.load(repo), root=repo)["errors"] == []


def test_finding_accepted_with_explicit_goal_is_valid(tmp_path):
    """С явным --goal кандидат-находка становится валидным work item с проставленным направлением."""
    repo = _fixture_repo(tmp_path)
    rep = ci.accept_candidates(repo, ["cand-obs-x"], [_FINDING_CAND],
                               goal="uncovered-direction", apply=True)
    assert rep["applied"] is True
    assert [it["id"] for it in rep["to_add"]] == ["obs-x"]
    plan = dp.load(repo)
    w = next(w for w in dp.items(plan) if w["id"] == "obs-x")
    assert w["goal"] == "uncovered-direction"
    assert dp.validate(plan, root=repo)["errors"] == []


def test_explicit_goal_that_does_not_resolve_is_refused(tmp_path):
    """--goal с несуществующей целью не пишет невалидный план: пропуск с внятной причиной."""
    repo = _fixture_repo(tmp_path)
    p = repo / "planning" / "plan.yaml"
    before = p.read_bytes()
    rep = ci.accept_candidates(repo, ["cand-obs-x"], [_FINDING_CAND],
                               goal="no-such-goal", apply=True)
    assert rep["to_add"] == [] and rep["applied"] is False
    assert any(s["id"] == "cand-obs-x" for s in rep["skipped_no_goal"])
    assert p.read_bytes() == before


# ── F2: коллизия slug между источниками ──────────────────────────────────────────────────────────

def test_slug_collision_reported_honestly_not_as_existing(tmp_path):
    """`cand-dir-foo` и `cand-foo` дают один slug `foo`: второй — НЕ «уже в плане», а честная коллизия
    источников (skipped_collision с указанием, с кем схлопнулся). Дубль не пишется, план валиден."""
    repo = _fixture_repo(tmp_path)
    cands = [
        {"id": "cand-dir-foo", "title": "Из направления", "type": "improvement",
         "owner_role": "product-manager", "source": "roadmap-direction",
         "source_goal": "uncovered-direction", "rationale": "a"},
        {"id": "cand-foo", "title": "Из находки", "type": "investigation",
         "owner_role": "product-manager", "source": "child-finding", "rationale": "b"},
    ]
    rep = ci.accept_candidates(repo, ["cand-dir-foo", "cand-foo"], cands, apply=True)
    assert [it["id"] for it in rep["to_add"]] == ["foo"]
    assert rep["skipped_existing"] == []                    # НЕ «уже есть»
    assert len(rep["skipped_collision"]) == 1
    assert rep["skipped_collision"][0]["id"] == "cand-foo"
    assert rep["skipped_collision"][0]["clashes_with"] == "cand-dir-foo"
    plan = dp.load(repo)
    assert [w["id"] for w in dp.items(plan)].count("foo") == 1
    assert dp.validate(plan, root=repo)["errors"] == []


# ── F3/F4: непокрытые ветки дописывания текста ──────────────────────────────────────────────────

_SINGLE_GOAL_HEAD = """schema_version: 1
kind: delivery-plan
goals:
  - id: only-goal
    title: Одно направление
    outcome:
      x: false
"""

_WORK_BLOCK = """work:
  # KEEP-TRAILING-CANARY
  - id: existing
    title: Есть работа
    type: engineering
    goal: only-goal
    status: todo
    owner_role: engineer
    write_scope: [src/]
"""

_NEW_CAND = {"id": "cand-dir-added", "title": "Новая работа", "type": "improvement",
             "owner_role": "product-manager", "source": "roadmap-direction",
             "source_goal": "only-goal", "rationale": "r"}


def _write_plan(tmp_path, text):
    (tmp_path / "planning").mkdir(parents=True, exist_ok=True)
    p = tmp_path / "planning" / "plan.yaml"
    p.write_text(text, encoding="utf-8")
    return p


def test_append_when_work_is_not_the_last_block(tmp_path):
    """`work:` не последний top-level блок: вставка ПЕРЕД следующим ключом, план остаётся валиден."""
    text = _SINGLE_GOAL_HEAD + _WORK_BLOCK + "notes: хвостовой верхнеуровневый блок после work\n"
    p = _write_plan(tmp_path, text)
    rep = ci.accept_candidates(tmp_path, ["cand-dir-added"], [_NEW_CAND], apply=True)
    assert rep["applied"] is True
    out = p.read_text(encoding="utf-8")
    assert "notes: хвостовой" in out                        # хвостовой блок уцелел
    assert out.index("id: added") < out.index("notes:")     # вставлено ВНУТРЬ work, до notes
    plan = dp.load(tmp_path)                                 # парсится
    assert "added" in {w["id"] for w in dp.items(plan)}
    assert dp.validate(plan, root=tmp_path)["errors"] == []


def test_append_when_file_has_no_trailing_newline(tmp_path):
    """Файл без финального перевода строки — дописывание всё равно даёт валидный YAML."""
    text = (_SINGLE_GOAL_HEAD + _WORK_BLOCK).rstrip("\n")    # без финального \n
    p = _write_plan(tmp_path, text)
    assert not p.read_text(encoding="utf-8").endswith("\n")
    rep = ci.accept_candidates(tmp_path, ["cand-dir-added"], [_NEW_CAND], apply=True)
    assert rep["applied"] is True
    plan = dp.load(tmp_path)
    assert "added" in {w["id"] for w in dp.items(plan)}
    assert dp.validate(plan, root=tmp_path)["errors"] == []


def test_flow_style_work_block_is_refused_without_writing(tmp_path):
    """work: во flow-стиле (`[]`) — дописывать вслепую нельзя: ошибка, и на диск ничего не легло."""
    text = _SINGLE_GOAL_HEAD + "work: []\n"
    p = _write_plan(tmp_path, text)
    before = p.read_bytes()
    rep = ci.accept_candidates(tmp_path, ["cand-dir-added"], [_NEW_CAND], apply=True)
    assert rep["applied"] is False
    assert rep.get("error") and "work" in rep["error"]
    assert p.read_bytes() == before                         # F4: не записано ничего


# ── decline: снятие наблюдения-кандидата как неактуального (#1386) ─────────────────────────────────
#
# Доказываем: (1) decline записывает решение (resolved + причина) в наблюдение-источник; (2) снятый
# кандидат уходит из активной очереди И НЕ деривируется снова; (3) decline без причины отвергается и
# источник не трогается; (4) НОВОЕ отличное наблюдение всё так же даёт кандидата (снятие одного не
# глушит будущие); (5) кандидат не-находки (роадмап) снять нечем — honest skip; (6) план не тронут.

def _obs_doc(kit_root, oid):
    kp = kit_root / kit_feedback.KIT_DIR / f"{oid}.yaml"
    return yaml.safe_load(kp.read_text(encoding="utf-8"))


def test_decline_records_resolved_with_reason_and_removes_from_queue(tmp_path):
    repo = _fixture_repo(tmp_path)
    _write_obs(repo, "obs-stale", state="delivered")
    assert any(c.get("source_observation") == "obs-stale" for c in gather_candidates(repo))

    rep = ci.decline_candidates(repo, ["cand-obs-stale"], gather_candidates(repo),
                                reason="уже исправлено в текущей версии кита")
    assert rep["declined"] == ["obs-stale"] and rep["errors"] == []

    doc = _obs_doc(repo, "obs-stale")
    assert doc["state"] == "resolved"
    assert doc["state_reason"] == "уже исправлено в текущей версии кита"
    assert doc.get("decided_at")                              # когда — записано

    # Ре-деривация на следующем прогоне НЕ воскрешает снятого кандидата.
    assert not any(c.get("source_observation") == "obs-stale" for c in gather_candidates(repo))


def test_decline_without_reason_is_refused_and_source_untouched(tmp_path):
    repo = _fixture_repo(tmp_path)
    _write_obs(repo, "obs-keep", state="delivered")
    rep = ci.decline_candidates(repo, ["cand-obs-keep"], gather_candidates(repo), reason="  ")
    assert rep["declined"] == [] and rep["errors"]
    assert _obs_doc(repo, "obs-keep")["state"] == "delivered"   # источник не тронут
    assert any(c.get("source_observation") == "obs-keep" for c in gather_candidates(repo))


def test_decline_unknown_id_is_reported_not_silent(tmp_path):
    repo = _fixture_repo(tmp_path)
    rep = ci.decline_candidates(repo, ["cand-obs-nope"], gather_candidates(repo), reason="x")
    assert rep["declined"] == [] and rep["skipped_unknown"] == ["cand-obs-nope"]


def test_declining_one_observation_does_not_mute_a_new_distinct_one(tmp_path):
    repo = _fixture_repo(tmp_path)
    _write_obs(repo, "obs-old", state="delivered")
    ci.decline_candidates(repo, ["cand-obs-old"], gather_candidates(repo), reason="исправлено")
    # Новое, ОТЛИЧНОЕ наблюдение приходит позже — оно обязано всплыть кандидатом.
    _write_obs(repo, "obs-new", state="delivered")
    ids = [c.get("source_observation") for c in gather_candidates(repo)]
    assert "obs-new" in ids and "obs-old" not in ids


def test_decline_of_non_observation_candidate_is_honest_skip(tmp_path):
    repo = _fixture_repo(tmp_path)
    cands = rc.project_uncovered_directions(repo)["candidates"]       # роадмап-кандидат (не находка)
    rep = ci.decline_candidates(repo, ["cand-dir-uncovered-direction"], cands, reason="не надо")
    assert rep["declined"] == []
    assert rep["skipped_unsupported"] and \
        rep["skipped_unsupported"][0]["id"] == "cand-dir-uncovered-direction"


def test_decline_does_not_touch_plan_file(tmp_path):
    repo = _fixture_repo(tmp_path)
    _write_obs(repo, "obs-stale", state="delivered")
    p = repo / "planning" / "plan.yaml"
    before = p.read_bytes()
    ci.decline_candidates(repo, ["cand-obs-stale"], gather_candidates(repo), reason="исправлено")
    assert p.read_bytes() == before                          # decline — не accept: план байт-в-байт


# ── CLI-обвязка `candidates decline` (глагол доходит до операции; причина обязательна) ─────────────

class _Args:
    """Минимальный argparse-намеспейс для run_candidates (как у реального CLI)."""
    def __init__(self, rest, *, why=None, json=False, all=False, goal=None, apply=False):
        self.rest, self.why, self.json, self.all, self.goal, self.apply = \
            rest, why, json, all, goal, apply


def test_cli_decline_verb_reaches_operation_and_suppresses(tmp_path):
    from ai_ops_kit.cli.candidates_cli import run_candidates
    repo = _fixture_repo(tmp_path)
    _write_obs(repo, "obs-cli", state="delivered")
    rc_code = run_candidates(repo, _Args(["decline", "cand-obs-cli"], why=["исправлено в ките"]))
    assert rc_code == 0
    assert _obs_doc(repo, "obs-cli")["state"] == "resolved"
    assert not any(c.get("source_observation") == "obs-cli" for c in gather_candidates(repo))


def test_cli_decline_without_why_is_refused(tmp_path):
    from ai_ops_kit.cli.candidates_cli import run_candidates
    repo = _fixture_repo(tmp_path)
    _write_obs(repo, "obs-cli2", state="delivered")
    rc_code = run_candidates(repo, _Args(["decline", "cand-obs-cli2"], why=None))
    assert rc_code == 1                                       # причина обязательна → ошибка
    assert _obs_doc(repo, "obs-cli2")["state"] == "delivered"


def test_cli_decline_without_id_asks_for_id(tmp_path):
    from ai_ops_kit.cli.candidates_cli import run_candidates
    repo = _fixture_repo(tmp_path)
    assert run_candidates(repo, _Args(["decline"], why=["x"])) == 2   # нет id кандидата


def test_cli_accept_still_works_after_decline_added(tmp_path):
    from ai_ops_kit.cli.candidates_cli import run_candidates
    repo = _fixture_repo(tmp_path)
    rc_code = run_candidates(repo, _Args(["accept", "cand-dir-uncovered-direction"]))
    assert rc_code == 0
    plan = dp.load(repo)
    assert "uncovered-direction" in {w["id"] for w in dp.items(plan)}


@pytest.mark.parametrize("as_json", [False, True])
@pytest.mark.parametrize("state", ["missing", "corrupt", "flow"])
def test_accept_error_names_the_next_step_for_declared_plan(tmp_path, capsys, as_json, state):
    import json
    import re
    from ai_ops_kit.cli import ai_ops_cli

    rel = "product/работы.yaml"
    (tmp_path / ".ai-ops.yaml").write_text(
        yaml.safe_dump({"product_operating_model": {"paths": {"plan": rel}}}, allow_unicode=True),
        encoding="utf-8")
    plan = tmp_path / rel
    if state != "missing":
        plan.parent.mkdir()
        value = "goals: [\n" if state == "corrupt" else _PLAN_TEXT.split("work:\n")[0] + "work: []\n"
        plan.write_text(value, encoding="utf-8")
    before = plan.read_bytes() if plan.exists() else None
    args = ["candidates", str(tmp_path), "accept", "cand-dir-uncovered-direction"]
    assert ai_ops_cli.main(args + (["--json"] if as_json else [])) == 1
    out = capsys.readouterr().out
    if as_json:
        result = json.loads(out)
        assert result["applied"] is False
        assert result["error"]
        hint = result["next_step"]
        detail = result["error"] + "\n" + hint
    else:
        detail = hint = out
    assert rel in detail.replace("\\", "/")
    if state == "missing":
        suggested = re.search(r"\./ai-ops (\S+)", hint)
        assert suggested and suggested[1] == "bootstrap"
        assert ai_ops_cli.main([suggested[1], str(tmp_path), "--json"]) == 0
        preview = json.loads(capsys.readouterr().out)
        assert rel in preview["will_write"]
    else:
        assert ("Исправьте" if state == "corrupt" else "work:") in hint
        assert "bootstrap" not in hint
    assert (plan.read_bytes() if plan.exists() else None) == before
    if state == "flow":
        plan.write_bytes(before.replace(b"work: []", b"work:"))
        assert ai_ops_cli.main(args + ["--json"]) == 0
        assert json.loads(capsys.readouterr().out)["applied"] is True
        written = yaml.safe_load(plan.read_bytes())
        assert [w["id"] for w in written["work"]] == ["uncovered-direction"]


@pytest.mark.parametrize("obstacle", ["directory", "dangling", "bytes", "work", "goals"])
def test_unusable_plan_is_an_actionable_refusal_before_any_work(tmp_path, obstacle, capsys):
    import json
    from ai_ops_kit.cli import ai_ops_cli

    path = tmp_path / "planning" / "plan.yaml"
    path.parent.mkdir()
    if obstacle == "directory":
        path.mkdir()
    elif obstacle == "dangling":
        try:
            path.symlink_to("missing-target")
        except OSError:
            pytest.skip("создание ссылок недоступно")
    else:
        path.write_bytes({"bytes": b"work: \xff\n", "work": b"work: true\n",
                          "goals": b"goals: 1\n"}[obstacle])
    assert ai_ops_cli.main(["candidates", str(tmp_path), "accept", "example", "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["applied"] is False
    assert "plan.yaml" in report["error"] and "bootstrap" not in report["next_step"]
    if obstacle == "directory":
        assert ai_ops_cli.main(["bootstrap", str(tmp_path), "--apply", "--json"]) == 1
        assert not (tmp_path / "ROADMAP.md").exists()
        assert list(path.iterdir()) == []


@pytest.mark.parametrize("as_json", [False, True])
@pytest.mark.parametrize("state", ["missing", "corrupt"])
def test_bulk_accept_unreadable_plan_is_not_an_empty_queue(tmp_path, capsys, state, as_json):
    import json
    from ai_ops_kit.cli import ai_ops_cli

    path = tmp_path / "planning" / "plan.yaml"
    path.parent.mkdir()
    args = ["candidates", str(tmp_path), "accept", "--all"]
    if as_json:
        args.append("--json")
    if state == "corrupt":
        path.write_bytes(b"work: [\n")
    assert ai_ops_cli.main(args) == 1
    out = capsys.readouterr().out
    hint = "./ai-ops bootstrap" if state == "missing" else "Исправьте"
    if as_json:
        refusal = json.loads(out)
        assert refusal["applied"] is False and refusal["error"] and hint in refusal["next_step"]
    else:
        assert hint in out
    assert (path.read_bytes() if path.exists() else None) == (b"work: [\n" if state == "corrupt" else None)


def test_bulk_accept_recovers_then_reports_verified_empty_queue(tmp_path, capsys):
    import json
    from ai_ops_kit.cli import ai_ops_cli

    repo = _fixture_repo(tmp_path)
    path = dp.plan_path(repo)
    path.write_text("work: true\n", encoding="utf-8")
    args = ["candidates", str(repo), "accept", "--all", "--json"]
    assert ai_ops_cli.main(args) == 1
    assert json.loads(capsys.readouterr().out)["applied"] is False
    path.write_text(_PLAN_TEXT, encoding="utf-8")
    assert ai_ops_cli.main(args) == 0
    assert json.loads(capsys.readouterr().out)["applied"] is True
    accepted = path.read_bytes()
    assert [item["id"] for item in dp.items(dp.load(repo))].count("uncovered-direction") == 1
    assert ai_ops_cli.main(args) == 0
    assert json.loads(capsys.readouterr().out) == {
        "ok": True, "to_add": [], "skipped_existing": [], "applied": False, "reason": "кандидатов нет"}
    assert path.read_bytes() == accepted


@pytest.mark.parametrize("as_json", [False, True])
def test_list_keeps_child_finding_but_bulk_accept_refuses_partial_plan(tmp_path, capsys, as_json):
    import json
    from ai_ops_kit.cli import ai_ops_cli

    _write_obs(tmp_path, "obs-example", state="delivered")
    path = tmp_path / "planning" / "plan.yaml"
    path.parent.mkdir()
    path.write_bytes(b"goals: [\n")
    flags = ["--json"] if as_json else []
    argv = ["candidates", str(tmp_path)]
    assert ai_ops_cli.main(argv + flags) == 0
    output = capsys.readouterr().out
    if as_json:
        report = json.loads(output)
        assert [c["id"] for c in report["candidates"]] == ["cand-obs-example"]
        assert report["plan_readable"] is False and report["next_step"]
    else:
        assert "cand-obs-example" in output and "Список неполон" in output
        assert "candidates accept --all" not in output
    assert ai_ops_cli.main(argv + ["accept", "--all"] + flags) == 1
    if as_json:
        refusal = json.loads(capsys.readouterr().out)
        for field in ("to_add", "skipped_existing", "skipped_no_goal", "skipped_collision"):
            assert refusal[field] == []
    assert path.read_bytes() == b"goals: [\n"
    assert _obs_doc(tmp_path, "obs-example")["state"] == "delivered"
