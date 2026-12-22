"""What the sandbox cleanup deletes, keeps and says.

Runs the real script out of sandbox-cleanup.yml against stand-ins for AWS,
aws-nuke and GitHub. Everything it must never get wrong is here: no deletion
without a warning, nothing that is kept, younger or not ours, and nothing at
all on a night it couldn't read an account in full. Needs PyYAML only:

    python3 -m unittest tests.test_sandbox_cleanup -v
"""
import datetime as dt
import json
import os
import pathlib
import tempfile
import unittest
import urllib.error

import yaml

WORKFLOW = pathlib.Path(__file__).parent.parent / ".github" / "workflows" / "sandbox-cleanup.yml"
REGION = "us-west-2"
START = dt.date(2026, 3, 1)


def source():
    steps = yaml.safe_load(WORKFLOW.read_text())["jobs"]["cleanup"]["steps"]
    run = next(s["run"] for s in steps if s.get("name") == "Clean up")
    return run.split("<<'PY'\n", 1)[1].rsplit("PY\n", 1)[0]


SCRIPT = compile(source(), str(WORKFLOW), "exec")


def item(kind, name, region=REGION, **props):
    line = {"type": kind, "owner": region, "state": "new", "state_code": 0, "msg": "would remove"}
    if name:
        line["name"] = name
    return line | {f"prop:{k}": v for k, v in props.items()}


class World:
    """One sandbox account, the record in the bucket and the infra repo."""

    def __init__(self, days=14, active=True, login="ana"):
        self.items = []          # what aws-nuke lists
        self.unlisted = {}       # {region: types it can't list}
        self.broken = set()      # regions it can't scan
        self.stubborn = set()    # names AWS refuses to delete
        self.surprise = None     # what the dry run would also delete
        self.tags, self.stacks, self.vpcs, self.attached, self.managed = {}, {}, {}, {}, set()
        self.record, self.saves = None, []
        self.deleted, self.nuked = [], []
        self.issues, self.comments, self.github_down = {}, [], False
        self.config = {
            "sandbox": {
                "accounts": {"sandbox-ana": {"name": "acme-sandbox-ana", "owner": "ana@acme.example", "active": active,
                                             "budget": {"name": "aws-sandbox-ana-budget", "limit_usd": 100}, "delete_after_days": days}},
                "cleanup": {"role": "aws-sandbox-cleanup-role", "mgmt_role": "aws-mgmt-sandbox-cleanup-role", "state_prefix": "sandbox-cleanup/",
                            "warn_days": 3, "keep_max_days": 90, "keep_tag": "jumpstart:keep-until"}},
            "primary_region": REGION, "allowed_regions": [REGION], "state_bucket_format": "aws-mgmt-tfstate-%s-s3",
            "people": {"ana@acme.example": {"github": login}},
        }

    # ---- stand-ins
    def nuke(self, creds, account, region, others, name, filters=None, delete=False):
        self.nuked.append((region, name))
        assert "111111111111" in others and account not in others
        if region in self.broken:
            raise self.m["Problem"](f"aws-nuke couldn't scan {region}")
        out = {}
        for i in [i for i in self.items if i["owner"] == region]:
            if filters is not None:
                if i["type"] not in filters:
                    continue
                (f,), prop = filters[i["type"]], filters[i["type"]][0].get("property")
                value = i.get(f"prop:{prop}") if prop else i.get("name")
                due = value in f["values"] or value == self.surprise
                i = i | {"state": "new" if due else "filtered"}
                if due and delete:
                    if value in self.stubborn:
                        i = i | {"state": "failed", "reason": "DependencyViolation: in use"}
                    else:
                        i = i | {"state": "finished"}
                        self.deleted.append(value)
            out.setdefault(self.m["ident"](i), []).append(i)
        if delete:
            self.items = [i for i in self.items if (i.get("name") or i.get("prop:ARN")) not in self.deleted]
        return out, set(self.unlisted.get(region, ()))

    def aws(self, creds, *args, region=REGION):
        call = args[:2]
        if call == ("s3api", "get-object"):
            if self.record is None:
                raise self.m["Problem"]("aws s3api get-object: An error occurred (NoSuchKey)")
            pathlib.Path(args[-1]).write_text(self.record)
        elif call == ("s3api", "put-object"):
            self.record = pathlib.Path(args[args.index("--body") + 1]).read_text()
            self.saves.append((len(self.deleted), self.record))
        elif call == ("organizations", "list-accounts"):
            return {"Accounts": [{"Name": "acme-mgmt", "Id": "111111111111", "Status": "ACTIVE"},
                                 {"Name": "acme-sandbox-ana", "Id": "222222222222", "Status": "ACTIVE"}]}
        elif call == ("budgets", "describe-budget"):
            return {"Budget": {"CalculatedSpend": {"ActualSpend": {"Amount": "12.345"}}}}
        else:
            raise AssertionError(f"unexpected call {call}")
        return {}

    def github(self, method, route, body=None):
        if self.github_down:
            raise urllib.error.URLError("down")
        if route == "labels":
            return {}
        if route.endswith("/comments"):
            self.comments.append(body["body"])
            return {}
        if route == "issues":
            number = len(self.issues) + 1
            self.issues[number] = {"number": number, "state": "open", **body}
            return self.issues[number]
        issue = self.issues[int(route.split("/")[1])]
        issue.update(body or {})
        return issue

    # ---- a night
    def night(self, day):
        """Runs the cleanup `day` days after the start. Returns its report."""
        with tempfile.TemporaryDirectory() as work:
            pathlib.Path(work, "config.json").write_text(json.dumps(self.config))
            os.environ.update({"WORK": work, "MGMT_ACCOUNT_ID": "111111111111", "REPO": "acme/infra", "SHA": "abc", "RUN_ID": "7",
                               "RUN_URL": "https://github.com/acme/infra/actions/runs/7/attempts/1", "GH_TOKEN": "x",
                               "GITHUB_STEP_SUMMARY": os.devnull})
            self.m = m = {"__name__": "sandbox_cleanup"}
            exec(SCRIPT, m)
            m.update(today=START + dt.timedelta(days=day), nuke=self.nuke, aws=self.aws, github=self.github, sign_in=lambda account, role: {},
                     networks=lambda creds, region: (self.vpcs, self.attached, self.managed),
                     tagged=lambda creds, region, key: self.tags, stack_members=lambda creds, region: self.stacks)
            m["print"] = lambda *a, **k: None
            try:
                m["main"]()
            except SystemExit as e:
                self.code = e.code
            return json.loads(pathlib.Path(work, "sandbox.json").read_text())["accounts"][0]


