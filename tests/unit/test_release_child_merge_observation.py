"""Native PR и настоящие два родителя подтверждают переход версии без записи в дочку."""
import base64
from copy import deepcopy
import json
import subprocess

import pytest

from ai_ops_kit.devtools import release_assembly, release_child_observation as child
from ai_ops_kit.integrations import github

REPO = "example/child"
PREFIX = "repos/" + REPO
VERSION, CONFIG = ".ai/managed/VERSION", ".ai-ops.yaml"


@pytest.fixture(scope="module")
def merged_history(tmp_path_factory):
    root = tmp_path_factory.mktemp("merged-child")

    def git(*args):
        return subprocess.check_output(["git", "-C", str(root), *args], stderr=subprocess.DEVNULL).decode().strip()

    def version(value):
        (root / VERSION).parent.mkdir(parents=True, exist_ok=True)
        (root / VERSION).write_text(value + "\n")
        (root / CONFIG).write_text(f"parent:\n  installed_version: {value}\n"
                                  '  update_channel: stable\n  update_policy: pr\n'
                                  '  allowed_version_range: ">=1.0.0 <3.0.0"\n  unrelated: private-value\n')
        git("add", ".")
        git("commit", "-qm", "version " + value)
        return git("rev-parse", "HEAD")

    git("init", "-q", "-b", "main")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    base = version("1.0.0")
    git("checkout", "-qb", "feature")
    feature = version("2.0.0")
    git("checkout", "-q", "main")
    (root / "notes.txt").write_text("main advanced\n")
    git("add", ".")
    git("commit", "-qm", "main advanced")
    before = git("rev-parse", "HEAD")
    git("merge", "--no-ff", "--no-edit", "feature")
    merge = git("rev-parse", "HEAD")
    git("commit", "--allow-empty", "-qm", "later")
    head = git("rev-parse", "HEAD")
    repo = {"id": 11, "full_name": REPO, "default_branch": "main"}
    pull = {"number": 2, "state": "closed", "merged": True, "merge_commit_sha": merge,
            "merged_at": "2026-12-29T12:00:00Z", "base": {"ref": "main", "sha": base, "repo": repo},
            "head": {"sha": feature}}
    pages = {"": repo, "git/ref/heads/main": {"ref": "refs/heads/main", "object": {"type": "commit", "sha": head}},
             "commits": [{"sha": feature}], f"commits/{feature}/pulls": [pull],
             f"commits/{merge}/pulls": [pull], "pulls/2": pull}
    commits = (base, before, feature, merge, head)
    for commit in commits:
        pages[f"git/commits/{commit}"] = {"sha": commit, "tree": {"sha": git("rev-parse", commit + "^{tree}")},
                                          "parents": [{"sha": p} for p in git("show", "-s", "--format=%P", commit).split()]}
        for directory in ("", ".ai", ".ai/managed"):
            tree = git("rev-parse", commit + ":" + directory)
            entries = []
            for line in git("ls-tree", "-l", tree).splitlines():
                mode, kind, oid, size, name = line.split()
                entry = {"mode": mode, "type": kind, "sha": oid, "path": name}
                if kind == "blob":
                    data = subprocess.check_output(["git", "-C", str(root), "cat-file", "blob", oid])
                    entry["size"] = int(size)
                    pages[f"git/blobs/{oid}"] = {"sha": oid, "encoding": "base64", "size": len(data),
                                                 "content": base64.encodebytes(data).decode()}
                entries.append(entry)
            pages[f"git/trees/{tree}"] = {"sha": tree, "tree": entries, "truncated": False}
    for ancestor in commits:
        for tip in commits:
            merge_base = git("merge-base", ancestor, tip)
            status = "identical" if ancestor == tip else "ahead" if merge_base == ancestor else "diverged"
            pages[f"compare/{ancestor}...{tip}"] = {"status": status, "base_commit": {"sha": ancestor},
                                                    "merge_base_commit": {"sha": merge_base}}
    return pages, git, base, before, feature, merge, head


