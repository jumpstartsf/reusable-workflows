"""Plans, applies and the nightly check get GitHub tokens from the client's own
GitHub access service (github_access).

Runs the workflows' real scripts with a stand-in `aws` whose functions answer
what a test says:

    python3 -m unittest tests.test_github_access -v
"""
import json
import os
import pathlib
import subprocess
import tempfile
import unittest

import yaml

FOLDER = pathlib.Path(__file__).parent.parent / ".github" / "workflows"
GITHUB_STACK = 'terraform {\n  required_providers {\n    github = { source = "integrations/github" }\n  }\n}\n'
AWS_STACK = 'module "x" {\n  source = "git::https://github.com/jumpstartsf/modules.git//modules/config?ref=v1"\n}\n# not "integrations/github"\n'
NOT_READY = {"errorType": "Error", "errorMessage": "The app isn't installed on acme."}

# Gives token-1, then token-2 and so on, and keeps what it was asked for.
AWS = r"""#!/usr/bin/env python3
import json, os, pathlib, stat, sys
args = sys.argv[1:]
assert args[:2] == ["lambda", "invoke"] and args[args.index("--qualifier") + 1] == "live" and args[args.index("--payload") + 1] == "{}", args
calls = pathlib.Path(os.environ["CALLS"])
with calls.open("a") as f:
    print(args[args.index("--function-name") + 1], file=f)
answer = pathlib.Path(next(a for a in args[2:] if a.startswith("/")))
assert stat.S_IMODE(answer.stat().st_mode) == 0o600
error = json.loads(os.environ["ERROR"])
answer.write_text(json.dumps(error or {"token": f"token-{len(calls.read_text().split())}"}))
print("Unhandled" if error else "None")
"""
TERRAFORM = r"""#!/usr/bin/env bash
dir=${1#-chdir=}
echo "$(basename "$dir") $2 ${GITHUB_TOKEN:-none}" >> "$SEEN"
case "$2" in plan) exit 2 ;; show) echo '{"format_version": "1.2"}' ;; esac
"""


def steps(workflow, job):
    return {s["name"]: s for s in yaml.safe_load((FOLDER / workflow).read_text())["jobs"][job]["steps"] if "name" in s}


