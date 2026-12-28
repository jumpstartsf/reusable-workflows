"""What a client with an existing setup sees before the first apply, and what stops it.

Runs the real scripts out of terraform-plan.yml and terraform-apply.yml. Needs
PyYAML, jq and terraform:

    python3 -m unittest tests.test_existing_setup -v
"""
import base64
import contextlib
import copy
import http.server
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
import unittest.mock

from tests.test_cancel import QUICK, Job, State, script
from tests.test_plan_report import READ, WORKFLOW, plan, read, report, script as python, step, write

ON = "existing_setup: true\n"
READ_GUARDRAILS = python("plan", "Check what guardrails would block")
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

    def test_an_account_becomes_an_environment(self):
        same = {'module.organization.aws_organizations_account.adopted["prod-workloads"]': {"name": "Production", "email": "b@acme.example"}}
        self.assertIn("AWS account `Production` becomes the `prod` environment. What runs in it isn't touched.", first(same, same))

    def test_only_with_the_setting(self):
        live, code = {REPO: {"name": "shop", "has_wiki": True}}, {REPO: {"name": "shop", "has_wiki": False}}
        for config in ("", "existing_setup: false\n", "# existing_setup: true\n"):
            self.assertNotIn("Your existing setup", first(live, code, config))
        self.assertNotIn("Your existing setup", report(live, code))

    def test_stacks_that_wait(self):
        text = write([{"stack": "foundation/logs", "waiting": True}])
        self.assertIn("Planned after the first apply, because they build in AWS accounts it creates: `foundation/logs`.", text)
        self.assertNotIn("didn't plan", text)

    def test_google_is_not_read(self):
        """A pull request can't sign in to Google, so it can't tell who has an account."""
        new, code = {}, {"googleworkspace_user.this": {"primary_email": "ana@acme.example"}}
        self.assertIn("someone who already has a Google account may show as new here", write([{**read(new, code, config=ON), "offline": True}]))
        self.assertIn("Google is compared with what the last apply saw", write([{**read(new, code), "offline": True}]))
        self.assertNotIn("compared with what the last apply saw", write([{**read(code, code), "offline": True}]))


class WithoutGoogle(unittest.TestCase):
    def test_only_the_google_stack(self):
        run = step("plan", "Plan without Google (identity stack on a pull request)")
        for source, expected in (('source  = "macadmins/googleworkspace"', True), ('source = "hashicorp/google"', False), ('# "macadmins/googleworkspace"', False)):
            with tempfile.TemporaryDirectory() as d:
                (pathlib.Path(d) / "main.tf").write_text(f"    {source}\n")
                env = pathlib.Path(d) / "env"
                env.touch()
                subprocess.run(["bash", "-c", run], check=True, env={**os.environ, "STACK_DIR": d, "GITHUB_ENV": str(env)})
                self.assertEqual("TF_CLI_ARGS_plan=-refresh=false" in env.read_text(), expected, source)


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


