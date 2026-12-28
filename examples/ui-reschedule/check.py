"""Локальный пример для Playwright. Запуск из корня Kit, см. README.md."""
import json
import os
from pathlib import Path
import subprocess
import sys

import yaml
from playwright.sync_api import expect, sync_playwright

from ai_ops_kit.ui import experience_contract, storybook_adapter, ui_evidence_collect

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def inspect_state(page, out, name, axe):
    expect(page.locator("main")).to_be_visible()
    if page.evaluate("document.documentElement.scrollWidth > innerWidth"):
        raise ValueError(f"Переполнение: {name}")
    page.screenshot(path=out / f"{name}.png", full_page=True)
    if not page.evaluate("!!window.axe"):
        page.add_script_tag(path=axe)
    result = page.evaluate("axe.run()")
    save(out / f"{name}.json", result)
    if not result["passes"] or result["violations"]:
        raise ValueError([item["id"] for item in result["violations"]])


def exercise(page, out, axe, mobile):
    url = (out / "index.html").as_uri()
    page.goto((out / "before.html").as_uri())
    page.screenshot(path=out / "before.png", full_page=True)
    page.get_by_role("combobox").select_option("14:30")
    page.get_by_role("button").click()
    expect(page.locator("strong")).to_have_text("14:30")
    for name, text in [("empty", "Свободных мест нет"), ("loading", "Проверяем")]:
        page.goto(url + "#" + name)
        page.reload()
        expect(page.get_by_role("status")).to_contain_text(text)
        expect(page.get_by_role("button")).to_have_count(0)
        inspect_state(page, out, name, axe)
    for suffix in ("", "#error"):
        page.goto(url + suffix)
        page.reload()
        button = page.get_by_role("button")
        expect(button).to_be_disabled()
        if not suffix:
            inspect_state(page, out, "after", axe)
        radio = page.get_by_role("radio", name="14:30")
        if mobile:
            radio.tap()
        else:
            page.keyboard.press("Tab")
            expect(page.get_by_role("radio", name="12:00")).to_be_focused()
            page.keyboard.press("ArrowRight")
            expect(radio).to_be_focused()
            expect(page.locator("label:has(:focus-visible)")).to_have_css("outline-style", "solid")
            page.keyboard.press("Tab")
            expect(button).to_be_focused()
        expect(radio).to_be_checked()
        expect(page.locator("time")).to_have_text("10:00")
        expect(button).to_have_accessible_name("Перенести на 14:30")
        confirm = button.tap if mobile else lambda: page.keyboard.press("Enter")
        confirm()
        if suffix:
            expect(page.get_by_role("alert")).to_contain_text("ещё раз")
            expect(page.locator("time")).to_have_text("10:00")
            expect(radio).to_be_checked()
            inspect_state(page, out, "error", axe)
            confirm()
        expect(page.locator("time")).to_have_text("14:30")
        expect(page.get_by_role("status")).to_be_focused()
        expect(page.get_by_role("status")).to_contain_text("18 мая в 14:30")
        if not suffix:
            inspect_state(page, out, "success", axe)


def main(out, axe):
    if not __debug__ or ROOT in out.parents or out == ROOT:
        raise ValueError("Нужен новый каталог вне Kit и обычный Python")
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT).decode().strip()

    sha = git("rev-parse", "HEAD")
    if git("status", "--porcelain"):
        raise ValueError("Нужна чистая версия Kit")
    out.mkdir()
    contract = HERE / "experience.yaml"
    model = yaml.safe_load(contract.read_text(encoding="utf-8"))
    spec = experience_contract.process_contract(contract)
    if "error" in spec or experience_contract.undeclared_required_states(model):
        raise ValueError(spec)
    save(out / "contract.json", spec)
    widths = [item["min_width"] for item in model["responsive"]]
    if widths != [360, 768, 1280]:
        raise ValueError("Сверьте матрицу устройств")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get("CHROMIUM"))
        for width in widths:
            folder = out / str(width)
            folder.mkdir()
            for name in ("before.html", "index.html"):
                source = f"{sha}:examples/ui-reschedule/{name}"
                (folder / name).write_bytes(subprocess.check_output(["git", "show", source], cwd=ROOT))
            page = browser.new_page(viewport={"width": width, "height": 800},
                                    has_touch=width < 1280, offline=True)
            exercise(page, folder, axe, width < 1280)
            page.close()
        version = browser.version
        browser.close()
    evidence = out / ".ai/ui-evidence"
    evidence.mkdir(parents=True)
    (out / ".ai/repository-profile.yaml").write_text(
        "kind: repository-profile\nui_evidence:\n  profile: static-html\n", encoding="utf-8")
    meta = dict(commit_sha=sha, browser_executions=len(widths), chromium=version, widths=widths)
    save(evidence / "interaction.json", dict(meta, status="pass"))
    save(evidence / "axe.json", dict(meta, violations=[]))
    ui_evidence_collect.collect(out, sha)
    bundle = storybook_adapter.build_bundle(out)
    gates = storybook_adapter.evidence_for_gate(bundle, expected_sha=sha)
    assert bundle["commit_sha"] == sha and bundle["interaction_tests"]["status"] == "pass"
    assert gates["accessibility_review"]["deterministic_status"] == "pass"
    assert gates["visual_regression"]["deterministic_status"] == "not_run"
    stale = storybook_adapter.evidence_for_gate(bundle, expected_sha="0" * 40)
    assert all(item["deterministic_status"] == "not_run" for item in stale.values())
    save(out / "result.json", dict(meta, gates=gates, stale=stale))
    print(sha, version, widths)


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