class Cleanup(unittest.TestCase):
    def test_warns_then_deletes(self):
        w = World()
        w.items = [item("SQSQueue", "q")]
        report = w.night(0)
        self.assertEqual((report["items"][0]["delete_on"], report["spent_usd"], report["total"]), ("2026-03-15", 12.35, 1))
        w.night(10)
        self.assertEqual(w.issues, {})
        w.night(11)
        self.assertIn("| 2026-03-15 | SQSQueue | `q` |", w.issues[1]["body"])
        self.assertTrue(w.issues[1]["body"].startswith("@ana, "))
        self.assertEqual((w.issues[1]["assignees"], w.issues[1]["labels"]), (["ana"], ["sandbox-cleanup"]))
        w.night(13)
        self.assertEqual((w.deleted, w.comments), ([], []))
        report = w.night(14)
        self.assertEqual((w.deleted, w.code), (["q"], 0))
        self.assertEqual(report["deleted"], [{"type": "SQSQueue", "name": "q", "region": REGION, "on": "2026-03-15"}])
        w.night(15)
        self.assertEqual(w.issues[1]["state"], "closed")
        self.assertEqual(w.night(60)["deleted"], [])

    def test_never_deletes_unwarned(self):
        # Nights missed, or the days cut from 60 to 1: the warning still comes first.
        w = World(days=60)
        w.items = [item("SQSQueue", "q")]
        w.night(0)
        w.config["sandbox"]["accounts"]["sandbox-ana"]["delete_after_days"] = 1
        self.assertEqual(w.night(30)["items"][0]["delete_on"], "2026-04-03")
        w.night(32)
        self.assertEqual(w.deleted, [])
        w.night(33)
        self.assertEqual(w.deleted, ["q"])

    def test_no_issue_no_deletion(self):
        w = World()
        w.items = [item("SQSQueue", "q")]
        w.night(0)
        w.github_down = True
        report = w.night(20)
        self.assertIn("warning issue couldn't be written", report["error"])
        w.night(40)
        self.assertEqual((w.deleted, w.code), ([], 1))
        w.github_down = False
        w.night(41)
        self.assertEqual(w.deleted, [])
        w.night(44)
        self.assertEqual(w.deleted, ["q"])

    def test_more_joins_the_same_issue(self):
        w = World()
        w.items = [item("SQSQueue", "a")]
        w.night(0)
        w.items.append(item("SQSQueue", "b"))
        w.night(1)
        w.night(11)
        w.night(12)
        self.assertEqual((len(w.issues), len(w.comments)), (1, 1))
        self.assertIn("@ana 1 more to be deleted, the first on 2026-03-16", w.comments[0])

    def test_never(self):
        w = World(days=None)
        w.items = [item("SQSQueue", "q")]
        w.night(0)
        self.assertIsNone(w.night(400)["items"][0]["delete_on"])
        self.assertEqual((w.deleted, w.issues), ([], {}))

    def test_leaver_is_cleaned_without_a_mention(self):
        w = World(active=False)
        w.items = [item("SQSQueue", "q")]
        w.night(0)
        w.night(11)
        self.assertTrue(w.issues[1]["body"].startswith("These "))
        self.assertNotIn("assignees", w.issues[1])
        w.night(14)
        self.assertEqual(w.deleted, ["q"])

    def test_keep_tag(self):
        w = World()
        w.items = [
            item("S3Bucket", "s3://kept") | {"prop:tag:jumpstart:keep-until": "2026-04-30"},
            item("SQSQueue", "https://sqs.us-west-2.amazonaws.com/222222222222/q"),
            item("S3Bucket", "s3://too-far"), item("S3Bucket", "s3://not-a-date"),
        ]
        w.items[2]["prop:tag:jumpstart:keep-until"] = "2030-01-01"
        w.items[3]["prop:tag:jumpstart:keep-until"] = "forever"
        w.tags = {"arn:aws:sqs:us-west-2:222222222222:q": "2026-04-30"}  # aws-nuke doesn't show a queue's tags
        report = w.night(0)
        self.assertEqual(len(report["notes"]), 2)
        self.assertEqual({i["name"]: i["keep_until"] for i in report["items"]}["s3://kept"], "2026-04-30")
        w.night(11)
        w.night(14)
        self.assertEqual(sorted(w.deleted), ["s3://not-a-date", "s3://too-far"])
        w.night(58)  # 28 April: it warns three days before they go
        w.night(60)
        self.assertEqual(len(w.deleted), 2)
        w.night(61)
        self.assertEqual(len(w.deleted), 4)

    def test_what_a_kept_resource_names_is_kept(self):
        w = World()
        w.items = [item("LambdaFunction", "fn", Role="fn-role") | {"prop:tag:jumpstart:keep-until": "2026-04-30"},
                   item("IAMRole", "fn-role", "global"), item("IAMRole", "other-role", "global"),
                   item("IAMRolePolicy", "fn-role -> inline", "global")]
        for day in (0, 11, 14):
            w.night(day)
        self.assertEqual(w.deleted, ["other-role"])

    def test_never_touches_what_is_not_theirs(self):
        w = World()
        w.items = [
            item("IAMRole", "aws-sandbox-cleanup-role", "global"), item("IAMRole", "OrganizationAccountAccessRole", "global"),
            item("IAMRolePolicyAttachment", "AWSReservedSSO_aws-sandbox-dev-ps_1 -> PowerUserAccess", "global"),
            item("IAMPolicy", "arn:aws:iam::222222222222:policy/aws-org-workload-boundary-policy", "global"),
            item("IAMOpenIDConnectProvider", "arn:aws:iam::222222222222:oidc-provider/token.actions.githubusercontent.com", "global"),
            item("CloudFormationStack", "StackSet-aws-sandbox-cleanup-stackset-1"), item("IAMRole", "made-by-the-stackset", "global"),
            item("EC2VPC", "vpc-1", IsDefault="true"), item("EC2Subnet", "subnet-1", DefaultVPC="true"),
            item("RDSDBParameterGroup", "default.postgres17"), item("AthenaWorkGroup", "primary"), item("SSMDocument", None),
            item("EC2NetworkInterface", "eni-aws"), item("KMSKey", "aws-managed") | {"state": "filtered"},
        ]
        w.stacks, w.managed = {"made-by-the-stackset": "StackSet-aws-sandbox-cleanup-stackset-1"}, {"eni-aws"}
        for day in (0, 11, 14, 30):
            self.assertEqual(w.night(day)["total"], 0)
        self.assertEqual((w.deleted, w.issues, w.code), ([], {}, 0))

    def test_a_stack_goes_as_one(self):
        w = World()
        w.items = [item("CloudFormationStack", "app"), item("S3Bucket", "s3://app-bucket")]
        w.stacks = {"app-bucket": "app", "app-role": "app"}
        w.night(0)
        w.items.append(item("IAMRole", "app-role", "global"))  # an update on day 5
        self.assertEqual([(i["name"], i["delete_on"]) for i in w.night(5)["items"]], [("app", "2026-03-20")])
        w.night(16)
        w.night(19)
        self.assertEqual(w.deleted, ["app"])  # CloudFormation deletes the rest

    def test_a_vpc_stays_while_something_newer_uses_it(self):
        w = World()
        w.items = [item("EC2VPC", "vpc-1"), item("EC2NATGateway", "nat-1"), item("EC2InternetGatewayAttachment", "igw-1 -> vpc-1"),
                   item("EC2InternetGateway", "igw-1"), item("EC2Instance", "i-old"), item("EC2Volume", "vol-old")]
        w.vpcs = {"vpc-1": "vpc-1", "nat-1": "vpc-1", "igw-1": "vpc-1", "i-old": "vpc-1", "i-new": "vpc-1"}
        w.attached = {"vol-old": "i-old"}
        w.night(0)
        w.items.append(item("EC2Instance", "i-new"))
        self.assertEqual({i["name"]: i["delete_on"] for i in w.night(10)["items"]},
                         {"i-old": "2026-03-15", "vpc-1": "2026-03-25", "i-new": "2026-03-25"})
        w.night(11)
        w.night(14)
        self.assertEqual(sorted(w.deleted), ["i-old", "vol-old"])
        w.night(21)
        w.night(24)
        self.assertEqual(len(w.deleted), 7)

    def test_same_name_made_again_starts_over(self):
        w = World()
        w.items = [item("S3Bucket", "s3://b", CreationDate="2026-01-01T00:00:00Z")]
        self.assertEqual(w.night(0)["items"][0]["delete_on"], "2026-03-15")  # its age counts from the first night
        w.items = [item("S3Bucket", "s3://b", CreationDate="2026-03-10T00:00:00Z")]
        self.assertEqual(w.night(11)["items"][0]["delete_on"], "2026-03-24")

    def test_unreadable_region_deletes_nothing(self):
        w = World()
        w.items = [item("SQSQueue", "q"), item("IAMRole", "r", "global")]
        w.night(0)
        w.night(11)
        w.broken = {"global"}
        report = w.night(14)
        self.assertEqual((w.deleted, w.code, report["unreadable"]), ([], 1, 1))
        w.broken, w.unlisted = set(), {REGION: {"CloudFormationStack"}}
        w.night(15)
        self.assertEqual(w.deleted, [])
        w.unlisted = {}
        w.night(16)
        self.assertEqual(sorted(w.deleted), ["q", "r"])

    def test_unlisted_type_keeps_its_clock(self):
        w = World()
        w.items = [item("SQSQueue", "q")]
        w.night(0)
        items, w.items, w.unlisted = w.items, [], {REGION: {"SQSQueue"}}
        self.assertEqual(w.night(5)["unreadable"], 1)
        w.items, w.unlisted = items, {}
        self.assertEqual(w.night(6)["items"][0]["first_seen"], "2026-03-01")

    def test_dry_run_must_match(self):
        w = World()
        w.items = [item("SQSQueue", "old")]
        w.night(0)
        w.items.append(item("SQSQueue", "new"))
        w.night(11)
        w.surprise = "new"
        self.assertIn("aren't due", w.night(14)["error"])
        self.assertEqual((w.deleted, w.nuked[-1]), ([], (REGION, "plan")))

    def test_nameless_types_go_by_arn(self):
        w = World()
        w.items = [item("AWSBackupPlan", None, ARN="arn:1")]
        w.night(0)
        w.night(11)
        w.items.append(item("AWSBackupPlan", None, ARN="arn:2"))
        w.night(14)
        self.assertEqual(w.deleted, ["arn:1"])

    def test_what_will_not_go_is_reported(self):
        w = World()
        w.items, w.stubborn = [item("SQSQueue", "q")], {"q"}
        for day in (0, 11, 14):
            w.night(day)
        report = w.night(15)
        self.assertEqual(report["failed"], [{"type": "SQSQueue", "name": "q", "region": REGION, "nights": 2, "reason": "DependencyViolation: in use"}])
        self.assertEqual(report["deleted"], [])

    def test_record_is_written_before_deleting(self):
        # A run cancelled while deleting still knows what it warned about.
        w = World()
        w.items = [item("SQSQueue", "q")]
        w.night(0)
        w.night(11)
        w.saves.clear()
        w.night(14)
        self.assertEqual([n for n, _ in w.saves], [0, 1])
        self.assertIn("warned", w.saves[0][1])

    def test_lost_record_starts_over(self):
        w = World()
        w.items = [item("SQSQueue", "q")]
        w.night(0)
        w.night(11)
        w.record = None
        w.night(14)
        self.assertEqual(w.deleted, [])

    def test_names_are_not_markup(self):
        w = World()
        w.items = [item("SQSQueue", "a`|\n@everyone [x](https://evil.example)")]
        w.night(0)
        w.night(11)
        self.assertIn("| `a   @everyone [x](https://evil.example)` |", w.issues[1]["body"])


if __name__ == "__main__":
    unittest.main()
