"""Опциональный bounded reader сохраняет прежний collector fingerprint."""
import hashlib
import os
import stat

import pytest

from ai_ops_kit.shared import claim_provenance as receipts


def test_bounded_reader_preserves_default_digest_and_observes_real_inputs(tmp_path):
    (tmp_path / ".gitignore").write_text("local.txt\n", encoding="utf-8")
    path = tmp_path / "local.txt"
    path.write_text("first input", encoding="utf-8")
    observed = []
    def bounded(path):
        observed.append(path.name)
        return hashlib.sha256(path.read_bytes()).hexdigest()
    original = receipts.tree_digest(tmp_path)
    assert receipts.tree_digest(tmp_path, file_hasher=bounded, max_entries=10) == original
    assert "local.txt" in observed
    path.write_text("changed input", encoding="utf-8")
    changed = receipts.tree_digest(tmp_path, file_hasher=bounded, max_entries=10)
    assert changed != original and changed == receipts.tree_digest(tmp_path)


@pytest.mark.parametrize("budget", [True, 0, -1, 1.5])
def test_invalid_entry_budget_refuses(tmp_path, budget):
    with pytest.raises(ValueError, match="max_entries"):
        receipts.tree_digest(tmp_path, max_entries=budget)


def test_entry_budget_refuses_before_reading_excess_inputs(tmp_path):
    for name in ("one", "two"):
        (tmp_path / name).write_text("input", encoding="utf-8")
    def must_not_read(path):
        pytest.fail("over-budget tree was read")
    with pytest.raises(ValueError, match="max_entries"):
        receipts.tree_digest(tmp_path, file_hasher=must_not_read, max_entries=1)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFO is POSIX-specific")
def test_strict_reader_refuses_special_input_without_opening_it(tmp_path):
    path = tmp_path / "input.fifo"
    os.mkfifo(path)
    assert stat.S_ISFIFO(path.lstat().st_mode)
    def must_not_open(path):
        pytest.fail("special file reached hasher")
    with pytest.raises(ValueError, match="не обычный файл"):
        receipts.tree_digest(tmp_path, file_hasher=must_not_open, max_entries=10)
