"""terraform-apply.yml goes on with the stacks that don't need one that failed.

Runs the workflow's real script with a stand-in `terraform`:

    python3 -m unittest tests.test_independent -v
"""
import os
import pathlib
import subprocess
import tempfile
import unittest

import yaml

WORKFLOW = pathlib.Path(__file__).parent.parent / ".github" / "workflows" / "terraform-apply.yml"
APPLY = next(s["run"] for s in yaml.safe_load(WORKFLOW.read_text())["jobs"]["apply"]["steps"] if s.get("name") == "Plan and apply each stack")

# FAIL names the stacks and the command each one fails at: "foundation/github:plan".
TERRAFORM = r"""#!/usr/bin/env bash
dir=${1#-chdir=}
stack=${dir#"$INFRA_DIR/"}
case " $FAIL " in *" $stack:$2 "*) exit 1 ;; esac
case "$2" in
  plan) exit 2 ;;
  show) if [[ " $DESTROYS " == *" $stack "* ]]; then echo '{"resource_changes":[{"address":"x.y","type":"x","change":{"actions":["delete"]}}]}'; else echo '{}'; fi ;;
  apply) echo "$stack" >> "$APPLIED" ;;
esac
"""

# In the order the workflow puts them, with the stacks whose state each reads.
STACKS = {
    "foundation/bootstrap": [],
    "foundation/identity": [],
    "foundation/aws-org": [],
    "foundation/aws-sso": ["foundation/aws-org"],
    "foundation/logs": ["foundation/aws-org"],
    "envs/dev": ["foundation/aws-org"],
    "envs/prod": ["foundation/aws-org"],
    "foundation/github": ["foundation/aws-org"],
    "foundation/cloudflare": [],
}


def key(stack):
    return f"{stack.split('/')[-1]}/mgmt/terraform.tfstate"


class Independent(unittest.TestCase):
    def run_with(self, fail="", destroys=""):
        """Applies every stack. Returns the exit code, what was applied and the summary."""
        root = pathlib.Path(tempfile.mkdtemp(prefix="independent-"))
        (root / "bin").mkdir()
        (root / "temp").mkdir()
        (root / "bin/terraform").write_text(TERRAFORM)
        (root / "bin/terraform").chmod(0o755)
        for stack, reads in STACKS.items():
            folder = root / "infra" / stack
            folder.mkdir(parents=True)
            (folder / "backend.hcl").write_text(f'bucket       = "state"\nkey          = "{key(stack)}"\n')
            (folder / "main.tf").write_text("".join(f'data "terraform_remote_state" "s" {{\n  config = {{ key = "{key(r)}" }}\n}}\n' for r in reads))
        (root / "infra/jumpstart.yaml").write_text("client: { name: Acme }\n")
        (root / "temp/stacks.txt").write_text("".join(f"{s}\n" for s in STACKS))
        run = subprocess.run(["bash", "-e", "-c", APPLY], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120, env={
            **os.environ, "PATH": f"{root / 'bin'}:{os.environ['PATH']}", "APPLIED": str(root / "applied"), "FAIL": fail, "DESTROYS": destroys,
            "RUNNER_TEMP": str(root / "temp"), "INFRA_DIR": str(root / "infra"), "GITHUB_REF_NAME": "main",
            "GITHUB_STEP_SUMMARY": str(root / "summary"), "ALLOW_DESTROY": "false", "ACCESS_REMOVAL_TYPES": ""})
        applied = (root / "applied").read_text().split() if (root / "applied").exists() else []
        return run.returncode, applied, (root / "summary").read_text()

    def check(self, fail, left_out, **more):
        code, applied, summary = self.run_with(fail, **more)
        self.assertEqual(applied, [s for s in STACKS if s not in left_out], summary)
        self.assertEqual(code, 1 if left_out else 0)
        return summary

    def test_all_of_them(self):
        self.assertNotIn("To finish", self.check("", []))

    def test_github_fails_at_any_point(self):
        for step in ("init", "plan", "show", "apply"):
            with self.subTest(step):
                summary = self.check(f"foundation/github:{step}", ["foundation/github"])
                self.assertIn("✅ `foundation/cloudflare`: applied", summary)
                self.assertIn("To finish", summary)

    def test_a_stop_for_a_person_is_a_failure_too(self):
        summary = self.check("", ["foundation/github"], destroys="foundation/github")
        self.assertIn("⛔ `foundation/github`: stopped", summary)

    def test_cloudflare_fails(self):
        self.check("foundation/cloudflare:apply", ["foundation/cloudflare"])

    def test_aws_fails_and_production_waits(self):
        summary = self.check("envs/dev:apply", ["envs/dev", "envs/prod"])
        self.assertIn("`envs/prod`: not applied, because `envs/dev` wasn't", summary)

    def test_the_accounts_fail_and_github_needs_them(self):
        self.check("foundation/aws-org:plan", ["foundation/aws-org", "foundation/aws-sso", "foundation/logs", "envs/dev", "envs/prod", "foundation/github"])

    def test_google_fails_and_only_aws_sign_in_waits(self):
        self.check("foundation/identity:plan", ["foundation/identity", "foundation/aws-sso"])

    def test_two_systems_fail(self):
        self.check("foundation/identity:plan foundation/github:plan", ["foundation/identity", "foundation/aws-sso", "foundation/github"])

    def test_bootstrap_fails_and_nothing_runs(self):
        self.check("foundation/bootstrap:apply", list(STACKS))


if __name__ == "__main__":
    unittest.main()
