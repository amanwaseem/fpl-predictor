"""Whether CI needs its macOS job: not when a change is only the log's data (#248).

    BASE=<commit> python3 tools/ci_changes.py >> "$GITHUB_OUTPUT"

Prints `macos=false` when every file changed since BASE is an entry, a report,
a score or the README, and `macos=true` otherwise. The entry and score
workflows change nothing else, and Linux runs the whole suite on them anyway.
GitHub's macOS runners sometimes have no capacity; the job then ends unstarted
after 15 minutes and turns the run red, though `ci` forgives it (ADR 0012).

Judged by the files, not the branch or the author, so code pushed to a bot's
branch is still tested on macOS. When the files cannot be told, macOS runs.

Standard library only: it runs before anything is installed.
"""

import os
import re
import subprocess
import sys

# Every season's directories: predictions/, then predictions-2027-28/ and on.
DATA = re.compile(r"(predictions|reports|scores)(-\d{4}-\d{2})?/.+\.(csv|json|md)|README\.md")


def data_only(files: list[str]) -> bool:
    """True when there are changes and every one is the log's data."""
    return bool(files) and all(DATA.fullmatch(f) for f in files)


def changed_files(base: str) -> list[str] | None:
    """The files that differ between `base` and HEAD, or None if git cannot say.

    --no-renames, so a file moved into predictions/ also shows where it left.
    """
    done = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", "-z", base, "HEAD", "--"],
        capture_output=True,
        text=True,
    )
    if done.returncode != 0:
        print(done.stderr.strip(), file=sys.stderr)
        return None
    return [f for f in done.stdout.split("\0") if f]


def main() -> int:
    files = changed_files(os.environ["BASE"])
    skip = files is not None and data_only(files)
    print(f"macos={'false' if skip else 'true'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
