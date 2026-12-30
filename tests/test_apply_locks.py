"""terraform-apply.yml never locks itself out, and locks its write keys in.

Runs the workflow's real scripts with a stand-in `terraform` that plans what a
test says, and a stand-in `gh` that keeps each environment's secrets in a file:

    python3 -m unittest tests.test_apply_locks -v
"""
import base64
import json
import os
import pathlib
import subprocess
import tempfile
import unittest

import yaml

WORKFLOW = pathlib.Path(__file__).parent.parent / ".github" / "workflows" / "terraform-apply.yml"
STEPS = {s["name"]: s for s in yaml.safe_load(WORKFLOW.read_text())["jobs"]["apply"]["steps"] if "name" in s}

TERRAFORM = r"""#!/usr/bin/env bash
dir=${1#-chdir=}
case "$2" in
  plan) exit 2 ;;
  show) cat "$dir/plan.json"; exit "${SHOW_EXIT:-0}" ;;
  apply) echo "$dir" >> "$APPLIED" ;;
esac
"""


GH = r"""#!/usr/bin/env python3
import json, os, pathlib, sys

file = pathlib.Path(os.environ["ENVIRONMENTS"])
environments, args = json.loads(file.read_text()), sys.argv[1:]
if args[0] == "api":
    name = args[1].removeprefix("repos/acme/infra/environments/").removesuffix("/secrets?per_page=100")
    if name not in environments:
        sys.exit("gh: Not Found (HTTP 404)")
    print("\n".join(environments[name]))
else:
    assert args[:2] == ["secret", "set"] and args[3::2] == ["--env", "--repo"] and args[6] == "acme/infra", args
    environments[args[4]][args[2]] = sys.stdin.read()
    file.write_text(json.dumps(environments))
"""


class Job:
    """One run of the workflow, on the bootstrap stack."""

    def __init__(self):
        self.root = pathlib.Path(tempfile.mkdtemp(prefix="apply-"))
        for folder in ("bin", "temp/oidc", "infra/foundation/bootstrap"):
            (self.root / folder).mkdir(parents=True)
        for name, code in (("terraform", TERRAFORM), ("gh", GH)):
            (self.root / "bin" / name).write_text(code)
            (self.root / "bin" / name).chmod(0o755)
        (self.root / "infra/jumpstart.yaml").write_text("client: { name: Acme }\n")
        (self.root / "temp/stacks.txt").write_text("foundation/bootstrap\n")
        self.log = ""

    def file(self, name):
        path = self.root / name
        return path.read_text() if path.exists() else ""

    def step(self, name, **env):
        run = subprocess.run(["bash", "-e", "-c", STEPS[name]["run"]], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60, env={
            **os.environ, "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}", "APPLIED": str(self.root / "applied"),
            "RUNNER_TEMP": str(self.root / "temp"), "INFRA_DIR": str(self.root / "infra"),
            "AWS_ROLE_ARN": "arn:aws:iam::111122223333:role/aws-mgmt-terraform-apply-role",
            "ENVIRONMENTS": str(self.root / "environments.json"),
            "GITHUB_SERVER_URL": "https://github.com", "GITHUB_REPOSITORY": "acme/infra", "GITHUB_REF_NAME": "main",
            "GITHUB_STEP_SUMMARY": str(self.root / "GITHUB_STEP_SUMMARY"), **env})
        self.log += run.stdout + run.stderr
        return run.returncode


