# 0012. CI gates on one required check

- **Status:** Accepted
- **Date:** 2026-10-02
- **Issues:** #6, #26

## Context

CI runs lint, the test suite on Linux and macOS, and the rule 1 immutability
check. Branch protection names the checks a merge needs, by job name — and a
matrix job reports as one check per leg (`test (ubuntu-latest)`,
`test (macos-latest)`). Requiring jobs individually means the settings must
change whenever a job or a matrix leg does, and a required check that never
reports blocks every PR.

## Decision

- One job, `ci`, needs every other job and passes only if all of them
  succeeded. Branch protection on `main` requires `ci` alone.
- `ci` runs with `if: always()`. Without it, a failed dependency would make
  `ci` *skipped* — and GitHub counts a skipped required check as passing.
- What runs, and why each piece is scoped as it is:
  - **Tests on macOS as well as Linux**: every real entry is produced on macOS.
  - **One Python, 3.13**: pinned so an entry can be reproduced from the
    environment that made it; testing a second version argues against the pin.
  - **Lint (`ruff check`), not format**: a formatter would rewrite most of the
    repository for no change in meaning and bury `git blame`.
  - **Coverage reported, not gated**: a threshold invites tests written for
    the number.
  - **The installed commands run from outside the repository**, and must
    refuse there (0011).

## Consequences

- Jobs can be added, renamed or split without touching repository settings.
- A red `ci` does not say which job failed; the PR's job list does.
- Entry PRs carry no Python, so lint cannot fail them; on deadline day a red
  `ci` points at the tests or rule 1.

## Amended 2026-11-30 (#216)

Entries and scores are now made by workflows on Linux (ADR 0024, 0027), and
macOS is where people run the commands. On 2026-11-30 GitHub had no macOS
arm64 capacity: `test (macos-latest)` was cancelled before its first step, and
`ci` blocked every merge, the self-merging score and entry PRs included. The
macOS tests are now their own job, `test-macos`, and `ci` forgives it when it
was cancelled **without running a step** (checked through the jobs API). Any
other result that isn't success, on any job, still fails `ci`.

## Amended 2026-12-02 (#226)

On 2026-12-01 a macOS job that got no runner reached `ci` as `abandoned`, not
`cancelled`, and the gate, which only looked up the steps for `cancelled`,
blocked the merge. The gate now lives in `tools/ci_gate.py`, with tests, and
goes by what the job did: `test-macos` is forgiven when its result is anything
but `success` or `failure` and the jobs API shows it ran no step. A macOS job
that failed, or that ran a step, still fails `ci`.

## Amended 2026-12-16 (#242)

Forgiving the macOS job let PRs merge, but the CI run still concluded
`failure`, and the deploy went by the run: on 2026-12-16 three merges in a row
passed `ci` and none deployed. The deploy now goes by the `ci` job too, both
for the run that triggered it and for newer commits it checks before
deploying. `ci` is the one verdict on a commit: for merging, and for deploying.

## Amended 2026-12-28 (#248)

A forgiven macOS job still leaves the run red, and GitHub emails about it: three
times from 2026-12-22 to 12-28, all for the bots' entries and scores. A change
to only the log's data (`predictions/`, `reports/`, `scores/`, the README) now
skips `test-macos`; Linux still runs the whole suite. The `changes` job decides
by the files changed (`tools/ci_changes.py`), not the branch, so code on a bot's
branch still gets macOS, and `ci` accepts the skip only on that job's word.
A push to main skips it only when the commit before passed `ci`, so an entry
cannot turn main green, and deploy, over code that failed on macOS.
Changes to code can still meet a macOS shortage, and are forgiven as before.

## Revisit if

GitHub's rulesets gain a way to require "all checks from this workflow", making
the aggregate job unnecessary. Or CI time grows enough that per-job required
checks (to merge on a subset) are worth the settings churn.
