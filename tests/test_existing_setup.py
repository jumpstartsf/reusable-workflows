"""What a client with an existing setup sees before the first apply, and what stops it.

Runs the real scripts out of terraform-plan.yml and terraform-apply.yml. Needs
PyYAML, jq and terraform:

    python3 -m unittest tests.test_existing_setup -v
"""
import copy
import http.server
import json
import os
import pathlib
import re
import shutil
import subprocess
import threading
import unittest

from tests.test_cancel import QUICK, Job, State, script
from tests.test_plan_report import READ, WORKFLOW, plan, report, write

ON = "existing_setup: true\n"
MEMBER, REPO, ORG = 'github_membership.this["raj"]', "github_repository.this", "aws_organizations_organization.this"
SHARED = re.compile(r"( *# The same in terraform-plan\.yml.*?)\n *# ---- \(end of the shared part\)", re.S)


def imported(plan):
    """The same plan, with everything that is live already coming in through an import."""
    made = copy.deepcopy(plan)
    for r in made["resource_changes"]:
        if r["change"]["before"] is not None:
            r["change"]["importing"] = {"id": "x"}
    return made


def first(live, code, config=ON, base=True, **more):
    """The comment on the first pull request, whose base branch has no code."""
    path = pathlib.Path(os.environ.get("RUNNER_TEMP", "/tmp")) / f"existing-{os.getpid()}.yaml"
    path.write_text(config)
    try:
        found = READ["describe"]("foundation/github", str(path), imported(plan(live, code, **more)), {} if base else None)
    finally:
        path.unlink()
    return write([json.loads(json.dumps(found))])


class Report(unittest.TestCase):
    maxDiff = None

    def test_nothing_lost(self):
        text = first({REPO: {"name": "shop", "has_wiki": True, "topics": ["web"], "auto_init": None}, ORG: {"aws_service_access_principals": ["sso.amazonaws.com"]}},
                     {REPO: {"name": "shop", "has_wiki": True, "topics": ["web"], "auto_init": True}, ORG: {"aws_service_access_principals": ["ram.amazonaws.com", "sso.amazonaws.com"]}})
        self.assertIn("**Your existing setup**\n\nNothing you have now is removed.\n\nChanges to what you have:\n\n"
                      "- AWS organization: aws service access principals: adds `ram.amazonaws.com`\n\n"
                      "Managed by Terraform from now on, with nothing changed: 1 GitHub repository.\n", text)

    def test_what_is_lost_comes_first(self):
        text = first({MEMBER: {"username": "raj", "role": "admin"}, REPO: {"name": "shop", "has_wiki": True, "topics": ["web", "old"], "description": "Our shop"}},
                     {MEMBER: {"username": "raj", "role": "member"}, REPO: {"name": "shop", "has_wiki": False, "topics": ["web"], "description": "The shop"}})
        self.assertIn("⚠️ **3 things you have now would be removed.** The apply stops there", text)
        self.assertIn("- GitHub membership `raj`: ⚠️ role `admin` → `member`\n", text)
        self.assertIn("- GitHub repository `shop`\n  - ⚠️ has wiki `True` → `False`\n  - ⚠️ topics: removes `old`\n  - description `Our shop` → `The shop`\n", text)
        self.assertTrue(text.startswith("### ⚠️"), text)

    def test_what_was_there_is_not_gained(self):
        """An owner who stays an owner gains nothing, and nothing looks undone on main."""
        same = {MEMBER: {"username": "ana", "role": "admin"}}
        text = first(same, same)
        self.assertNotIn("**gains**", text)
        self.assertNotIn("**loses**", text)

    def test_left_alone(self):
        people = {"googleworkspace_user.this": {"primary_email": "ana@acme.example"}}
        read = lambda kind, values: {"mode": "data", "type": kind, "values": values}
        state = {"values": {"root_module": {"child_modules": [{"resources": [
            read("aws_organizations_organization", {"master_account_id": "1", "accounts": [
                {"id": "1", "name": "Main", "email": "a@acme.example", "status": "ACTIVE"}, {"id": "2", "name": "Production", "email": "b@acme.example", "status": "ACTIVE"},
                {"id": "3", "name": "Closed", "email": "c@acme.example", "status": "SUSPENDED"}]}),
            read("googleworkspace_users", {"users": [{"primary_email": "ana@acme.example"}, {"primary_email": "bo@acme.example"}]})]}]}}}
        text = first(people, people, prior_state=state)
        self.assertIn("Not touched:\n\n- 1 AWS account: `Production`\n- 1 Google account: `bo@acme.example`\n", text)

    def test_only_with_the_setting(self):
        live, code = {REPO: {"name": "shop", "has_wiki": True}}, {REPO: {"name": "shop", "has_wiki": False}}
        for config in ("", "existing_setup: false\n", "# existing_setup: true\n"):
            self.assertNotIn("Your existing setup", first(live, code, config))
        self.assertNotIn("Your existing setup", report(live, code))

    def test_stacks_that_wait(self):
        text = write([{"stack": "foundation/logs", "waiting": True}])
        self.assertIn("Planned after the first apply, because they build in AWS accounts it creates: `foundation/logs`.", text)
        self.assertNotIn("didn't plan", text)


