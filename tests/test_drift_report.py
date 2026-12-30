"""What the drift report finds, leaves out and says.

Runs the real script out of drift-report.yml against stand-ins for AWS, GitHub
and Cloudflare, and the plan's own jq on sample plans. Needs PyYAML and jq:

    python3 -m unittest tests.test_drift_report -v
"""
import datetime as dt
import io
import json
import os
import pathlib
import re
import subprocess
import tempfile
import unittest
import urllib.error

import yaml

FOLDER = pathlib.Path(__file__).parent.parent / ".github" / "workflows"
REGION = "us-west-2"
START = dt.date(2026, 3, 1)
MGMT, DEV = "111111111111", "222222222222"


def step(workflow, job, name):
    steps = yaml.safe_load((FOLDER / workflow).read_text())["jobs"][job]["steps"]
    return next(s["run"] for s in steps if s.get("name") == name)


SCRIPT = compile(step("drift-report.yml", "report", "Compare and report").split("<<'PY'\n", 1)[1].rsplit("PY\n", 1)[0], "drift-report.yml", "exec")


def managed(kind, **attributes):
    return {"mode": "managed", "type": kind, "instances": [{"attributes": attributes}]}


def change(address, *actions, attributes=(), outside=True, **more):
    return {"address": address, "type": address.split(".")[-2] if "." in address else address, "actions": list(actions or ["update"]),
            "attributes": list(attributes), "outside": outside, "arn": None, "id": None, **more}


class World:
    """An organization with a dev account, its state, and a private infra repo."""

    def __init__(self, unmanaged=True, notify=("kim",), ignore=()):
        self.config = {
            "drift": {"unmanaged": unmanaged, "notify": list(notify), "ignore": list(ignore)},
            "accounts": {"acme-mgmt": "aws-mgmt-terraform-plan-role", "acme-dev": "aws-dev-terraform-plan-role", "acme-sandbox-ana": None},
            "sandboxes": ["acme-sandbox-ana"], "primary_region": REGION, "state_region": REGION, "allowed_regions": [REGION],
            "state_bucket_format": "aws-mgmt-tfstate-%s-s3", "mgmt_role": "aws-mgmt-terraform-plan-role", "github_org": None,
            "cloudflare_account": None, "cloudflare_super_admins": ["Root@acme.example"], "google_admin": None, "mode": "managed"}
        self.org = {"acme-mgmt": MGMT, "acme-dev": DEV, "acme-sandbox-ana": "333333333333"}
        self.state = [managed("aws_organizations_account", id=DEV), managed("aws_organizations_account", id="333333333333")]
        self.plans, self.failed = {"foundation/logs": []}, []
        self.live = {}       # (account, "service call") -> answer
        self.broken = {}     # the same -> error
        self.events = {}     # resource name -> CloudTrail events
        self.web = {}        # URL without its query -> answer
        self.issues, self.comments, self.private, self.seen = {}, [], True, None

    def aws(self, creds, *args, region=REGION):
        account, call = (creds or {}).get("id"), " ".join(args[:2])
        if call == "organizations list-accounts":
            return {"Accounts": [{"Name": n, "Id": i, "Status": "ACTIVE", "Arn": f"arn:aws:organizations::{MGMT}:account/o-1/{i}"} for n, i in self.org.items()]}
        if call == "s3api list-objects-v2":
            return {"Contents": [{"Key": "a/terraform.tfstate"}, {"Key": "a/terraform.tfstate.tflock"}]}
        if call == "s3api get-object":
            pathlib.Path(args[-1]).write_text(json.dumps({"resources": self.state}))
            return {}
        if call == "cloudtrail lookup-events":
            name = args[args.index("--lookup-attributes") + 1].split("AttributeValue=")[1]
            return {"Events": self.events.get(name, [])}
        assert args[1].split("-")[0] in ("list", "describe", "get"), f"not a read: {call}"
        if (account, call) in self.broken:
            raise self.m["Problem"](self.broken[account, call])
        return self.live.get((account, call), {})

    def fetch(self, url, token, method="GET", body=None, form=False):
        base, route = "https://api.github.com/repos/acme/infra", url.split("?")[0]
        if route in self.web or not re.match(base + "(/issues.*|/labels)?/?$", route):
            if route not in self.web:
                raise urllib.error.HTTPError(url, 403, "no", {}, io.BytesIO())
            return self.web[route]
        route = route.removeprefix(base).strip("/")
        if route == "":
            return {"private": self.private}
        if route == "labels":
            return {}
        if route.endswith("/comments"):
            self.comments.append(body["body"])
            return {}
        if route == "issues" and method == "GET":
            return sorted(self.issues.values(), key=lambda i: -i["number"])
        if route == "issues":
            number = len(self.issues) + 1
            self.issues[number] = {"number": number, "state": "open", "html_url": f"https://github.com/acme/infra/issues/{number}",
                                   "user": {"login": "github-actions[bot]"}, **body}
            return self.issues[number]
        self.issues[int(route.split("/")[1])].update(body)
        return {}

    def night(self, day=0):
        """Runs the report `day` days after the start. Returns what the app gets."""
        with tempfile.TemporaryDirectory() as work:
            root = pathlib.Path(work)
            (root / "config.json").write_text(json.dumps(self.config))
            (root / "changes").mkdir()
            for n, (stack, changes) in enumerate(self.plans.items()):
                (root / "changes" / f"{n}.json").write_text(json.dumps({"stack": stack, "outcome": "failed" if stack in self.failed else "planned", "changes": changes}))
            if self.seen is not None:
                (root / "seen.json").write_text(self.seen)
            os.environ.update({"WORK": work, "INFRA_DIR": work, "MGMT_ACCOUNT_ID": MGMT, "REPO": "acme/infra", "SHA": "abc", "RUN_ID": "7", "RUN_URL": "https://github.com/acme/infra/actions/runs/7/attempts/1",
                               "GH_TOKEN": "x", "GITHUB_STEP_SUMMARY": os.devnull, "GITHUB_OUTPUT": str(root / "output"), "GITHUB_ACCESS": "", "APP_ID": "1", "APP_INSTALLATION_ID": "2", "APP_PRIVATE_KEY": "x",
                               "CLOUDFLARE_API_TOKEN": "x", "GOOGLE_SA": "sa", "GOOGLE_SA_TOKEN": "x", "GOOGLE_WANTED": "true"})
            os.environ.pop("GITHUB_API_URL", None)
            self.m = m = {"__name__": "drift_report"}
            exec(SCRIPT, m)
            m.update(today=START + dt.timedelta(days=day), aws=self.aws, fetch=self.fetch, app_token=lambda creds: "x", sign_in=lambda account, role: {"id": account})
            m["time"].sleep, sleep = lambda s: None, m["time"].sleep
            self.said = []
            m["print"] = lambda *a, **k: self.said.append(" ".join(map(str, a)))
            try:
                m["main"]()
                self.code = 0
            except SystemExit as e:
                self.code = e.code
            finally:
                m["time"].sleep = sleep
            if (root / "output").read_text() == "remembered=true\n":
                self.seen = (root / "seen.json").read_text()
            report = json.loads((root / "drift.json").read_text())
            assert not re.search(r"(Attribute|Key|Type|Value)Error", json.dumps(report["unread"])), report["unread"]
            return report

    def found(self, day=0):
        return [r["resource"] for r in self.night(day)["resources"]]