@pytest.fixture
def merged_api(merged_history, monkeypatch):
    pages, git, base, before, feature, merge, head = merged_history
    pages, calls = deepcopy(pages), []
    monkeypatch.setattr(github, "_has_gh", lambda: True)

    def read(client, path, params=None, *, paginate=True):
        assert paginate is False and client.repo == REPO
        assert path == PREFIX or path.startswith(PREFIX + "/")
        calls.append((path, params))
        return deepcopy(pages[path[len(PREFIX):].lstrip("/")])

    monkeypatch.setattr(github.GitHubClient, "_gh_api", read)
    return pages, git, base, before, feature, merge, head, calls


@pytest.mark.parametrize("history", ["branch", "merge"])
def test_owner_cli_observes_real_merge_after_main_advanced(merged_api, monkeypatch, tmp_path, capsys, history):
    pages, git, base, before, feature, merge, head, calls = merged_api
    assert base != before and git("show", "-s", "--format=%P", merge).split() == [before, feature]
    assert git("show", f"{before}:{VERSION}") == "1.0.0"
    assert git("show", f"{merge}:{VERSION}") == git("show", f"{feature}:{VERSION}") == "2.0.0"
    if history == "merge":
        pages["commits"] = [{"sha": merge}]
    refs, tree = git("show-ref"), git("rev-parse", "HEAD^{tree}")
    monkeypatch.chdir(tmp_path)
    assert release_assembly.main(["cli", "--child-delivery", REPO]) == 0
    output = capsys.readouterr().out
    row = json.loads(output)["rows"][0]
    assert row["update_pr"] == {"state": "observed", "number": 2, "merge_sha": merge,
                                "merged_at": pages["pulls/2"]["merged_at"], "from_version": "1.0.0", "to_version": "2.0.0"}
    assert row["default_branch"]["sha"] == head
    assert row["policy"]["update_channel"] == "stable"
    assert row["production_runtime"] == row["production_restore"] == "unknown"
    assert "private-value" not in output and not list(tmp_path.iterdir())
    assert git("show-ref") == refs and git("rev-parse", "HEAD^{tree}") == tree and not git("status", "--porcelain")
    assert calls[-1][0] == PREFIX + "/git/ref/heads/main"


@pytest.mark.parametrize("case", ["wrong_head", "wrong_second_parent", "single_parent", "base_not_ancestor",
                                  "merge_not_ancestor", "head_version", "ambiguous", "unmerged", "missing_head",
                                  "foreign_base", "wrong_server_merge", "incomplete_compare"])
def test_unverified_merge_keeps_version_but_never_invents_delivery_pr(merged_api, case):
    pages, _, base, before, feature, merge, head, _ = merged_api
    pr = deepcopy(pages["pulls/2"])
    pages["pulls/2"] = pr
    parents = pages[f"git/commits/{merge}"]["parents"]
    if case == "wrong_head":
        pr["head"]["sha"] = base
    elif case == "wrong_second_parent":
        parents[1]["sha"] = before
    elif case == "single_parent":
        pages[f"git/commits/{merge}"]["parents"] = parents[:1]
    elif case == "base_not_ancestor":
        pr["base"]["sha"] = feature
    elif case == "merge_not_ancestor":
        pages[f"compare/{merge}...{head}"]["merge_base_commit"]["sha"] = base
    elif case == "head_version":
        pages["commits"] = [{"sha": merge}]
        pr["head"]["sha"], parents[1]["sha"] = base, base
    elif case == "ambiguous":
        pages[f"commits/{feature}/pulls"] *= 2
    elif case == "unmerged":
        pr["merged"] = False
    elif case == "missing_head":
        del pr["head"]
    elif case == "foreign_base":
        pr["base"]["repo"]["full_name"] = "other/child"
    elif case == "wrong_server_merge":
        pages["pulls/2"] = {**pr, "merge_commit_sha": head}
    else:
        pages[f"compare/{base}...{before}"] = {}
    row = child.observe(REPO)
    assert row["version"]["value"] == "2.0.0" and row["version"]["state"] == "observed"
    assert row["update_pr"]["state"] == "unknown"
    assert row["production_runtime"] == row["production_restore"] == "unknown"
