# Reuse deterministic positive work-package sequences

Result: avoid repeated real three-package worktree/process setup in 11 existing tests.
Paths: the six happy-path assertions in test_workpackage_executor.py and five
positive immutable-plan assertions in test_workpackage_executor_plan.py.
Invariant: identical 11 node IDs, markers, executor arguments and assertions;
real execution creates each module's isolated repository; per-test result copy;
consumers only read generated artifacts. Decomposition, corrupt-plan and
sandbox tests keep their existing independent execution.
Failure modes: shared artifact mutation, setup failure silently accepted, or
missing/changed coverage. Fixtures propagate setup failures; no shared mutable
result escapes; compare exact node IDs/outcomes and original assertions.
Proof: one baseline and one candidate execution of exactly the same 11 IDs,
same interpreter and two loadfile workers; compare elapsed and JUnit times.
No production, global fixture, CI selector, gate, job or timing-weight changes.

## Evidence (24.12.2026)

Existing Linux receipt: PR #1826 head df7f300391ba126506fe6c27291400e1eb4b25b7,
package-quality run 51624114241, selftests-a current attempt 1. The 11 cases
sum to 65.941 s before the change; each repeats the same positive setup.
No CI wall improvement is claimed: the critical path was selftests-m.

Bounded local A/B on that exact snapshot, macOS CPython 3.12.16, pytest 9.2,
xdist 3.9, two workers with `--dist loadfile`. Both conditions use explicit
identical 11 node IDs, isolated temp directories and the same temporary
out-of-tree instrumentation wrapper. Results include fixture setup cost.

| Metric | Baseline | Candidate |
|---|---:|---:|
| Subprocess wall, s | 26.246 | 6.075 |
| Sum of JUnit case times, s | 46.957 | 10.506 |
| Real execute_sequence calls | 11 | 2 |
| Outcomes | 11 PASS | 11 PASS |

All recorded executions returned three packages, executed_all=true,
sequential_chain=true, aggregate.verified=true. JUnit ID/outcome sets and
AST assertion trees are equal; all three excluded tests have unchanged AST.
Scoped Ruff and diff check pass. A single A/B run is not a statistical
estimate or a Linux CI guarantee; it demonstrates elimination of nine
real redundant calls. No additional tests or checks were introduced.
