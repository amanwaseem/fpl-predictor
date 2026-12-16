"""The deploy (#82): properties of .github/workflows/deploy.yml.

Read as text, as in test_ingest_workflow: there is no YAML parser in the
standard library, and these are properties of the file, not of a parse of it.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEPLOY = (ROOT / ".github" / "workflows" / "deploy.yml").read_text()
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text()


class TestDeployFollowsTheGate(unittest.TestCase):
    """CI passed when its `ci` job did, not when the whole run did (#242).

    A run whose macOS job got no runner concludes `failure` though `ci`
    forgave it and the PR merged (ADR 0012), so the run's conclusion would
    leave that merge undeployed.
    """

    def test_no_decision_reads_the_run_conclusion(self):
        self.assertNotIn("workflow_run.conclusion", DEPLOY)
        self.assertNotRegex(DEPLOY, r"--json [^\n]*\bconclusion\b")

    def test_both_checks_select_the_ci_job_by_its_name(self):
        self.assertEqual(DEPLOY.count('select(.name == "ci")'), 2)

    def test_that_name_is_the_gate_job_in_ci_yml(self):
        """No `name:` on the `ci` job, so the jobs API calls it by its key."""
        job = re.search(r"\n  ci:\n((?:    .*\n|\s*\n)+)", CI)
        assert job is not None, "ci.yml has no `ci` job"
        self.assertNotRegex(job.group(1), r"(?m)^    name:")

    def test_the_deploy_needs_the_gate_and_still_runs_by_hand(self):
        deploy = DEPLOY.split("\n  deploy:\n", 1)[1]
        self.assertIn("needs: gate", deploy)
        condition = deploy.split("if: >-\n", 1)[1].split("    runs-on:", 1)[0]
        # !cancelled(), not always(): past the skipped gate, but never after a cancel.
        self.assertTrue(condition.strip().startswith("!cancelled() &&"))
        self.assertNotIn("always()", condition)
        self.assertIn("needs.gate.outputs.passed == 'true'", condition)
        self.assertIn("github.ref == 'refs/heads/main'", condition)


if __name__ == "__main__":
    unittest.main()