class LockedOut(unittest.TestCase):
    MAIN = "repo:acme/infra:ref:refs/heads/main"
    ENVIRONMENT = "repo:acme/infra:environment:infra"
    WORKFLOW = "jumpstartsf/reusable-workflows/.github/workflows/terraform-apply.yml@refs/tags/v1"

    def policy(self, subjects, condition="StringLike", workflows=None):
        by = {} if workflows is None else {"token.actions.githubusercontent.com:job_workflow_ref": workflows}
        return json.dumps({"Version": "2012-10-17", "Statement": [{
            "Effect": "Allow", "Action": "sts:AssumeRoleWithWebIdentity",
            "Principal": {"Federated": "arn:aws:iam::111122223333:oidc-provider/token.actions.githubusercontent.com"},
            "Condition": {"StringEquals": {"token.actions.githubusercontent.com:aud": "sts.amazonaws.com"},
                          condition: {"token.actions.githubusercontent.com:sub": subjects, **by}},
        }]})

    def apply(self, subject, before, after, role="aws-mgmt-terraform-apply-role", actions=("update",)):
        job = Job()
        claims = base64.urlsafe_b64encode(json.dumps({"sub": subject, "aud": "sts.amazonaws.com", "job_workflow_ref": self.WORKFLOW}).encode())
        (job.root / "temp/oidc/token").write_text(f"e30.{claims.decode().rstrip('=')}.c2ln\n")
        (job.root / "infra/foundation/bootstrap/plan.json").write_text(json.dumps({"resource_changes": [
            {"address": "module.bootstrap.aws_iam_role.apply", "type": "aws_iam_role", "change": {
                "actions": list(actions), "before": {"name": role, "assume_role_policy": before},
                "after": after and {"name": role, "assume_role_policy": after}}},
            {"address": "aws_s3_bucket.state", "type": "aws_s3_bucket",
             "change": {"actions": ["no-op"], "before": {"bucket": "state"}, "after": {"bucket": "state"}}},
        ]}))
        code = job.step("Plan and apply each stack", ALLOW_DESTROY="true", ACCESS_REMOVAL_TYPES="")
        self.assertEqual(code, 0 if job.file("applied") else 1, job.log)
        return bool(job.file("applied")), job.file("GITHUB_STEP_SUMMARY"), job.log

    def test_a_role_that_drops_this_workflow_is_not_applied(self):
        applied, summary, log = self.apply(self.MAIN, self.policy([self.MAIN, self.ENVIRONMENT]),
                                           self.policy([self.ENVIRONMENT]))
        self.assertFalse(applied)
        self.assertIn(f"This run is `{self.MAIN}`, from `{self.WORKFLOW}`. The role would trust: `{self.ENVIRONMENT}`.", summary)
        self.assertIn("::error title=foundation/bootstrap would lock CI out::", log)

    def test_the_same_change_from_the_environment_is_applied(self):
        applied, summary, _ = self.apply(self.ENVIRONMENT, self.policy([self.MAIN, self.ENVIRONMENT]),
                                         self.policy([self.ENVIRONMENT]))
        self.assertTrue(applied)
        self.assertEqual(summary, "## Apply\n- ✅ `foundation/bootstrap`: applied\n")

    def test_patterns_match_the_way_aws_reads_them(self):
        tag = "repo:acme/infra:ref:refs/tags/v1.2.3"
        old = self.policy(["repo:acme/infra:*"])
        for subject, subjects, trusted in (
            (tag, ["repo:acme/infra:ref:refs/tags/v*"], True),
            (tag, ["repo:acme/infra:ref:refs/tags/v?.2.3"], True),
            (tag, ["repo:acme/infra:ref:refs/tags/v"], False),
            (tag, ["repo:acme.infra:ref:refs/tags/v*"], False),
            (tag, ["infra:ref:refs/tags/v*"], False),
            ("repo:acme@12/infra@34:environment:infra", ["repo:acme@12/infra@34:environment:infra"], True),
            (self.MAIN, self.MAIN, True),  # one subject, not a list
        ):
            with self.subTest(subject=subject, subjects=subjects):
                self.assertEqual(self.apply(subject, old, self.policy(subjects))[0], trusted)
        self.assertTrue(self.apply(self.MAIN, old, self.policy([self.MAIN], "StringEquals"))[0])

    def test_a_role_that_names_another_workflow_is_not_applied(self):
        before, name = self.policy([self.MAIN]), self.WORKFLOW.split("@")[0]
        for workflows, trusted in ((f"{name}@refs/tags/v*", True), ([f"{name}@refs/heads/main", self.WORKFLOW], True),
                                   (f"{name}@refs/heads/main", False), ([], True)):
            with self.subTest(workflows):
                applied, summary, log = self.apply(self.MAIN, before, self.policy([self.MAIN], workflows=workflows))
                self.assertEqual(applied, trusted, log)
                if not trusted:
                    self.assertIn(f"This run is `{self.MAIN}`, from `{self.WORKFLOW}`. The role would trust: `{self.MAIN}`, the workflow `{workflows}`.", summary)

    def test_removing_the_role_is_not_applied(self):
        applied, summary, _ = self.apply(self.MAIN, self.policy([self.MAIN]), None, actions=("delete",))
        self.assertFalse(applied)
        self.assertIn("The role would trust: nobody.", summary)

    def test_other_roles_are_left_alone(self):
        applied, _, log = self.apply(self.MAIN, self.policy([self.MAIN]), self.policy([self.ENVIRONMENT]),
                                     role="aws-mgmt-terraform-plan-role")
        self.assertTrue(applied, log)

    def test_a_policy_it_cannot_read_is_not_applied(self):
        applied, summary, _ = self.apply(self.MAIN, self.policy([self.MAIN]), "not a policy")
        self.assertFalse(applied)
        self.assertIn("would trust: a policy this step can't read", summary)


