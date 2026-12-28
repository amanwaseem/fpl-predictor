"""tools/ci_changes.py: which changes skip CI's macOS job (#248)."""

import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import ci_changes  # noqa: E402

ENTRY = ["predictions/gw18_gbm-v1.csv", "reports/gw18_gbm-v1.md"]
SCORE = ["README.md", "scores/cumulative.json", "scores/gw16_gbm-v1.csv"]


class TestDataOnly(unittest.TestCase):
    def test_the_bots_changes_are(self):
        self.assertTrue(ci_changes.data_only(ENTRY))
        self.assertTrue(ci_changes.data_only(SCORE))
        self.assertTrue(ci_changes.data_only(["predictions-2027-28/gw01_gbm-v1.csv"]))

    def test_one_other_file_is_not(self):
        for other in (
            "fpl/cli.py",
            "uv.lock",
            ".github/workflows/ci.yml",
            "web/README.md",
            "fpl/scores/x.json",
            "scores/helper.py",
        ):
            with self.subTest(other=other):
                self.assertFalse(ci_changes.data_only([*ENTRY, other]))

    def test_no_changes_is_not(self):
        self.assertFalse(ci_changes.data_only([]))


class TestMain(unittest.TestCase):
    def output(self, files: list[str] | None) -> str:
        out = io.StringIO()
        with (
            mock.patch.dict("os.environ", {"BASE": "abc"}),
            mock.patch.object(ci_changes, "changed_files", return_value=files),
            contextlib.redirect_stdout(out),
        ):
            self.assertEqual(ci_changes.main(), 0)
        return out.getvalue()

    def test_what_the_workflow_reads(self):
        self.assertEqual(self.output(ENTRY), "macos=false\n")
        self.assertEqual(self.output(["fpl/cli.py"]), "macos=true\n")

    def test_macos_runs_when_git_cannot_say(self):
        self.assertEqual(self.output(None), "macos=true\n")

    def test_an_unknown_base_is_unknown(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertIsNone(ci_changes.changed_files("0" * 40))


class TestWorkflowUsesIt(unittest.TestCase):
    def test_macos_waits_for_it_and_obeys(self):
        ci = (REPO_ROOT / ".github/workflows/ci.yml").read_text()
        self.assertIn('python3 tools/ci_changes.py >> "$GITHUB_OUTPUT"', ci)
        job = ci.split("\n  test-macos:\n", 1)[1].split("\n  log-immutable:\n", 1)[0]
        self.assertIn("needs: changes\n", job)
        self.assertIn("if: needs.changes.outputs.macos != 'false'\n", job)

    def test_a_push_skips_only_on_top_of_a_commit_that_passed(self):
        # Else an entry would turn main green over code that failed on macOS.
        ci = (REPO_ROOT / ".github/workflows/ci.yml").read_text()
        job = ci.split("\n  changes:\n", 1)[1].split("\n  lint:\n", 1)[0]
        guard, _, after = job.partition('if [ "$verdict" != "success" ]; then')
        self.assertIn('commits/$BASE/check-runs?check_name=ci"', guard)
        self.assertLess(after.index("macos=true"), after.index("tools/ci_changes.py"))


if __name__ == "__main__":
    unittest.main()
