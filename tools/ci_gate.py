"""The `ci` job's verdict: did every job it needs pass? (ADR 0012, #216, #226, #248)

    NEEDS='<toJSON(needs)>' JOBS=repos/<owner>/<repo>/actions/runs/<id>/attempts/<n>/jobs \
        python3 tools/ci_gate.py

`ci` is the one required check, and entry and score PRs merge themselves the
moment it passes (ADR 0024, 0027). Every job must succeed, except that
`test (macos-latest)` may be skipped when the `changes` job said only the log's
data changed (tools/ci_changes.py), and is forgiven when no runner ever took it. GitHub's macOS
capacity runs out at times; macOS is where people run the commands, not where
entries and scores are made, so Linux having run the suite is enough to merge.

"Never started" is judged by the job's steps in the jobs API, not by the
result word in `needs`: GitHub has reported such a job as `cancelled` (#216)
and as `abandoned` (#226). A macOS job that failed, or that ran any step, is
never forgiven: that was a real run.

Standard library only, apart from the `gh` CLI the runner provides.
"""

import json
import os
import subprocess
import sys

MACOS_JOB = "test-macos"  # its key in `needs`
MACOS_NAME = "test (macos-latest)"  # its name in the jobs API

# Results that may mean "never started"; for these the steps decide.
DECIDED = ("success", "failure", "skipped")


def macos_skipped_on_purpose(needs: dict[str, dict]) -> bool:
    """The macOS job was skipped, and the `changes` job said it could be."""
    outputs = needs.get("changes", {}).get("outputs") or {}
    return needs.get(MACOS_JOB, {}).get("result") == "skipped" and outputs.get("macos") == "false"


def failed_jobs(needs: dict[str, dict], macos_steps: int | None) -> list[str]:
    """The jobs that block the merge, in `needs` order.

    `macos_steps` is how many steps `test (macos-latest)` ran, or None when
    that is unknown (not looked up, or the job not found).
    """
    failed = []
    for key, job in needs.items():
        result = job.get("result")
        if result == "success":
            continue
        if key == MACOS_JOB and macos_skipped_on_purpose(needs):
            continue
        if key == MACOS_JOB and result not in DECIDED and macos_steps == 0:
            continue
        failed.append(key)
    return failed


def macos_steps(jobs_path: str) -> int | None:
    """How many steps the macOS job ran in this attempt, from the jobs API."""
    query = f'.jobs[] | select(.name == "{MACOS_NAME}") | .steps | length'
    out = subprocess.run(
        ["gh", "api", "--paginate", jobs_path, "-q", query],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    return int(out[0]) if len(out) == 1 else None


def main() -> int:
    needs = json.loads(os.environ["NEEDS"])
    for key, job in needs.items():
        print(f"{key}: {job.get('result')}")

    if macos_skipped_on_purpose(needs):
        print(f"{MACOS_NAME} not needed: only the log's data changed")

    steps = None
    if needs.get(MACOS_JOB, {}).get("result", "success") not in DECIDED:
        steps = macos_steps(os.environ["JOBS"])
        if steps is None:
            print(f"{MACOS_NAME} not found in the jobs API, so not forgiven")
        else:
            print(f"{MACOS_NAME} ran {steps} step(s)")
        if steps == 0:
            print(f"::warning::{MACOS_NAME} never got a runner, so only Linux ran the suite.")

    failed = failed_jobs(needs, steps)
    if failed:
        print("did not succeed: " + " ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
