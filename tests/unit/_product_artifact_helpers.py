"""Общие тестовые фикстуры продуктового плана и ROADMAP для advise/propose."""

def _write_roadmap(root, goal="dashboard"):
    (root / "ROADMAP.md").write_text(
        "# Roadmap\n\n## Сейчас\n"
        f"- `{goal}` — пользователь получает результат естественным запросом\n\n"
        "## Следующий результат\n- что-то меняется для пользователя\n",
        encoding="utf-8")


def _write_plan(root, goal="other", work_goal="other"):
    (root / "planning").mkdir(exist_ok=True)
    (root / "planning" / "plan.yaml").write_text(
        "schema_version: 1\n"
        "kind: delivery-plan\n"
        "goals:\n"
        f"  - id: {goal}\n"
        "    status: active\n"
        "    outcome:\n"
        "      user_can_do_the_thing: false\n"
        "work:\n"
        "  - id: w1\n"
        "    title: Первый шаг продукта\n"
        "    type: architecture\n"
        f"    goal: {work_goal}\n"
        "    status: todo\n"
        "    owner_role: architect\n"
        "    depends_on: []\n"
        "    write_scope: [src/]\n"
        "    value: high\n",
        encoding="utf-8")
