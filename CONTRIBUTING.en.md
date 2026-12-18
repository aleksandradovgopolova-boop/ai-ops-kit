# Contributing to AI Ops Kit

**[Русский](CONTRIBUTING.md) · English**

**The kit is not accepting external changes at this time: the product is preparing for a commercial launch.**
Pull requests from external contributors are not being accepted.

Questions and bug reports can be submitted through
[Issues](https://github.com/aleksandradovgopolova-boop/ai-ops-kit/issues) in Russian or English.
For a bug, include kit version, OS/Python, the command, expected result and
redacted actual output. Do not include secrets.

The current license is [MIT](LICENSE).
The current code may be used, including in a company, under the MIT terms.
See [terms](README.en.md#license). Versions 4.13.0–4.19.1 were published under
PolyForm Noncommercial; an already installed copy keeps the terms of its version
until the project updates the kit. Versions up to and including 4.12.0 were
previously released under MIT. This page does not alter LICENSE.

Contributions made **before the earlier license change**, and restoring attribution after
the history rewrite, remain an **open legal question**
([#1643](https://github.com/aleksandradovgopolova-boop/ai-ops-kit/issues/1643)).
Returning the current text to MIT does not close that question. The engineering scaffold below does not either.

## Developer Certificate of Origin (DCO) for new contributions

Every **new** contribution to this repository (including maintainer work)
is certified under the [Developer Certificate of Origin 1.1](DCO.txt).

Each commit must include:

```text
Signed-off-by: Your Name <your.email@example.com>
```

Use the same name and email as the commit author. Add the trailer with:

```bash
git commit -s -m "chore: short outcome"
```

or add `Signed-off-by:` by hand. Pull request CI checks that non-merge commits
in the PR range carry the trailer.

DCO covers **new** contributions only. It does not replace a legal decision on
pre-license-change contributions and does not fill [CONTRIBUTORS.md](CONTRIBUTORS.md)
with guessed names.

## For maintainers: internal change process

The instructions below are retained for maintainers and work already agreed upon.
They are not an invitation for external PRs and do not change the license terms.

Before changing files, read [AGENTS.md](AGENTS.md) and the
[engineering cycle](docs/agent-guides/engineering-cycle.md) (Russian references).
Use an isolated branch/checkout, claim your write scope and start with a short
Change Brief. Keep code, registries and references consistent; do not declare a
runtime supported without verification. Russian and English entry pages must
retain equivalent content. Internal documentation is still mainly in Russian.

Development environment from the checkout root:

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements-dev.txt
./scripts/check-fast.sh
```

The check chooses coverage from the diff against `origin/main`; it is a local check,
not a replacement for required CI. For example changes, run
`python3 examples/first-session/demo.py`. For documentation, check links and both
languages. Add a [newsfragment](newsfragments/README.md) (Russian reference);
VERSION and CHANGELOG change at release time, not for every edit.

Format issues using the [template](.github/ISSUE_TEMPLATE/task.md): what, why,
how to verify, scope/source. Describe the problem, final behavior, checks and
limitations in a PR; exclude other contributors' changes. Every commit needs
`Signed-off-by` (DCO). Merging requires independent review and applicable CI
for the exact final revision.