class UnreadPlan(unittest.TestCase):
    """The checks for deletions read the plan as JSON, so without it nothing is applied."""

    def run_with(self, shown, **env):
        job = Job()
        (job.root / "infra/foundation/bootstrap/plan.json").write_text(shown)
        code = job.step("Plan and apply each stack", ALLOW_DESTROY="false", ACCESS_REMOVAL_TYPES="", **env)
        self.assertEqual(code, 0 if job.file("applied") else 1, job.log)
        return bool(job.file("applied")), job.file("GITHUB_STEP_SUMMARY")

    def test_a_plan_it_cannot_read_is_not_applied(self):
        for shown, env in (("", {}), ("", {"SHOW_EXIT": "1"}), ('{"resource_changes": [', {}), ("{}", {"SHOW_EXIT": "1"})):
            with self.subTest(shown=shown, env=env):
                applied, summary = self.run_with(shown, **env)
                self.assertFalse(applied)
                self.assertIn("couldn't read the plan to check what it destroys, so nothing was applied", summary)

    def test_a_plan_that_only_changes_outputs_is_applied(self):
        self.assertTrue(self.run_with('{"format_version": "1.2"}')[0])


class LockedKeys(unittest.TestCase):
    PEM = "-----BEGIN RSA PRIVATE KEY-----\nTk9UQUtFWQ==\n-----END RSA PRIVATE KEY-----"
    KEYS = {"CLOUDFLARE_API_TOKEN": "cf-one", "TF_GITHUB_APP_ID": "1001", "TF_GITHUB_APP_INSTALLATION_ID": "2002",
            "TF_GITHUB_APP_PRIVATE_KEY": PEM}

    def lock(self, environments, passed, release_envs="prod"):
        job = Job()
        (job.root / "environments.json").write_text(json.dumps(environments))
        code = job.step("Lock the write keys to the environment", ENVIRONMENT="infra", RELEASE_ENVS=release_envs,
                        **{"GOOGLE_IDP_CLIENT_SECRET": "", "CONSOLE_GITHUB_APP_PRIVATE_KEY": "", "APP_GOOGLE_CLIENT_SECRET": "", **passed})
        for value in passed.values():
            self.assertNotIn(value, job.log + job.file("GITHUB_STEP_SUMMARY"))
        return code, json.loads(job.file("environments.json")), job

    def test_every_secret_of_the_workflow_is_copied(self):
        declared = yaml.safe_load(WORKFLOW.read_text())[True]["workflow_call"]["secrets"]
        keys = {n.upper() for n in declared if not n.startswith("github_") and n != "modules_ssh_key"}
        env = STEPS["Lock the write keys to the environment"]["env"]
        passed = {n: "${{ secrets.%s }}" % n.lower() for n in keys - {"CLOUDFLARE_API_TOKEN"}}
        self.assertEqual({k: v for k, v in env.items() if k in keys}, passed)  # the job has the Cloudflare token
        code, environments, job = self.lock({"infra": {}}, {n: f"value of {n}" for n in keys}, "")
        self.assertEqual((code, environments), (0, {"infra": {n: f"value of {n}" for n in keys}}), job.log)

    def test_keys_of_the_repo_move_into_the_environments(self):
        code, environments, job = self.lock({"infra": {}, "infra-prod": {}}, self.KEYS)
        self.assertEqual(code, 0, job.log)
        self.assertEqual(environments, {"infra": self.KEYS, "infra-prod": {"CLOUDFLARE_API_TOKEN": "cf-one"}})
        page = "https://github.com/acme/infra/settings/secrets/actions"
        self.assertIn(f"[Delete the repo's own copies]({page}): {', '.join(self.KEYS)}\n", job.file("GITHUB_STEP_SUMMARY"))
        self.assertIn("::warning title=Delete the old copies of the write keys::", job.log)

    def test_what_the_environment_has_stays(self):
        old = {n: "older" for n in self.KEYS}
        code, environments, job = self.lock({"infra": old, "infra-prod": {"CLOUDFLARE_API_TOKEN": "prod's own"}}, self.KEYS)
        self.assertEqual((code, environments), (0, {"infra": old, "infra-prod": {"CLOUDFLARE_API_TOKEN": "prod's own"}}))
        self.assertEqual((job.file("GITHUB_STEP_SUMMARY"), job.log), ("", ""))

    def test_one_new_key_is_the_only_one_copied(self):
        before = {n: "older" for n in self.KEYS if n != "CLOUDFLARE_API_TOKEN"}
        code, environments, job = self.lock({"infra": before}, self.KEYS, "")
        self.assertEqual((code, environments), (0, {"infra": {**before, "CLOUDFLARE_API_TOKEN": "cf-one"}}))
        self.assertIn("secrets/actions): CLOUDFLARE_API_TOKEN\n", job.file("GITHUB_STEP_SUMMARY"))

    def test_an_environment_that_is_not_there_yet(self):
        code, environments, job = self.lock({"infra": self.KEYS}, self.KEYS)
        self.assertEqual((code, environments), (0, {"infra": self.KEYS}))
        self.assertIn("::notice::The infra-prod environment has no Cloudflare token yet.", job.log)
        self.assertEqual(self.lock({}, self.KEYS)[0], 1)


if __name__ == "__main__":
    unittest.main()