def event(name, user, at, role=None, **more):
    issuer = {"sessionContext": {"sessionIssuer": {"userName": role}}} if role else {}
    return {"EventName": name, "Username": user, "EventTime": at, "ReadOnly": "false", "CloudTrailEvent": json.dumps({"eventTime": at, "userIdentity": issuer, **more})}


class Aws(unittest.TestCase):
    def test_reports_what_no_state_file_has(self):
        w = World()
        w.state += [managed("aws_s3_bucket", id="ours", arn="arn:aws:s3:::ours"), managed("aws_sqs_queue", id="https://sqs/222222222222/ours", arn="arn:aws:sqs:x"),
                    managed("aws_nat_gateway", id="nat-0123456789abcdef0"), managed("aws_cloudwatch_log_group", id="app", arn=f"arn:aws:logs:{REGION}:{DEV}:log-group:app")]
        w.live = {
            (DEV, "s3api list-buckets"): {"Buckets": [{"Name": "ours"}, {"Name": "by-hand"}]},
            (DEV, "sqs list-queues"): {"QueueUrls": ["https://sqs/222222222222/ours", "https://sqs/222222222222/by-hand"]},
            (DEV, "ec2 describe-nat-gateways"): {"NatGateways": [{"NatGatewayId": "nat-0123456789abcdef0", "State": "available"}]},
            (DEV, "logs describe-log-groups"): {"logGroups": [{"logGroupName": "app"}, {"logGroupName": "/aws/lambda/x"}]},
            (DEV, "dynamodb list-tables"): {"TableNames": ["orders"]},
        }
        self.assertEqual(w.found(), ["aws_dynamodb_table/orders", "aws_s3_bucket/by-hand", "aws_sqs_queue/by-hand"])
        self.assertEqual(w.code, 0)    # unmanaged alone doesn't fail the run

    def test_the_same_name_in_another_account_is_not_ours(self):
        w = World()
        w.state.append(managed("aws_dynamodb_table", id="orders", arn=f"arn:aws:dynamodb:{REGION}:{MGMT}:table/orders"))
        w.live = {(a, "dynamodb list-tables"): {"TableNames": ["orders"]} for a in (MGMT, DEV)}
        self.assertEqual([(r["account"], r["resource"]) for r in w.night()["resources"]], [("acme-dev", "aws_dynamodb_table/orders")])

    def test_leaves_out_what_aws_makes(self):
        w = World()
        w.live = {
            (DEV, "ec2 describe-vpcs"): {"Vpcs": [{"VpcId": "vpc-default", "IsDefault": True}]},
            (DEV, "ec2 describe-subnets"): {"Subnets": [{"SubnetId": "subnet-1", "VpcId": "vpc-default"}]},
            (DEV, "ec2 describe-internet-gateways"): {"InternetGateways": [{"InternetGatewayId": "igw-1", "Attachments": [{"VpcId": "vpc-default"}]}]},
            (DEV, "ec2 describe-security-groups"): {"SecurityGroups": [{"GroupId": "sg-1", "GroupName": "default", "VpcId": "vpc-default"}, {"GroupId": "sg-2", "GroupName": "default", "VpcId": "vpc-x"}]},
            (DEV, "iam get-account-authorization-details"): {"RoleDetailList": [
                {"RoleName": n, "Path": p, "Arn": f"arn:aws:iam::{DEV}:role{p}{n}"} for p, n in (
                    ("/aws-service-role/ecs.amazonaws.com/", "AWSServiceRoleForECS"), ("/aws-reserved/sso.amazonaws.com/", "AWSReservedSSO_x_1"), ("/", "OrganizationAccountAccessRole"))]},
            (DEV, "kms list-keys"): {"Keys": [{"KeyId": "k", "KeyArn": "arn:k"}]},
            (DEV, "kms describe-key"): {"KeyMetadata": {"KeyManager": "AWS"}},
            (DEV, "backup list-backup-vaults"): {"BackupVaultList": [{"BackupVaultName": "Default", "BackupVaultArn": "arn:v"}]},
        }
        self.assertEqual(w.found(), [])
        self.assertEqual(w.issues, {})

    def test_an_unmanaged_vpc_is_one_finding(self):
        w = World()
        w.live = {(DEV, "ec2 describe-vpcs"): {"Vpcs": [{"VpcId": "vpc-1"}]},
                  (DEV, "ec2 describe-subnets"): {"Subnets": [{"SubnetId": "subnet-1", "VpcId": "vpc-1"}]},
                  (DEV, "ec2 describe-instances"): {"Reservations": [{"Instances": [{"InstanceId": "i-1", "VpcId": "vpc-1", "State": {"Name": "running"}}]}]}}
        self.assertEqual(w.found(), ["aws_instance/i-1", "aws_vpc/vpc-1"])

    def test_stacks_and_what_they_made(self):
        w = World()
        w.state.append(managed("aws_cloudformation_stack_set", id="aws-dev-terraform-ci-stackset", name="aws-dev-terraform-ci-stackset"))
        w.live = {
            (DEV, "cloudformation describe-stacks"): {"Stacks": [{"StackName": "StackSet-aws-dev-terraform-ci-stackset-1", "StackId": "arn:s1"}, {"StackName": "by-hand", "StackId": "arn:s2"}]},
            (DEV, "cloudformation list-stack-resources"): {"StackResourceSummaries": [{"PhysicalResourceId": "aws-dev-terraform-plan-role"}, {"PhysicalResourceId": "stack-bucket"}]},
            (DEV, "s3api list-buckets"): {"Buckets": [{"Name": "stack-bucket"}]},
            (DEV, "iam get-account-authorization-details"): {"RoleDetailList": [{"RoleName": "aws-dev-terraform-plan-role", "Path": "/", "Arn": "arn:r", "AttachedManagedPolicies": [{"PolicyArn": "arn:p"}]}]},
        }
        self.assertEqual(w.found(), ["aws_cloudformation_stack/by-hand"])

    def test_policies_and_rules_added_to_what_terraform_manages(self):
        w = World()
        role = f"arn:aws:iam::{DEV}:role/app"
        w.state += [managed("aws_iam_role", id="app", name="app", arn=role), managed("aws_iam_role_policy_attachment", role="app", policy_arn="arn:ok"),
                    managed("aws_security_group", id="sg-0123456789abcdef0"), managed("aws_vpc_security_group_ingress_rule", id="sgr-1", security_group_id="sg-0123456789abcdef0", security_group_rule_id="sgr-1")]
        w.live = {
            (DEV, "iam get-account-authorization-details"): {"RoleDetailList": [{"RoleName": "app", "Path": "/", "Arn": role, "RolePolicyList": [{"PolicyName": "extra"}],
                                                                               "AttachedManagedPolicies": [{"PolicyArn": "arn:ok"}, {"PolicyArn": "arn:aws:iam::aws:policy/AdministratorAccess"}]}]},
            (DEV, "ec2 describe-security-group-rules"): {"SecurityGroupRules": [{"GroupId": "sg-0123456789abcdef0", "SecurityGroupRuleId": "sgr-1", "IsEgress": False},
                                                                                {"GroupId": "sg-0123456789abcdef0", "SecurityGroupRuleId": "sgr-2", "IsEgress": False},
                                                                                {"GroupId": "sg-inline", "SecurityGroupRuleId": "sgr-3", "IsEgress": False}]},
        }
        self.assertEqual(w.found(), ["aws_iam_role_policy/app:extra", "aws_iam_role_policy_attachment/app/arn:aws:iam::aws:policy/AdministratorAccess",
                                     "aws_vpc_security_group_ingress_rule/sg-0123456789abcdef0/sgr-2"])

    def test_sign_in_access_given_by_hand(self):
        w = World()
        center, ps, theirs = "arn:aws:sso:::instance/ssoins-1", "arn:aws:sso:::permissionSet/ssoins-1/ps-1", "arn:aws:sso:::permissionSet/ssoins-1/ps-2"
        ours = f"g-1,GROUP,{DEV},AWS_ACCOUNT,{ps},{center}"
        w.state += [managed("aws_identitystore_group", id="d-1/g-1"), managed("aws_identitystore_group_membership", id="d-1/m-1"),
                    managed("aws_ssoadmin_permission_set", id=f"{ps},{center}", arn=ps), managed("aws_ssoadmin_account_assignment", id=ours)]
        w.live = {
            (MGMT, "sso-admin list-instances"): {"Instances": [{"IdentityStoreId": "d-1", "InstanceArn": center}]},
            (MGMT, "identitystore list-users"): {"Users": [{"UserId": "u-1", "UserName": "ana@acme.example"}, {"UserId": "u-2", "UserName": "eve@acme.example"}]},
            (MGMT, "identitystore list-groups"): {"Groups": [{"GroupId": "g-1", "DisplayName": "aws-prod-admin"}, {"GroupId": "g-2", "DisplayName": "by-hand"}]},
            (MGMT, "identitystore list-group-memberships"): {"GroupMemberships": [{"MembershipId": "m-1", "MemberId": {"UserId": "u-1"}}, {"MembershipId": "m-2", "MemberId": {"UserId": "u-2"}}]},
            (MGMT, "sso-admin list-permission-sets"): {"PermissionSets": [ps, theirs]},
            (MGMT, "sso-admin describe-permission-set"): {"PermissionSet": {"Name": "Prod-Temporary-Admin"}},
            (MGMT, "sso-admin list-accounts-for-provisioned-permission-set"): {"AccountIds": [DEV]},
            (MGMT, "sso-admin list-account-assignments"): {"AccountAssignments": [{"PrincipalId": "g-1", "PrincipalType": "GROUP"}, {"PrincipalId": "u-2", "PrincipalType": "USER"}]},
        }
        w.live |= {(DEV, call): answer for (account, call), answer in w.live.items() if account == MGMT}    # only the management account is asked
        self.assertEqual(w.found(), ["aws_identitystore_group/by-hand", "aws_identitystore_group_membership/aws-prod-admin/eve@acme.example",
                                     f"aws_ssoadmin_account_assignment/Prod-Temporary-Admin/{DEV}/eve@acme.example", "aws_ssoadmin_permission_set/Prod-Temporary-Admin"])

    def test_accounts_outside_the_code_and_sandboxes(self):
        w = World()
        w.org["surprise"] = "444444444444"
        w.live = {("333333333333", "s3api list-buckets"): {"Buckets": [{"Name": "anas-toy"}]}}
        report = w.night()
        self.assertEqual([r["resource"] for r in report["resources"]], ["aws_organizations_account/surprise"])
        self.assertEqual(report["unread"][0]["where"], "surprise")

    def test_who_made_it(self):
        w = World()
        w.live = {(DEV, "s3api list-buckets"): {"Buckets": [{"Name": "b"}]}, (DEV, "sqs list-queues"): {"QueueUrls": ["https://q/lost"]}}
        w.events = {"b": [event("PutBucketTagging", "later@acme.example", "2026-02-20T00:00:00Z"), event("CreateBucket", "ana@acme.example", "2026-02-19T10:00:00Z", "AWSReservedSSO_x"),
                          event("CreateBucket", "eve", "2026-02-01T00:00:00Z", errorCode="AccessDenied")],
                    "https://q/lost": [event("CreateQueue", "jumpstart-apply", "2026-01-01T00:00:00Z", "aws-dev-terraform-apply-role")]}
        by = {r["resource"]: (r["by"], r["at"], r["did"]) for r in w.night()["resources"]}
        self.assertEqual(by, {"aws_s3_bucket/b": ("ana@acme.example", "2026-02-19", "CreateBucket"), "aws_sqs_queue/lost": ("Terraform (CI)", "2026-01-01", "CreateQueue")})
        self.assertIn("| `aws_s3_bucket/b` | `acme-dev global` | `ana@acme.example`, 2026-02-19 | 2026-03-01 |", w.issues[1]["body"])