class Lost(unittest.TestCase):
    def test_what_counts(self):
        taken = READ["taken"]
        for before, after, key in (("a", None, ""), (True, False, ""), (["a", "b"], ["a"], ""), ([{"wiki": "on"}], [{"wiki": "off"}], ""), ("admin", "push", "permission"), ([{"a": 1}], [], "")):
            self.assertTrue(taken(before, after, key=key), (before, after))
        for before, after, key in ((None, "a", ""), (False, True, ""), (["a"], ["b", "a"], ""), ("a", "b", ""), ("pull", "admin", "permission"), ({}, {"a": 1}, ""), ([], None, "")):
            self.assertFalse(taken(before, after, key=key), (before, after))
        self.assertFalse(taken("a", None, unknown=True))

    def test_both_workflows_have_the_same_code(self):
        plan_, apply = (SHARED.search((WORKFLOW.parent / f"terraform-{w}.yml").read_text())[1] for w in ("plan", "apply"))
        self.assertEqual(plan_, apply)


class Steps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), State)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.plan = script("terraform-plan.yml", "plan", "Plan")
        cls.apply = script("terraform-apply.yml", "apply", "Plan and apply each stack")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def job(self, config, code=QUICK):
        job = Job(f"http://127.0.0.1:{self.server.server_port}", {"a": code})
        self.addCleanup(shutil.rmtree, job.root)
        (job.root / "infra" / "jumpstart.yaml").write_text(config)
        return job

    def applied(self, config, live, code, **env):
        """The apply, with a plan that also imports a GitHub membership."""
        job = self.job(config)
        (job.root / "bin").mkdir()
        (job.root / "extra.json").write_text(json.dumps(imported(plan(live, code))["resource_changes"]))
        (job.root / "bin" / "terraform").write_text(
            f'#!/bin/bash\ncase " $* " in *" show -json "*) {shutil.which("terraform")} "$@" | jq --slurpfile x {job.root}/extra.json \'.resource_changes += $x[0]\' ;; *) exec {shutil.which("terraform")} "$@" ;; esac\n')
        (job.root / "bin" / "terraform").chmod(0o755)
        code = job.step(self.apply, PATH=f"{job.root}/bin:{os.environ['PATH']}", **env)
        return code, job

    def test_apply_stops_on_a_loss(self):
        owner, member = ({MEMBER: {"username": "raj", "role": role}} for role in ("admin", "member"))
        code, job = self.applied(ON, owner, member)
        self.assertEqual((code, job.resources("a")), (1, {}), job.log())
        self.assertIn(f"⛔ `a`: stopped. The plan would remove settings that were there before Jumpstart:\n  - `{MEMBER}: role`\n", job.summary())
        for config, live, new, env in ((ON, owner, member, {"ALLOW_DESTROY": "true"}), (ON, member, owner, {}), ("", owner, member, {})):
            code, job = self.applied(config, live, new, **env)
            self.assertEqual((code, job.resources("a")), (0, {"quick": "ok"}), job.log())

    def test_a_stack_waits_for_what_it_builds_on(self):
        code = 'data "terraform_remote_state" "org" {\n  backend = "local"\n  config  = { path = "missing.tfstate" }\n}\n'
        for config, more, event, result, outcome in ((ON, "", "pull_request", 0, "waiting"), (ON, "", "schedule", 1, "failed"), ("", "", "pull_request", 1, "failed"),
                                                     (ON, 'data "local_missing" "x" {}\n', "pull_request", 1, "failed")):
            job = self.job(config, code + more)
            folder = job.root / "infra" / "a"
            subprocess.run(["terraform", f"-chdir={folder}", "init", "-backend-config=backend.hcl"], env=job.env, capture_output=True)
            self.assertEqual(job.step(self.plan, STACK="a", STACK_DIR=str(folder), CONFIG=str(job.root / "infra" / "jumpstart.yaml"), GITHUB_EVENT_NAME=event), result, job.log())
            self.assertIn(f"outcome={outcome}", (job.root / "output").read_text())


if __name__ == "__main__":
    unittest.main()
