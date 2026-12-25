"""Общие данные трёх тестовых контуров ночного обзора: репозиторий и счётчики находок."""

import subprocess


def _build_repo(tmp_path):
    """Git-репозиторий с одним коммитом — минимум, на котором обзор осмыслен."""
    root = tmp_path / "product"
    root.mkdir()
    (root / "README.md").write_text("# p\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    for k, v in (("user.email", "t@t.t"), ("user.name", "t")):
        subprocess.run(["git", "-C", str(root), "config", k, v], check=True)
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-qm", "init"], check=True)
    return root


def _findings(**counts):
    """Синтетические находки: {check: n} -> n записей `ok is False` для этой проверки."""
    out = []
    for check, n in counts.items():
        for _ in range(int(n)):
            out.append({"check": check, "subject": check, "ok": False, "detail": "расхождение"})
    return out