class Memory(unittest.TestCase):
    def test_kept_when_the_job_fails(self):
        """A change made outside fails the job every night. actions/cache by itself
        would save nothing then, and tell everyone the same news again."""
        steps = yaml.safe_load((FOLDER / "drift-report.yml").read_text())["jobs"]["report"]["steps"]
        read, kept = ([s for s in steps if s.get("uses", "").startswith(f"actions/cache/{x}@")] for x in ("restore", "save"))
        self.assertEqual((len(read), len(kept)), (1, 1))
        self.assertFalse([s for s in steps if s.get("uses", "").startswith("actions/cache@")])
        self.assertEqual(kept[0]["if"], "${{ !cancelled() && steps.compare.outputs.remembered == 'true' }}")
        self.assertEqual([kept[0]["with"][k] for k in ("path", "key")], [read[0]["with"][k] for k in ("path", "key")])


class Changes(unittest.TestCase):
    def test_outside_changes_fail_the_run_and_name_who(self):
        w = World()
        w.plans["envs/dev"] = [change("module.x.aws_security_group.web", attributes=["ingress"], arn=f"arn:aws:ec2:{REGION}:{DEV}:security-group/sg-1", id="sg-1"),
                               change("aws_sqs_queue.gone", "create"), change("aws_sqs_queue.new", "create", outside=False)]
        w.events = {"sg-1": [event("AuthorizeSecurityGroupIngress", "ana", "2026-02-28T00:00:00Z"), event("CreateTags", "ci", "2026-02-28T09:00:00Z", "aws-dev-terraform-apply-role")]}
        report = w.night()
        self.assertEqual((w.code, report["outside"], report["pending"], report["waiting"]), (1, 2, 1, 0))
        self.assertIn("| `envs/dev:module.x.aws_security_group.web` | changed: `ingress` | `ana`, 2026-02-28 | 2026-03-01 |", w.issues[1]["body"])
        self.assertIn("| `envs/dev:aws_sqs_queue.gone` | deleted |", w.issues[1]["body"])
        self.assertNotIn("aws_sqs_queue.new", w.issues[1]["body"])

    def test_unapplied_code_is_news_after_a_week(self):
        w = World()
        w.plans["envs/dev"] = [change("aws_sqs_queue.new", "create", outside=False)]
        w.night(0)
        w.night(6)
        self.assertEqual((w.issues, w.code), ({}, 0))
        w.night(8)    # a missed night doesn't matter
        self.assertEqual((w.issues[1]["title"], w.code), ("Infrastructure drift: 1 not applied", 0))
        w.night(9)
        self.assertEqual((len(w.issues), w.comments), (1, []))

    def test_what_a_read_only_plan_cannot_see(self):
        w = World()
        w.plans["foundation/github"] = [change("module.github.github_repository_ruleset.tags", attributes=["bypass_actors"])]
        self.assertEqual((w.night()["outside"], w.code), (0, 0))
        w.plans["foundation/github"][0]["attributes"].append("enforcement")
        self.assertEqual((w.night(1)["changes"][0]["attributes"], w.code), (["enforcement"], 1))

    def test_a_failed_plan_fails_the_report_and_keeps_the_issue(self):
        w = World()
        w.plans["envs/dev"] = [change("aws_sqs_queue.q", attributes=["tags"])]
        w.night(0)
        w.plans["envs/dev"], w.failed = [], ["envs/dev"]
        w.night(1)
        self.assertEqual((w.issues[1]["state"], w.code), ("open", 1))
        w.failed = []
        w.night(2)
        self.assertEqual((w.issues[1]["state"], w.code), ("closed", 0))

    def test_only_changes_when_unmanaged_is_off(self):
        w = World(unmanaged=False)
        w.live = {(DEV, "s3api list-buckets"): {"Buckets": [{"Name": "b"}]}}
        w.plans["envs/dev"] = [change("aws_sqs_queue.q", attributes=["tags"])]
        report = w.night()
        self.assertEqual((report["outside"], report["unmanaged"], report["checked_unmanaged"]), (1, 0, False))