class Guardrails(unittest.TestCase):
    """An account the client already had moves under the guardrails. A stand-in for
    the AWS CLI answers for it."""
    maxDiff = None
    ID, SSO = "111122223333", "/aws-reserved/sso.amazonaws.com/"

    @classmethod
    def setUpClass(cls):
        cls.check = staticmethod(READ_GUARDRAILS["check"])
        cls.now = READ_GUARDRAILS["NOW"].date()

    def rules(self):
        ci = "arn:aws:iam::*:role/aws-*-terraform-*-role"
        return [
            {"Effect": "Deny", "Action": "*", "Resource": "*", "Condition": {"StringLike": {"aws:PrincipalArn": "arn:aws:iam::*:root"}}},
            {"Effect": "Deny", "Action": ["cloudtrail:StopLogging"], "Resource": "*", "Condition": {"ArnNotLike": {"aws:PrincipalArn": ci}}},
            {"Effect": "Deny", "NotAction": ["iam:*", "sts:*"], "Resource": "*", "Condition": {"StringNotEquals": {"aws:RequestedRegion": ["us-west-2"]}, "ArnNotLike": {"aws:PrincipalArn": ci}}},
            {"Effect": "Deny", "Action": ["iam:CreateUser"], "Resource": "*"},
            {"Effect": "Deny", "Action": "*", "Resource": "*", "Condition": {"ArnLike": {"aws:PrincipalArn": f"arn:aws:iam::*:role{self.SSO}*"}, "ArnNotLike": {"aws:PrincipalArn": [f"arn:aws:iam::*:role{self.SSO}*AWSReservedSSO_aws-prod-admin-ps_*"]}}},
        ]

    def event(self, source, name, user=None, **more):
        return {"EventSource": f"{source}.amazonaws.com", "EventName": name, "EventTime": f"{self.now}T10:00:00+00:00",
                "CloudTrailEvent": json.dumps({"userIdentity": user or {"type": "IAMUser", "userName": "jenkins", "arn": f"arn:aws:iam::{self.ID}:user/jenkins"}, **more})}

    def look(self, busy=True, closed=False, no_bills=False):
        role = lambda name: {"RoleName": f"AWSReservedSSO_{name}_0123456789abcdef", "Arn": f"arn:aws:iam::{self.ID}:role{self.SSO}us-west-2/AWSReservedSSO_{name}_0123456789abcdef"}
        assumed = lambda name, path="": {"type": "AssumedRole", "sessionContext": {"sessionIssuer": {"userName": name, "arn": f"arn:aws:iam::{self.ID}:role/{path}{name}"}}}
        seen = {
            ("eu-west-1", "false"): [self.event("ec2", "RunInstances"), self.event("iam", "CreateRole")],
            # A failed call, AWS's own service, and Jumpstart's CI are no use of the region.
            ("us-east-1", "false"): [self.event("ec2", "RunInstances", errorCode="AccessDenied"), self.event("ec2", "CreateTags", assumed("AWSServiceRoleForAutoScaling", "aws-service-role/autoscaling.amazonaws.com/")),
                                     self.event("s3", "CreateBucket", assumed("aws-prod-terraform-apply-role")), self.event("iam", "CreateRole")],
            ("us-east-1", "CreateUser"): [self.event("iam", "CreateUser"), self.event("transfer", "CreateUser")],
        } if busy else {}
        calls = []

        def aws(*args, role=None, region=None):
            calls.append((args, role))
            if role and closed:
                raise RuntimeError("AccessDenied")
            command, get = args[:2], lambda flag: args[args.index(flag) + 1]
            if command == ("cloudtrail", "lookup-events"):
                return {"Events": seen.get((region, get("--lookup-attributes").split("AttributeValue=")[1]), [])}
            if command == ("ce", "get-cost-and-usage"):
                if no_bills:
                    raise RuntimeError("DataUnavailableException")
                cost = lambda r, s, a: {"Keys": [r, s], "Metrics": {"UnblendedCost": {"Amount": a}}}
                return {"ResultsByTime": [{"Groups": [cost("eu-west-1", "Amazon Simple Storage Service", "1.2"), cost("us-east-1", "AWS CloudTrail", "2"), cost("us-east-1", "Amazon DynamoDB", "0")]}]} if busy else {}
            if command == ("iam", "get-credential-report"):
                last = f"{self.now}T09:00:00+00:00" if busy else "no_information"
                return {"Content": base64.b64encode(f"user,password_last_used,access_key_1_active,access_key_1_last_used_date,access_key_2_active,access_key_2_last_used_date\n<root_account>,{last},{str(busy).lower()},N/A,false,N/A\n".encode()).decode()}
            if command == ("iam", "list-roles"):
                return {"Roles": [role_("aws-prod-admin-ps")] + [role_("PowerUsers")] * busy}
            return {
                ("sts", "get-caller-identity"): {}, ("ec2", "describe-regions"): {"Regions": [{"RegionName": r} for r in ("us-west-2", "us-east-1", "eu-west-1")]},
                ("iam", "generate-credential-report"): {"State": "COMPLETE"}, ("iam", "get-role"): {"Role": {"RoleLastUsed": {"LastUsedDate": f"{self.now}T08:00:00+00:00"}}},
                ("organizations", "list-parents"): {"Parents": [{"Id": {self.ID: "ou-live", "ou-live": "ou-work"}.get(args[-1], "r-abcd")}]},
                ("organizations", "list-roots"): {"Roots": [{"PolicyTypes": [{"Type": "SERVICE_CONTROL_POLICY", "Status": "ENABLED"}]}]},
                ("organizations", "list-policies-for-target"): {"Policies": [{"Name": "FullAWSAccess", "AwsManaged": True}] + [{"Name": "no-public-s3", "AwsManaged": False}] * ("ou-work" in args)},
                ("cloudformation", "list-stack-sets"): {"Summaries": [{"StackSetName": n, "PermissionModel": "SERVICE_MANAGED", "AutoDeployment": {"Enabled": on, "RetainStacksOnAccountRemoval": False}} for n, on in (("security-roles", True), ("aws-prod-adopted-stackset", False))]},
                ("cloudformation", "list-stack-instances"): {"Summaries": [{"OrganizationalUnitId": "ou-work"}]},
            }[command]

        role_ = role
        with unittest.mock.patch.dict(READ_GUARDRAILS, aws=aws), unittest.mock.patch.dict(os.environ, AWS_ROLE_ARN="arn:aws:iam::999999999999:role/aws-mgmt-terraform-plan-role"), contextlib.redirect_stderr(io.StringIO()):
            found = self.check("prod", self.ID, self.rules())
        self.assertEqual({r for _, r in calls if r}, {f"arn:aws:iam::{self.ID}:role/aws-prod-terraform-plan-role"})
        self.assertFalse([a for a, _ in calls if not re.match("get|list|describe|lookup|generate", a[1])], "it only reads")
        return write([{"stack": "foundation/aws-org", "compared": True, "people": {}, "warnings": [], "here": {"access": [], "guards": [], "items": []}, "main": {"access": [], "guards": [], "items": []}, "guardrails": [found]}])

    def test_what_stops_working(self):
        text = self.look()
        self.assertTrue(text.startswith("### ⚠️"), text)
        self.assertIn(f"""**Guardrails for prod** (account `{self.ID}`)

⚠️ **In use now, and blocked once this is applied:**

- Region `eu-west-1`: it makes changes there (`ec2:RunInstances`) and it pays for Amazon Simple Storage Service there. To keep it, add it to `client.regions.allowed`.
- `iam:CreateUser`: used 1 time, last on {self.now}, by `jenkins`.
- The root user: last used on {self.now}.
- The root user's access key, which is active.
- Everyone who signs in with permission set `PowerUsers` (last used on {self.now}).

It moves to another unit, so what its current one gives it stops applying:

- service control policy `no-public-s3`
- StackSet `security-roles`, **which deletes its stacks from the account**
""", text)

    def test_nothing_in_use(self):
        self.assertIn("Nothing it did in the last 90 days would be blocked.", self.look(busy=False))

    def test_what_it_cannot_check(self):
        text = self.look(no_bills=True)
        self.assertIn("- Region `eu-west-1`: it makes changes there (`ec2:RunInstances`). To keep it", text)
        self.assertIn("⚠️ Couldn't check the regions it uses. The run below has the error.", text)
        text = self.look(closed=True)
        self.assertIn("⚠️ **Not checked.** Jumpstart's roles aren't in this account yet", text)
        self.assertNotIn("Nothing it did", text)

    def test_only_accounts_that_move(self):
        policy = lambda name, index, sid: {"type": "aws_organizations_policy", "name": name, "index": index, "change": {"after": {"content": json.dumps({"Statement": [{"Sid": sid}]})}}}
        account = lambda key, old, new, unknown=False, name="adopted": {"type": "aws_organizations_account", "name": name, "index": f"{key}-workloads", "change": {"before": {"id": key, "parent_id": old}, "after": {"id": key, "parent_id": new}, "after_unknown": {"parent_id": True} if unknown else {}}}
        made = {"resource_changes": [policy("baseline", None, "all"), policy("protected", "prod", "prod"), account("prod", "ou-1", None, True), account("staging", "ou-1", "ou-2"), account("dev", "ou-1", "ou-1"), account("logs", "ou-1", "ou-2", name="this")]}
        self.assertEqual([(s, a, [x["Sid"] for x in d]) for s, a, d in READ_GUARDRAILS["moves"](made)], [("prod", "prod", ["all", "prod"]), ("staging", "staging", ["all"])])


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
