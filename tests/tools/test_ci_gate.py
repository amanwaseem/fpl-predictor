"""tools/ci_gate.py: which jobs block a merge, and which macOS run is forgiven (#216, #226)."""

import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

import ci_gate  # noqa: E402

JOBS = ("changes", "lint", "test", "test-macos", "log-immutable", "db", "image", "web")


def needs(**results: str) -> dict[str, dict]:
    """Every job succeeded, except those given."""
    return {
        job: {"result": results.get(job.replace("-", "_"), "success"), "outputs": {}}
        for job in JOBS
    }


class TestFailedJobs(unittest.TestCase):
    def test_all_green_passes(self):
        self.assertEqual(ci_gate.failed_jobs(needs(), None), [])

    def test_a_failed_job_blocks(self):
        self.assertEqual(ci_gate.failed_jobs(needs(web="failure"), None), ["web"])

    def test_unstarted_macos_is_forgiven_whatever_github_calls_it(self):
        # #216 saw `cancelled`, #226 `abandoned`; the steps decide, not the word.
        for word in ("cancelled", "abandoned", "something-new"):
            with self.subTest(word=word):
                self.assertEqual(ci_gate.failed_jobs(needs(test_macos=word), 0), [])

    def test_macos_that_ran_a_step_is_not_forgiven(self):
        self.assertEqual(ci_gate.failed_jobs(needs(test_macos="cancelled"), 3), ["test-macos"])

    def test_macos_with_unknown_steps_is_not_forgiven(self):
        self.assertEqual(ci_gate.failed_jobs(needs(test_macos="abandoned"), None), ["test-macos"])

    def test_failed_macos_is_never_forgiven(self):
        self.assertEqual(ci_gate.failed_jobs(needs(test_macos="failure"), 0), ["test-macos"])

    def test_macos_skipped_for_a_data_only_change_passes(self):
        skipped = needs(test_macos="skipped")
        skipped["changes"]["outputs"] = {"macos": "false"}
        self.assertEqual(ci_gate.failed_jobs(skipped, None), [])

    def test_macos_skipped_for_any_other_reason_blocks(self):
        for outputs in ({}, {"macos": "true"}, {"macos": ""}):
            with self.subTest(outputs=outputs):
                skipped = needs(test_macos="skipped")
                skipped["changes"]["outputs"] = outputs
                self.assertEqual(ci_gate.failed_jobs(skipped, 0), ["test-macos"])

    def test_only_macos_is_forgiven(self):
        self.assertEqual(ci_gate.failed_jobs(needs(test="cancelled"), 0), ["test"])

    def test_forgiven_macos_does_not_hide_another_failure(self):
        got = ci_gate.failed_jobs(needs(test_macos="abandoned", db="failure"), 0)
        self.assertEqual(got, ["db"])


class TestMain(unittest.TestCase):
    def run_main(self, needs_: dict, steps: int | None) -> tuple[int, str, mock.MagicMock]:
        env = {"NEEDS": json.dumps(needs_), "JOBS": "repos/o/r/actions/runs/1/attempts/1/jobs"}
        out = io.StringIO()
        with (
            mock.patch.dict("os.environ", env),
            mock.patch.object(ci_gate, "macos_steps", return_value=steps) as lookup,
            contextlib.redirect_stdout(out),
        ):
            code = ci_gate.main()
        return code, out.getvalue(), lookup

    def test_green_run_does_not_call_the_api(self):
        code, _, lookup = self.run_main(needs(), None)
        self.assertEqual(code, 0)
        lookup.assert_not_called()

    def test_failed_macos_does_not_call_the_api(self):
        code, out, lookup = self.run_main(needs(test_macos="failure"), None)
        self.assertEqual(code, 1)
        self.assertIn("did not succeed: test-macos", out)
        lookup.assert_not_called()

    def test_abandoned_macos_with_no_steps_passes_with_a_warning(self):
        code, out, lookup = self.run_main(needs(test_macos="abandoned"), 0)
        self.assertEqual(code, 0, out)
        self.assertIn("::warning::", out)
        lookup.assert_called_once()

    def test_abandoned_macos_that_ran_fails(self):
        code, out, _ = self.run_main(needs(test_macos="abandoned"), 5)
        self.assertEqual(code, 1)
        self.assertNotIn("::warning::", out)


class TestMacosSteps(unittest.TestCase):
    def gh(self, stdout: str) -> int | None:
        done = mock.Mock(stdout=stdout)
        with mock.patch.object(ci_gate.subprocess, "run", return_value=done) as run:
            got = ci_gate.macos_steps("repos/o/r/actions/runs/1/attempts/1/jobs")
        self.assertIn(f'select(.name == "{ci_gate.MACOS_NAME}")', run.call_args.args[0][-1])
        return got

    def test_counts_the_steps(self):
        self.assertEqual(self.gh("0\n"), 0)
        self.assertEqual(self.gh("7\n"), 7)

    def test_job_not_found_is_unknown(self):
        self.assertIsNone(self.gh(""))


class TestWorkflowUsesIt(unittest.TestCase):
    def test_ci_job_runs_the_gate_and_needs_every_job(self):
        ci = (Path(__file__).resolve().parents[2] / ".github/workflows/ci.yml").read_text()
        self.assertIn("python3 tools/ci_gate.py", ci)
        self.assertIn(f"needs: [{', '.join(JOBS)}]", ci)
        # The on-time check reads the base branch's log: it needs history.
        job = ci.split("\n  ci:\n", 1)[1]
        self.assertIn("fetch-depth: 0\n", job)
        # The jobs API knows the job by its name, `needs` by its key.
        self.assertIn(f"  {ci_gate.MACOS_JOB}:\n    name: {ci_gate.MACOS_NAME}\n", ci)


if __name__ == "__main__":
    unittest.main()