class Issue(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.buckets("a")

    def buckets(self, *names):
        self.w.live = {(DEV, "s3api list-buckets"): {"Buckets": [{"Name": n} for n in names]}}

    def test_opens_once_adds_news_and_closes(self):
        w = self.w
        w.night(0)
        self.assertEqual((w.issues[1]["title"], w.issues[1]["assignees"], w.issues[1]["labels"]), ("Infrastructure drift: 1 not managed by Terraform", ["kim"], ["infra-drift"]))
        w.night(1)
        self.assertEqual((len(w.issues), w.comments), (1, []))
        self.buckets("a", "b")
        w.night(2)
        self.assertEqual(w.comments, ["@kim 1 new since the last check:\n\n- `aws_s3_bucket/b` (`acme-dev`)"])
        self.assertIn("| 2026-03-03 |", w.issues[1]["body"])
        self.buckets()
        w.night(3)
        self.assertEqual((w.issues[1]["state"], w.comments[-1]), ("closed", "Everything matches the code again."))
        self.buckets("a")
        w.night(4)
        self.assertEqual(len(w.issues), 2)

    def test_closed_by_hand_stays_closed_until_something_new(self):
        w = self.w
        w.night(0)
        w.issues[1]["state"] = "closed"
        w.night(1)
        self.assertEqual((len(w.issues), w.issues[1]["state"]), (1, "closed"))
        self.buckets("a", "b")
        w.night(2)
        self.assertEqual(w.issues[2]["state"], "open")

    def test_unreadable_is_not_gone(self):
        w = self.w
        w.night(0)
        w.broken = {(DEV, "s3api list-buckets"): "An error occurred (AccessDenied)"}
        report = w.night(1)
        self.assertEqual((w.issues[1]["state"], report["unread"][0]["what"]), ("open", "aws_s3_bucket"))
        w.broken = {}
        self.assertEqual(w.night(2)["resources"][0]["since"], "2026-03-01")
        self.assertEqual(w.comments, [])

    def test_a_service_not_offered_there_is_no_problem(self):
        w = self.w
        w.broken = {(DEV, "apprunner list-services"): 'Could not connect to the endpoint URL: "https://apprunner.x.amazonaws.com/"'}
        self.assertEqual(w.night()["unread"], [])

    def test_lost_memory_does_not_repeat_the_news(self):
        w = self.w
        w.night(0)
        w.seen = None
        w.night(1)
        self.assertEqual((len(w.issues), w.comments), (1, []))

    def test_ignore(self):
        w = self.w
        w.config["drift"]["ignore"] = [{"resource": "aws_s3_bucket/legacy-*", "reason": "x"}, {"resource": 'infra/cf:module.pages["api"]*', "attributes": ["deployment_configs"], "reason": "x"}]
        self.buckets("legacy-1", "legacy-2")
        w.plans["infra/cf"] = [change('module.pages["api"].cloudflare_pages_project.this', attributes=["deployment_configs"])]
        report = w.night(0)
        self.assertEqual((report["ignored"], report["unmanaged"], report["outside"], w.issues, w.code), (3, 0, 0, {}, 0))
        w.plans["infra/cf"][0]["attributes"].append("name")
        self.assertEqual(w.night(1)["outside"], 1)
        w.plans["infra/cf"] = [change('module.pages["api"].cloudflare_pages_project.this', "create")]
        self.assertEqual(w.night(2)["outside"], 1)    # deleting it isn't covered

    def test_a_public_repo_shows_nothing(self):
        w = self.w
        w.private = False
        report = w.night()
        self.assertEqual((w.issues, report["resources"], report["unmanaged"]), ({}, [], 1))
        self.assertNotIn("aws_s3_bucket/a", "\n".join(w.said))

    def test_names_cannot_be_markup(self):
        self.buckets("a`|<img>\n@everyone")
        self.w.night()
        self.assertIn("| `aws_s3_bucket/a  <img> @everyone` |", self.w.issues[1]["body"])


class Saas(unittest.TestCase):
    def test_github(self):
        w = World()
        w.config["github_org"] = "acme"
        w.state += [managed("github_repository", name="infra"), managed("github_team", id="1"), managed("github_membership", username="Kim"),
                    managed("github_repository_ruleset", repository="infra", name="main")]
        gh = "https://api.github.com"
        w.web = {f"{gh}/orgs/acme/repos": [{"name": "infra"}, {"name": "side-project"}], f"{gh}/orgs/acme/teams": [{"id": 1, "slug": "a"}, {"id": 2, "slug": "b"}],
                 f"{gh}/orgs/acme/members": [{"login": "kim"}, {"login": "eve"}], f"{gh}/orgs/acme/outside_collaborators": [{"login": "contractor"}],
                 f"{gh}/repos/acme/infra/keys": [{"id": 5, "title": "laptop"}]}
        report = w.night()
        self.assertEqual([r["resource"] for r in report["resources"]], ["github_membership/eve", "github_repository/side-project", "github_repository_collaborator/contractor",
                                                                       "github_repository_deploy_key/infra/laptop", "github_team/b"])
        self.assertEqual(report["unread"], [])    # no rulesets on GitHub Free

    def test_github_rules(self):
        """The organization's rules show up on each repo they cover, and count once."""
        w = World()
        w.config["github_org"] = "acme"
        w.state += [managed("github_repository", name="app"), managed("github_repository", name="infra"), managed("github_repository_ruleset", repository="infra", name="main"),
                    managed("github_organization_ruleset", name="Managed")]
        rules = [{"name": "Managed", "source_type": "Organization"}, {"name": "By hand", "source_type": "Organization"}, {"name": "main", "source_type": "Repository"}]
        gh = "https://api.github.com"
        w.web = {f"{gh}/orgs/acme/{x}": [] for x in ("teams", "members", "outside_collaborators")} | {f"{gh}/orgs/acme/repos": [{"name": "app"}, {"name": "infra"}]} | {
            f"{gh}/repos/acme/{r}/{x}": rows for r in ("app", "infra") for x, rows in (("keys", []), ("rulesets", rules))}
        report = w.night()
        self.assertEqual([r["resource"] for r in report["resources"]], ["github_organization_ruleset/By hand", "github_repository_ruleset/app/main"])
        self.assertEqual(report["unread"], [])

    def test_cloudflare(self):
        w = World()
        w.config["cloudflare_account"] = "cf"
        w.state += [managed("cloudflare_zone", id="z1"), managed("cloudflare_dns_record", id="r1"), managed("cloudflare_pages_project", id="site", name="site"), managed("cloudflare_account_member", id="m1"),
                    managed("cloudflare_worker", id="uuid", name="cf-dev-web-worker")]
        cf, ok = "https://api.cloudflare.com/client/v4", lambda *rows: {"result": list(rows), "result_info": {"total_pages": 1}}
        w.web = {f"{cf}/accounts/cf/{r}": ok() for r in ("cfd_tunnel", "access/groups", "access/policies", "storage/kv/namespaces", "d1/database")} | {
            f"{cf}/accounts/cf/workers/scripts": ok({"id": "cf-dev-web-worker"}, {"id": "by-hand"}),
            f"{cf}/zones": ok({"id": "z1", "name": "acme.example"}),
            f"{cf}/zones/z1/dns_records": ok({"id": "r1", "name": "acme.example", "type": "A"}, {"id": "r2", "name": "old.acme.example", "type": "CNAME"}, {"id": "r3", "name": "acme.example", "type": "TXT", "content": "\"site-verification=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\""},
                                             {"id": "r3", "name": "acme.example", "type": "MX", "meta": {"email_routing": True}}),
            f"{cf}/accounts/cf/pages/projects": ok({"name": "site", "id": "uuid"}, {"name": "test-site"}),
            f"{cf}/accounts/cf/access/apps": ok({"id": "a", "name": "App Launcher", "type": "app_launcher"}),
            f"{cf}/accounts/cf/members": ok({"id": "m1", "user": {"email": "kim@acme.example"}}, {"id": "m2", "user": {"email": "root@acme.example"}}, {"id": "m3", "user": {"email": "eve@acme.example"}})}
        report = w.night()
        self.assertEqual([r["resource"] for r in report["resources"]], ["cloudflare_account_member/eve@acme.example", "cloudflare_dns_record/acme.example (TXT site-verification=aaaaaaaaaaaaaaaaaaaaaa…)", "cloudflare_dns_record/old.acme.example (CNAME)", "cloudflare_pages_project/test-site", "cloudflare_workers_script/by-hand"])
        self.assertEqual([(u["what"], u["why"]) for u in report["unread"]], [("R2 buckets", "HTTP 403")])


class Plan(unittest.TestCase):
    """The jq in terraform-plan that keeps what changed."""

    def keep(self, plan):
        run = step("terraform-plan.yml", "plan", "Plan")
        program = re.search(r"jq --arg stack \"\$STACK\" '\n(.*?)' \\\n", run, re.S).group(1)
        out = subprocess.run(["jq", "--arg", "stack", "envs/dev", program], input=json.dumps(plan), capture_output=True, text=True, check=True).stdout
        return json.loads(out)

    def test_names_what_changed_and_never_a_value(self):
        kept = self.keep({
            "resource_drift": [{"address": "aws_sqs_queue.q", "change": {"actions": ["update"], "before": {"delay": 1, "arn": "arn:q"}, "after": {"delay": 9, "arn": "arn:q"}}},
                               {"address": "aws_lambda_function.f", "change": {"actions": ["update"], "before": {"modified": 1}, "after": {"modified": 2}}},
                               {"address": "aws_sns_topic.t", "change": {"actions": ["delete"], "before": {"name": "t"}, "after": None}}],
            "resource_changes": [
                {"address": "aws_sqs_queue.q", "type": "aws_sqs_queue", "change": {"actions": ["update"], "before": {"delay": 9, "arn": "arn:q", "id": "q", "password": "hunter2"}, "after": {"delay": 1, "arn": "arn:q", "id": "q", "password": "hunter2"}}},
                {"address": "aws_lambda_function.f", "type": "aws_lambda_function", "change": {"actions": ["update"], "before": {"modified": 2, "memory": 1}, "after": {"memory": 2}, "after_unknown": {"version": True}}},
                {"address": "aws_sns_topic.t", "type": "aws_sns_topic", "change": {"actions": ["create"], "before": None, "after": {"name": "t"}}},
                {"address": "random_password.p", "type": "random_password", "change": {"actions": ["delete"], "before": {"id": "none", "result": "hunter2"}, "after": None}},
                {"address": "aws_vpc.v", "type": "aws_vpc", "change": {"actions": ["no-op"], "before": {}, "after": {}}}]})
        self.assertNotIn("hunter2", json.dumps(kept))
        self.assertEqual({c["address"]: (c["attributes"], c["outside"]) for c in kept["changes"]}, {
            "aws_sqs_queue.q": (["delay"], True), "aws_lambda_function.f": (["memory", "modified"], True),
            "aws_sns_topic.t": ([], True), "random_password.p": ([], False)})
        self.assertEqual((kept["changes"][0]["arn"], "id" in kept["changes"][3]), ("arn:q", False))

    def test_leaves_out_what_only_follows_from_a_change(self):
        """A Cloudflare Pages project works out half of its settings again with every change."""
        kept = self.keep({"resource_changes": [{"address": "cloudflare_pages_project.p", "type": "cloudflare_pages_project", "change": {
            "actions": ["update"],
            "before": {"build_config": {"root_dir": "", "tag": None}, "source": {"config": [{"owner": "acme"}]}, "latest_deployment": {"id": "x"}, "domains": ["a"], "deployment_configs": {"production": {"env_vars": {"A": 1}}}},
            "after": {"build_config": {"root_dir": ""}, "source": {"config": [{"owner": "acme"}]}, "domains": ["a", "b"], "deployment_configs": {"production": {"env_vars": {"A": 2}}}},
            "after_unknown": {"build_config": {"tag": True}, "source": {"config": [{"owner_id": True}]}, "latest_deployment": True, "domains": [False, False], "deployment_configs": {"production": {"env_vars": {"A": False}}}}}}]})
        self.assertEqual(kept["changes"][0]["attributes"], ["deployment_configs", "domains"])

    def test_a_plan_with_nothing(self):
        self.assertEqual(self.keep({"format_version": "1.2"}), {"stack": "envs/dev", "outcome": "planned", "changes": []})


if __name__ == "__main__":
    unittest.main()