class Run:
    def __init__(self, stacks, error=None):
        self.root = pathlib.Path(tempfile.mkdtemp(prefix="access-"))
        (self.root / "bin").mkdir()
        (self.root / "temp").mkdir()
        for name, code in (("aws", AWS), ("terraform", TERRAFORM)):
            (self.root / "bin" / name).write_text(code)
            (self.root / "bin" / name).chmod(0o755)
        for name, code in stacks.items():
            (self.root / "infra" / name).mkdir(parents=True)
            (self.root / "infra" / name / "main.tf").write_text(code)
            (self.root / "infra" / name / "backend.hcl").write_text(f'key = "{name}"\n')
        (self.root / "infra/jumpstart.yaml").write_text("client: { name: Acme }\n")
        (self.root / "temp/stacks.txt").write_text("".join(f"{s}\n" for s in stacks))
        self.env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_TOKEN", "GH_TOKEN")} | {
            "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}", "RUNNER_TEMP": str(self.root / "temp"), "INFRA_DIR": str(self.root / "infra"),
            "GITHUB_ENV": str(self.root / "env"), "GITHUB_STEP_SUMMARY": str(self.root / "summary"), "GITHUB_REF_NAME": "main",
            "CALLS": str(self.root / "calls"), "SEEN": str(self.root / "seen"), "ERROR": json.dumps(error), "NAME": "aws-mgmt-github-access"}
        self.log = ""

    def step(self, step, **env):
        run = subprocess.run(["bash", "-e", "-c", step["run"]], env=self.env | env, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
        self.log += run.stdout + run.stderr
        return run.returncode

    def lines(self, name):
        path = self.root / name
        return path.read_text().splitlines() if path.exists() else []


class Plan(unittest.TestCase):
    STEP = steps("terraform-plan.yml", "plan")["GitHub token (github stack only)"]

    def plan(self, code, error=None, **env):
        run = Run({"foundation/github": code}, error)
        return run.step(self.STEP, STACK_DIR=str(run.root / "infra/foundation/github"), **env), run

    def test_the_github_stack_gets_a_token_that_only_reads(self):
        for code in (GITHUB_STACK, 'provider "github" {\n  owner = "acme"\n}\n'):
            exit_code, run = self.plan(code)
            self.assertEqual((exit_code, run.lines("calls"), run.lines("env")), (0, ["aws-mgmt-github-access-read-settings-fn"], ["GITHUB_TOKEN=token-1"]), run.log)
            self.assertEqual(run.log, "::add-mask::token-1\n")

    def test_other_stacks_get_none(self):
        exit_code, run = self.plan(AWS_STACK)
        self.assertEqual((exit_code, run.lines("calls"), run.lines("env")), (0, [], []), run.log)

    def test_says_why_there_is_no_token(self):
        exit_code, run = self.plan(GITHUB_STACK, NOT_READY)
        self.assertEqual((exit_code, run.lines("env")), (1, []))
        self.assertIn("The app isn't installed on acme.", run.log)
        self.assertIn("::error title=No GitHub token::aws-mgmt-github-access-read-settings-fn gave none.", run.log)

    def test_a_name_that_is_not_one(self):
        exit_code, run = self.plan(GITHUB_STACK, NAME="x; id")
        self.assertEqual((exit_code, run.lines("calls")), (1, []))


class Apply(unittest.TestCase):
    STEPS = steps("terraform-apply.yml", "apply")
    STACKS = {"foundation/aws-org": AWS_STACK, "foundation/github": GITHUB_STACK, "teams/github": GITHUB_STACK, "foundation/cloudflare": AWS_STACK}

    def apply(self, error=None, access=True):
        run = Run(self.STACKS, error)
        env = {"ALLOW_DESTROY": "false", "ACCESS_REMOVAL_TYPES": ""}
        if access:
            self.assertEqual(run.step(self.STEPS["GitHub access"]), 0, run.log)
            self.assertEqual(run.lines("env"), ["GITHUB_ACCESS=aws-mgmt-github-access"])
            env["GITHUB_ACCESS"] = "aws-mgmt-github-access"
        return run.step(self.STEPS["Plan and apply each stack"], **env), run

    def test_each_github_stack_gets_its_own_token_and_no_other_does(self):
        exit_code, run = self.apply()
        self.assertEqual(exit_code, 0, run.log)
        self.assertEqual(run.lines("calls"), ["aws-mgmt-github-access-change-settings-fn"] * 2)
        applied = [line.split() for line in run.lines("seen") if " apply " in line]
        self.assertEqual([a[2] for a in applied], ["none", "token-1", "token-2", "none"])
        for token in ("token-1", "token-2"):
            self.assertEqual(run.log.count(token), run.log.count(f"::add-mask::{token}"))
            self.assertNotIn(token, "".join(run.lines("summary")))

    def test_only_github_is_left_out_without_a_token(self):
        exit_code, run = self.apply(NOT_READY)
        self.assertEqual(exit_code, 1)
        self.assertEqual([line for line in run.lines("seen") if "github" in line], [])
        summary = "\n".join(run.lines("summary"))
        self.assertIn("❌ `foundation/github`: `aws-mgmt-github-access-change-settings-fn` gave no GitHub token: The app isn't installed on acme.", summary)
        self.assertIn("✅ `foundation/cloudflare`: applied", summary)

    def test_without_the_service_nothing_changes(self):
        exit_code, run = self.apply(access=False)
        self.assertEqual((exit_code, run.lines("calls")), (0, []), run.log)


class Nightly(unittest.TestCase):
    SCRIPT = steps("drift-report.yml", "report")["Compare and report"]["run"].split("<<'PY'\n", 1)[1].rsplit("\nPY", 1)[0]

    def token(self, error=None):
        run = Run({"foundation/github": GITHUB_STACK}, error)
        (run.root / "config.json").write_text(json.dumps({"primary_region": "us-west-2", "allowed_regions": []}))
        # The stand-in prints what --output json would.
        aws = run.root / "bin/aws"
        aws.write_text(aws.read_text().replace('print("Unhandled" if error else "None")', 'print(json.dumps({"StatusCode": 200} | ({"FunctionError": "Unhandled"} if error else {})))'))
        code = self.SCRIPT.replace('if __name__ == "__main__":', "if False:") + """
unread = []
print(json.dumps([part(unread, "GitHub", "everything", lambda: app_token({"AWS_ACCESS_KEY_ID": "x"})), unread, sorted(p.name for p in work.glob("github*"))]))
"""
        got = subprocess.run(["python3", "-c", code], capture_output=True, text=True, timeout=60, env=run.env | {
            "WORK": str(run.root), "MGMT_ACCOUNT_ID": "111122223333", "REPO": "acme/infra", "RUN_ID": "7", "GITHUB_ACCESS": "aws-mgmt-github-access"})
        self.assertEqual(got.returncode, 0, got.stderr)
        return json.loads(got.stdout.splitlines()[-1]), run.lines("calls")

    def test_reads_with_the_token_and_leaves_no_file(self):
        self.assertEqual(self.token(), (["token-1", [], []], ["aws-mgmt-github-access-read-settings-fn"]))

    def test_says_why_github_was_not_read(self):
        self.assertEqual(self.token(NOT_READY)[0], [None, [{"where": "GitHub", "what": "everything", "why": "The app isn't installed on acme."}], []])


if __name__ == "__main__":
    unittest.main()
