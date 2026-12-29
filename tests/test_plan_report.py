"""What the report on a pull request says, leaves out and marks.

Runs the real scripts out of terraform-plan.yml against made-up plans, and once
against Terraform's own. Needs PyYAML, jq and terraform:

    python3 -m unittest tests.test_plan_report -v
"""
import json
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest
import unittest.mock

import yaml

WORKFLOW = pathlib.Path(__file__).parent.parent / ".github" / "workflows" / "terraform-plan.yml"
ADMIN = "arn:aws:iam::aws:policy/AdministratorAccess"
STACK = "foundation/access"


def step(job, name):
    steps = yaml.safe_load(WORKFLOW.read_text())["jobs"][job]["steps"]
    return next(s["run"] for s in steps if s.get("name") == name)


def script(job, name):
    module = {"__name__": name}
    exec(compile(step(job, name).split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0], name, "exec"), module)
    return module


READ, WRITE = script("plan", "Read what changes"), script("report", "Comment on the pull request")


def plan(live, code, later=None, secret=None, **more):
    """The plan that makes what is live match the code. Both are {address: values}.
    later: values only known after the apply. secret: sensitive ones. Both as a
    list of settings, or as Terraform's own map for ones deeper down."""
    changes = []
    for address in sorted({*live, *code}):
        old, new = live.get(address), code.get(address)
        kind, key = re.search(r'(\w+)\.\w+(?:\["(.*)"\])?$', address).groups()
        unknown, hidden = (x if isinstance(x, dict) else dict.fromkeys(x, True) for x in ((later or {}).get(address, ()), (secret or {}).get(address, ())))
        actions = ["create"] if old is None else ["delete"] if new is None else ["no-op"] if old == new and not unknown else ["update"]
        module = re.match(r'(module\..*)\.\w+\.\w+(\[".*"\])?$', address)
        changes.append({"address": address, "mode": "managed", "type": kind, **({"index": key} if key else {}), **({"module_address": module[1]} if module else {}),
                        "change": {"actions": actions, "before": old, "after": new, "after_unknown": unknown, "before_sensitive": hidden, "after_sensitive": hidden}})
    return {"resource_changes": changes, **more}


def report(live, code, base=None, config="", stack=STACK, **more):
    """What the comment says about one stack. base: what the base branch's code has."""
    return write([read(live, code, base, config, stack, **more)])


def read(live, code, base=None, config="", stack=STACK, **more):
    with tempfile.NamedTemporaryFile("w", suffix=".yaml") as f:
        f.write(config)
        f.flush()
        return json.loads(json.dumps(READ["describe"](stack, f.name, plan(live, code, **more), plan(live, base) if base is not None else None)))


def write(stacks, wanted=None):
    os.environ.update(TITLE="What this pull request changes", FOOTER="_Commit abc1234._")
    return WRITE["comment"](stacks, wanted or [s["stack"] for s in stacks])


def role(name, *subjects, principal=None, **more):
    trust = {"Effect": "Allow", "Action": "sts:AssumeRoleWithWebIdentity", "Principal": {"Federated": "arn:aws:iam::111111111111:oidc-provider/token.actions.githubusercontent.com"},
             "Condition": {"StringLike": {"token.actions.githubusercontent.com:sub": list(subjects)}, "StringEquals": {"token.actions.githubusercontent.com:aud": "sts.amazonaws.com"}}}
    if principal:
        trust = {"Effect": "Allow", "Action": "sts:AssumeRole", "Principal": principal}
    return {"name": name, "assume_role_policy": json.dumps({"Statement": [trust]}), **more}


def ruleset(*rules, repos=("app",), target="branch", refs=("~DEFAULT_BRANCH",), bypass=(), **more):
    return {"name": "rules", "target": target, "enforcement": "active", "conditions": [{"ref_name": [{"include": list(refs)}], "repository_name": [{"include": list(repos)}]}],
            "rules": [{**dict.fromkeys(rules, True), **more}], "bypass_actors": [{"actor_type": "Integration", "actor_id": x} for x in bypass]}


def allow(*actions, on="*", **more):
    return json.dumps({"Statement": [{"Effect": "Allow", "Action": list(actions), "Resource": on, **more}]})


class Access(unittest.TestCase):
    maxDiff = None

    def test_people(self):
        """A grant shows who gets what until when, by email, and an admin group is marked."""
        member = lambda who: {"group_id": "g-1", "member_id": who}
        text = report(
            {'aws_identitystore_group_membership.this["aws-dev-readonly/ana@acme.example"]': member("u-1"), "github_membership.this": {"username": "ana-ruiz", "role": "member"}},
            {'aws_identitystore_group_membership.this["aws-prod-admin/kim@acme.example"]': member("u-2"), "github_membership.this": {"username": "ana-ruiz", "role": "admin"}},
            config='people:\n  - { email: Ana@acme.example, given_name: Ana, github: ana-ruiz, teams: [engineers] }\n'
                   'grants:\n  - { person: kim@acme.example, system: aws, scope: prod, role: admin, expires: "2099-01-01", ticket: OPS-1 }   # on call\n')
        self.assertIn("- ⚠️ `kim@acme.example` **gains** group `aws-prod-admin` until 2099-01-01\n", text)
        self.assertIn("- ⚠️ `ana@acme.example`\n  - **gains** owner of the GitHub organization (had member)\n  - **loses** group `aws-dev-readonly`\n", text)
        self.assertIn("**Access:** 2 gain access, 1 loses some.", text)
        self.assertNotIn("Settings behind it", text)

    def test_who_is_in_a_group(self):
        """A group that gains an account says who is in it."""
        code = {f'aws_identitystore_group_membership.this["aws-dev-readonly/{n}@acme.example"]': {"member_id": n} for n in "abcde"}
        text = report(code, code | {'aws_ssoadmin_account_assignment.this["aws-dev-readonly/dev"]': {"principal_type": "GROUP", "permission_set_arn": "arn:aws:sso:::permissionSet/ssoins-1/ps-1"}})
        self.assertIn("- Group `aws-dev-readonly` (`a@acme.example`, `b@acme.example`, `c@acme.example` and 2 more) **gains** AWS account `dev` as `ps-1`\n", text)

    def test_a_step_down_keeps_the_rest(self):
        repo = lambda role: {"github_team_repository.this": {"repository": "app", "team_id": "engineers", "permission": role}}
        self.assertIn("- GitHub team `engineers` **loses** admin on repo `app` (keeps write)\n", report(repo("admin"), repo("push")))
        self.assertIn("- GitHub team `engineers` **gains** write on repo `app` (had read)\n", report(repo("pull"), repo("push")))

    def test_workflows(self):
        """Who may use a role, from its trust policy, and which roles are full admins."""
        role_, admin = "aws_iam_role.apply", {"aws_iam_role_policy_attachment.apply": {"role": "apply", "policy_arn": ADMIN}}
        text = report({role_: role("apply", "repo:acme/infra:ref:refs/heads/main")} | admin, {role_: role("apply", "repo:acme/infra:environment:infra")} | admin)
        self.assertIn("- ⚠️ GitHub Actions in `acme/infra`, environment `infra` **gains** use of AWS role `apply` (full admin)\n", text)
        self.assertIn("- GitHub Actions in `acme/infra`, branch `main` **loses** use of AWS role `apply` (full admin)\n", text)

    def test_wide_trust_is_marked(self):
        for subject, said in {"repo:acme/*:ref:refs/heads/main": "GitHub Actions in `acme/*`, branch `main`", "repo:acme/app:*": "GitHub Actions in `acme/app`, any run"}.items():
            self.assertIn(f"- ⚠️ {said} **gains** use of AWS role `deploy`\n", report({}, {"aws_iam_role.deploy": role("deploy", subject)}))
        self.assertIn("- GitHub Actions in `acme/app`, environment `prod` **gains**", report({}, {"aws_iam_role.deploy": role("deploy", "repo:acme/app:environment:prod")}))
        self.assertIn("- ⚠️ **Anyone** **gains** use of AWS role `deploy`\n", report({}, {"aws_iam_role.deploy": role("deploy", principal={"AWS": "*"})}))

    def test_policies(self):
        """What a role may do, with rights that lead to more rights marked."""
        policy = lambda *a, **k: {"aws_iam_role_policy.p": {"role": "deploy", "policy": allow(*a, **k)}}
        self.assertIn("- AWS role `deploy` **gains** `s3:GetObject` on `arn:aws:s3:::acme-files/*`\n", report({}, policy("s3:GetObject", on="arn:aws:s3:::acme-files/*")))
        self.assertIn("- ⚠️ AWS role `deploy` **gains** `iam:PassRole` on everything\n", report(policy("s3:GetObject"), policy("s3:GetObject", "iam:PassRole")))
        self.assertIn("- ⚠️ AWS role `deploy` **gains** full admin rights\n", report({}, policy("*")))
        self.assertIn("- AWS role `deploy` **loses** `s3:PutObject` on everything\n", report(policy("s3:GetObject", "s3:PutObject"), policy("s3:GetObject")))

    def test_what_moves_is_no_change(self):
        """The same access from another resource is still the same access."""
        text = report({"aws_iam_role_policy.a": {"role": "deploy", "policy": allow("s3:GetObject", "s3:ListBucket")}},
                      {"aws_iam_role_policy.b": {"role": "deploy", "policy": allow("s3:ListBucket")}, "aws_iam_role_policy.c": {"role": "deploy", "policy": allow("s3:GetObject")}})
        self.assertNotIn("gains", text)
        self.assertNotIn("loses", text)

    def test_open_to_the_internet(self):
        rule = {"security_group_id": "sg-1", "cidr_ipv4": "0.0.0.0/0", "from_port": 22, "to_port": 22, "ip_protocol": "tcp"}
        text = report({"aws_db_instance.main": {"identifier": "main", "publicly_accessible": False}},
                      {"aws_db_instance.main": {"identifier": "main", "publicly_accessible": True}, "aws_vpc_security_group_ingress_rule.ssh": rule,
                       "aws_vpc_security_group_ingress_rule.vpn": rule | {"cidr_ipv4": "10.0.0.0/8"}})
        self.assertIn("- ⚠️ **Anyone on the internet**\n  - **gains** a public address for database `main`\n  - **gains** port 22 of security group `sg-1`\n", text)
        self.assertIn("- Any address in `10.0.0.0/8` **gains** port 22 of security group `sg-1`\n", text)
        self.assertTrue(text.startswith("### ⚠️ "))

    def test_names_new_resources(self):
        """An ID that doesn't exist yet reads as the name of what the code points it to."""
        attached = 'module.service["api"].aws_iam_role_policy_attachment.logs'
        written = {"root_module": {"module_calls": {"service": {"expressions": {"name": {}}, "module": {"resources": [
            {"address": "aws_iam_role.task"}, {"address": "aws_iam_role_policy_attachment.logs", "expressions": {"role": {"references": ["aws_iam_role.task.name", "aws_iam_role.task"]}}}]}}}}}
        code = {f'module.service["{n}"].aws_iam_role.task': role(f"{n}-task", principal={"Service": "ecs-tasks.amazonaws.com"}) for n in ("api", "web")}
        policy = {"policy_arn": "arn:aws:iam::aws:policy/CloudWatchLogsReadOnlyAccess", "role": None}
        self.assertIn("- AWS role `api-task` **gains** policy `CloudWatchLogsReadOnlyAccess`\n", report({}, code | {attached: policy}, later={attached: ["role"]}, configuration=written))
        self.assertIn("- AWS role `(known after apply)` **gains** policy", report({}, code | {attached: policy}, later={attached: ["role"]}))

    def test_policy_only_known_later(self):
        text = report({}, {"aws_iam_role_policy.p": {"role": "deploy"}}, later={"aws_iam_role_policy.p": ["policy"]})
        self.assertIn("- ⚠️ AWS role `deploy` **gains** rights this plan can't show yet: read them in the code\n", text)

    def test_says_what_it_cannot_read(self):
        text = report({}, {"github_team_members.this": {"team_slug": "ops", "members": ["not what the provider writes"]}})
        self.assertIn("something this report can't read: see its plan", text)


class Protections(unittest.TestCase):
    def test_rulesets(self):
        rules = {"github_organization_ruleset.this": ruleset("deletion", "non_fast_forward")}
        self.assertIn("- Added to the default branch of `app`: can't be deleted; no force pushes\n", report({}, rules))
        text = report(rules, {"github_organization_ruleset.this": ruleset("deletion", bypass=["42", "77"])}, config='github:\n  release_app_id: "77"\n')
        self.assertIn("- ⚠️ **Removed** from the default branch of `app`: no force pushes\n", text)
        self.assertIn("- ⚠️ GitHub apps `42`, `release` **gain** a way around the rules for the default branch of `app`\n", text)
        self.assertIn("**Protections:** **removed in 1**.", text)

    def test_what_github_hides_is_no_gain(self):
        """A read-only app isn't shown who may bypass a ruleset, so its plan always adds them."""
        name, full, shown = "github_repository_ruleset.tags", ruleset("deletion", bypass=["42"], repository="app"), ruleset("deletion", repository="app")
        drift = lambda was: {"resource_drift": [{"address": name, "type": "github_repository_ruleset", "change": {"actions": ["update"], "before": was, "after": shown}}]}
        code = lambda v, **more: write([READ["describe"](STACK, "", plan({name: shown}, {name: v}, **more))])
        self.assertIn("No changes in `foundation/access`", code(full, **drift(full)))
        # A new one still shows, and only that one.
        both = code(full | {"bypass_actors": [*full["bypass_actors"], {"actor_type": "Integration", "actor_id": "77"}]}, **drift(full))
        self.assertIn("GitHub app `77` **gains** a way around the rules", both)
        self.assertNotIn("`42`", both)
        # So does one that goes, and one the last apply didn't see.
        self.assertIn("GitHub app `42` **loses** a way around the rules", code(ruleset("deletion", "update", repository="app"), **drift(full)))
        self.assertIn("GitHub app `42` **gains** a way around the rules", code(full))

    def test_same_rules_share_a_line(self):
        text = report({}, {f'github_repository_ruleset.this["{r}"]': ruleset("deletion", repos=[r]) for r in ("api", "app")})
        self.assertIn("- Added to the default branch of `api`, `app`: can't be deleted\n", text)

    def test_turned_off(self):
        """Switching a ruleset or a trail off counts as removing it."""
        rules, trail = ruleset("deletion"), {"name": "org", "enable_logging": True}
        text = report({"github_organization_ruleset.r": rules, "aws_cloudtrail.org": trail},
                      {"github_organization_ruleset.r": rules | {"enforcement": "disabled"}, "aws_cloudtrail.org": trail | {"enable_logging": False}})
        self.assertIn("- ⚠️ **Removed** from trail `org`: records every AWS call\n", text)
        self.assertIn("- ⚠️ **Removed** from the default branch of `app`: can't be deleted\n", text)

    def test_public_bucket(self):
        block = dict.fromkeys(("block_public_acls", "block_public_policy", "ignore_public_acls", "restrict_public_buckets"), True) | {"bucket": "acme-files"}
        live = {"aws_s3_bucket.files": {"bucket": "acme-files"}, "aws_s3_bucket_public_access_block.files": block}
        self.assertIn("- ⚠️ **Removed** from bucket `acme-files`: can't be made public\n", report(live, live | {"aws_s3_bucket_public_access_block.files": block | {"block_public_policy": False}}))
        # A bucket that is deleted has nothing left to protect.
        self.assertNotIn("**Protections**", report(live, {}))


    def test_who_may_open_or_join(self):
        """A company app without its sign-in, and a group people can add themselves to."""
        app = {"cloudflare_zero_trust_access_application.console": {"domain": "console.acme.example", "policies": []}}
        self.assertIn("- ⚠️ **Removed** from `console.acme.example`: opens only for those its Access policies let in\n", report(app, {}))
        text = report({}, {'googleworkspace_group_settings.this["aws-prod-admin"]': {"who_can_join": "ALL_IN_DOMAIN_CAN_JOIN"}})
        self.assertIn("- ⚠️ Everyone with a company Google account **gains** the right to join group `aws-prod-admin`\n", text)

    def test_organization_policies(self):
        deny = json.dumps({"Statement": [{"Effect": "Deny", "Action": "cloudtrail:StopLogging", "Resource": "*"}]})
        live = {"aws_organizations_organizational_unit.w": {"id": "ou-abcd-11111111", "name": "Workloads"},
                "aws_organizations_policy.guard": {"id": "p-12345678", "name": "guard", "content": deny},
                "aws_organizations_policy_attachment.guard": {"policy_id": "p-12345678", "target_id": "ou-abcd-11111111"}}
        self.assertIn("- Added to organization policy `guard`: blocks `cloudtrail:StopLogging` on everything\n", report({}, live))
        text = report(live, {k: v for k, v in live.items() if "attachment" not in k})
        self.assertIn("- ⚠️ **Removed** from AWS account or unit `Workloads`: held back by organization policy `guard`\n", text)


class Infrastructure(unittest.TestCase):
    def test_sizes_and_changes(self):
        service, task = {"name": "api", "desired_count": 2, "tags": {}}, {"family": "api", "cpu": "256", "memory": "512"}
        text = report({"aws_ecs_service.api": service}, {"aws_ecs_service.api": service | {"desired_count": 4, "tags": {"team": "web"}}, "aws_ecs_task_definition.api": task})
        self.assertIn("- `foundation/access`\n  - Added: ECS task definition `api` (cpu `256`, memory `512`)\n  - Changed: ECS service `api` (desired count `2` → `4`, tags)\n", text)
        self.assertTrue(text.startswith("### ✅ What this pull request changes\n\n**Access:** no changes. **Infrastructure:** 1 added, 1 changed.\n"))

    def test_deletions_come_first_and_by_name(self):
        live = {f'aws_sqs_queue.this["q{n}"]': {"name": f"q{n}"} for n in range(6)}
        text = report(live, {"aws_sns_topic.new": {"name": "alerts"}})
        self.assertIn("  - ⚠️ **Deleted:** 6 SQS queues `q0`, `q1`, `q2`, `q3`, `q4`, `q5`\n  - Added: SNS topic `alerts`\n", text)
        self.assertIn("**Infrastructure:** 1 added, **6 deleted**.", text)
        self.assertIn("`allow_destroy`", text)

    def test_counts_read_well(self):
        code = {f'{kind}.this["{n}"]': {"name": n} for kind in ("aws_sqs_queue", "aws_backup_selection_policy", "aws_route53_records") for n in "ab"}
        text = report({}, code)
        for said in ("2 SQS queues `a`, `b`\n", "2 backup selection policies `a`, `b`\n", "records (2) `a`, `b`\n"):
            self.assertIn(said, text)

    def test_replaced(self):
        made = plan({"aws_db_instance.main": {"identifier": "main", "storage_encrypted": False}}, {"aws_db_instance.main": {"identifier": "main", "storage_encrypted": True}})
        made["resource_changes"][0]["change"] |= {"actions": ["delete", "create"], "replace_paths": [["storage_encrypted"]]}
        self.assertIn("  - ⚠️ **Deleted and made again:** database instance `main` (because storage encrypted can't change in place)\n", write([READ["describe"](STACK, "", made)]))


class Comparing(unittest.TestCase):
    def test_leaves_out_what_the_base_already_changes(self):
        """What main has and nobody applied isn't this pull request's."""
        topic, queue = {"aws_sns_topic.alerts": {"name": "alerts"}}, {"aws_sqs_queue.jobs": {"name": "jobs"}}
        role_ = {"aws_iam_role.deploy": role("deploy", "repo:acme/app:environment:prod")}
        here, _, rest = report({}, topic | role_ | queue, base=topic | role_).partition("<details>")
        self.assertIn("**Access:** no changes. **Infrastructure:** 1 added.", here)
        self.assertIn("SQS queue `jobs`", here)
        self.assertNotIn("alerts", here)
        self.assertIn("SNS topic `alerts`", rest)
        self.assertIn("**gains** use of AWS role `deploy`", rest)
        self.assertNotIn("jobs", rest)

    def test_taking_back_what_the_base_adds(self):
        role_ = {"aws_iam_role.deploy": role("deploy", "repo:acme/app:*")}
        here = report({}, {}, base=role_).partition("<details>")[0]
        self.assertIn("- GitHub Actions in `acme/app`, any run **loses** use of AWS role `deploy`\n", here)

    def test_only_its_own_part_of_a_change(self):
        service = {"name": "api", "desired_count": 2, "cpu": 1}
        here = report({"aws_ecs_service.api": service}, {"aws_ecs_service.api": service | {"desired_count": 4, "cpu": 2}}, base={"aws_ecs_service.api": service | {"cpu": 2}}).partition("<details>")[0]
        self.assertIn("ECS service `api` (desired count `2` → `4`)", here)

    def test_says_when_there_is_no_base(self):
        change = {}, {"aws_sns_topic.alerts": {"name": "alerts"}}
        self.assertIn("Compared with what is live now, so `foundation/access` may include changes that were merged earlier.", report(*change))
        self.assertNotIn("Compared with", report(*change, base={}))

    def test_new_warnings_only(self):
        check = lambda *said: {"checks": [{"status": "fail", "instances": [{"problems": [{"message": m} for m in said]}]}]}
        head, base = plan({}, {}, **check("old", "a plan <b>\nfor @kim, not kim@acme.example")), plan({}, {}, **check("old"))
        text = write([READ["describe"](STACK, "", head, base)])
        self.assertIn("**New warnings**\n\n- a plan &lt;b> for @\u200bkim, not kim@acme.example\n", text)


class Comment(unittest.TestCase):
    def test_nothing_changes(self):
        quiet = [read({}, {}, stack=s) for s in ("foundation/logs", "foundation/security")]
        self.assertEqual(write(quiet), "### ✅ What this pull request changes\n\n**Access:** no changes. **Infrastructure:** no changes.\n\n"
                                       "No changes in `foundation/logs`, `foundation/security`.\n\n_Commit abc1234._\n")

    def test_names_the_stacks_left_out(self):
        with unittest.mock.patch.dict(os.environ, SKIPPED='["foundation/logs", "envs/dev"]'):
            text = write([read({}, {})])
        self.assertTrue(text.startswith("### ✅"))
        self.assertIn("Not planned, because this changes nothing they use: `foundation/logs`, `envs/dev`.\n", text)

    def test_updates_the_comments_an_earlier_push_made(self):
        with tempfile.TemporaryDirectory() as temp:
            temp = pathlib.Path(temp)
            (temp / "report").mkdir()
            (temp / "report/a.json").write_text(json.dumps(read({}, {})))
            bot, person = {"login": "github-actions[bot]"}, {"login": "ana"}
            (temp / "listed.json").write_text(json.dumps([
                {"id": 1, "user": bot, "body": "<!-- jumpstart-report:abc -->\nold"}, {"id": 2, "user": bot, "body": "<!-- jumpstart-plan:foundation/logs -->\nold"},
                {"id": 3, "user": person, "body": "<!-- jumpstart-plan:foundation/logs -->\nhers"}, {"id": 4, "user": bot, "body": f"<!-- jumpstart-plan:{STACK} -->\nnew"}]))
            (temp / "gh").write_text('#!/bin/bash\nif [ "$2" = -X ]; then echo "$3 $4" >> "$CALLS"; printf "%s\\n" "$6" >> "$CALLS"; else cat "$LISTED"; fi\n')
            (temp / "gh").chmod(0o755)
            subprocess.run(["bash", "-e", "-c", step("report", "Comment on the pull request")], check=True, capture_output=True, env={
                **os.environ, "PATH": f"{temp}:{os.environ['PATH']}", "RUNNER_TEMP": str(temp), "CALLS": str(temp / "calls"), "LISTED": str(temp / "listed.json"), "PR": "7", "KEY": "abc", "COMMIT": "abc1234",
                "STACKS": json.dumps([STACK]), "SKIPPED": '["foundation/logs", "envs/dev"]', "ONLY_ENVS": "", "REF": "", "GITHUB_STEP_SUMMARY": str(temp / "summary"),
                "GITHUB_RUN_ID": "1", "GITHUB_SERVER_URL": "https://github.com", "GITHUB_REPOSITORY": "acme/infra"})
            self.assertEqual((temp / "calls").read_text(), "PATCH repos/acme/infra/issues/comments/2\nbody=<!-- jumpstart-plan:foundation/logs -->\n### `foundation/logs`: not planned\n\n"
                             f"This pull request no longer changes anything it uses.\nPATCH repos/acme/infra/issues/comments/1\nbody=@{temp}/report.md\n")

    def test_a_missing_plan_is_said_first(self):
        text = write([read({}, {}), {"stack": "foundation/logs", "failed": True}, {"stack": "foundation/github", "unread": True}], [STACK, "foundation/logs", "foundation/github", "envs/dev"])
        self.assertTrue(text.startswith("### ❌ What this pull request changes\n\n❌ **No plan for `foundation/logs`, `envs/dev`**"))
        self.assertIn("⚠️ **This report can't read the plan for `foundation/github`.**", text)
        self.assertNotIn("**Access:**", write([], [STACK]))

    def test_secrets_stay_out(self):
        text = report({"aws_db_instance.main": {"identifier": "main", "password": "old-pw"}}, {"aws_db_instance.main": {"identifier": "main", "password": "new-pw"}},
                      secret={"aws_db_instance.main": ["password"]})
        self.assertNotIn("-pw", text)
        self.assertIn("  - Changed: database instance `main` (password: another secret value)\n", text)

    def test_names_the_secret_variables_that_change(self):
        """Terraform hides the whole map, so only the names tell what changes."""
        site = lambda **values: {"cloudflare_pages_project.api": {"name": "api", "deployment_configs": {"production": {"env_vars": {k: {"type": "secret_text", "value": v} for k, v in values.items()}}},
                                                                  "build_config": {"root_dir": "", "web_analytics_tag": None}, "source": {"type": "github", "config": {"owner": "acme"}}, "latest_deployment": {"id": "x"}}}
        hide = {"cloudflare_pages_project.api": {"deployment_configs": {"production": {"env_vars": True}}, "build_config": {"web_analytics_tag": True}}}
        later = {"cloudflare_pages_project.api": {"build_config": {"web_analytics_tag": True}, "source": {"config": {"owner_id": True}}, "latest_deployment": True}}
        live = site(OLD_KEY="hide-1", TOKEN="hide-2", SAME="hide-3")
        text = report(live, site(TOKEN="hide-4", SAME="hide-3", NEW_KEY="hide-5"), secret=hide, later=later)
        self.assertIn("  - Changed: Cloudflare Pages project `api` (production env vars: adds `NEW_KEY`, changes `TOKEN`, removes `OLD_KEY`)\n", text)
        self.assertNotIn("hide-", text)
        # Main changes one already, and this pull request another.
        head, base = (plan(live, site(OLD_KEY="hide-1", TOKEN="hide-4", SAME=same), secret=hide, later=later) for same in ("hide-6", "hide-3"))
        here = write([READ["describe"](STACK, "", head, base)]).partition("<details>")[0]
        self.assertIn("(production env vars: changes `SAME`)", here)
        self.assertNotIn("`TOKEN`", here)

    def test_names_cannot_write_markdown(self):
        text = report({}, {"aws_sqs_queue.x": {"name": "a`\n\n### Approved @kim <img src=x>"}})
        self.assertIn("SQS queue `a' ### Approved @kim <img src=x>`\n", text)

    def test_fits_in_a_comment(self):
        code = {f'aws_iam_role_policy.p["{n}"]': {"role": f"role-{n}-{'x' * 50}", "policy": allow(f"s3:Get{n}", on=[f"arn:aws:s3:::{n}-{i}-{'y' * 80}" for i in range(9)])} for n in range(400)}
        text = report({}, code)
        self.assertLess(len(text), 65536)
        self.assertIn("**and 360 more**", text)
        long = WRITE["comment"]([read({}, code)], [STACK], limit=5000)
        self.assertLess(len(long), 5200)
        self.assertTrue(long.endswith("**The rest doesn't fit in a comment.** Read the full plans.\n\n_Commit abc1234._\n"))


class FullPlan(unittest.TestCase):
    """The comment with one stack's whole plan."""

    def comment(self, text, deletes=()):
        with tempfile.TemporaryDirectory() as temp:
            temp = pathlib.Path(temp)
            (temp / "plan.txt").write_text(text)
            (temp / "deletes.txt").write_text("".join(f"{d}\n" for d in deletes))
            subprocess.run(["bash", "-e", "-c", step("plan", "Summary")], check=True, capture_output=True, cwd=WORKFLOW.parent, env={
                **os.environ, "STACK": STACK, "OUTCOME": "changes", "ADD": "0", "CHANGE": "1", "REPLACE": "0", "DESTROY": str(len(deletes)), "RUNNER_TEMP": str(temp),
                "GITHUB_STEP_SUMMARY": str(temp / "summary"), "GITHUB_RUN_ID": "1", "GITHUB_SERVER_URL": "https://github.com", "GITHUB_REPOSITORY": "acme/infra"})
            return (temp / "comment.md").read_text()

    def test_a_short_plan_is_whole(self):
        text = self.comment("  + one\n  + two\n", ["aws_sqs_queue.a"])
        self.assertIn("```\n  + one\n  + two\n```\n</details>\n\n_Commit", text)
        self.assertIn("- `aws_sqs_queue.a`\n", text)
        self.assertNotIn("too long", text)

    def test_a_long_plan_says_it_is_cut(self):
        text = self.comment("".join(f"  + line {n} é\n" for n in range(9000)), [f"aws_sqs_queue.{'q' * 60}{n}" for n in range(400)])
        self.assertLess(len(text), 65536)
        self.assertRegex(text, r"  \+ line \d+ é\n```\n</details>\n\n⚠️ \*\*The plan is too long for a comment")
        self.assertIn("- **and 350 more**, in the run below\n", text)


class Step(unittest.TestCase):
    """The step in the plan job, with a stand-in for Terraform that has the plans ready."""

    def setUp(self):
        self.root = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        (self.root / "bin").mkdir()
        (self.root / "bin" / "terraform").write_text('#!/bin/sh\ndir=${1#-chdir=}\ncase $2 in show) cat "$dir/plan.json" ;; plan) test -f "$dir/plan.json" ;; esac\n')
        (self.root / "bin" / "terraform").chmod(0o755)

    def folder(self, path, made):
        (self.root / path / "infra" / STACK).mkdir(parents=True, exist_ok=True)
        if made is not None:
            (self.root / path / "infra" / STACK / "plan.json").write_text(made if isinstance(made, str) else json.dumps(made))

    def run_step(self, outcome="changes", path=None, same=""):
        env = {**os.environ, "PATH": path or f"{self.root}/bin:{os.environ['PATH']}", "RUNNER_TEMP": str(self.root), "GITHUB_OUTPUT": str(self.root / "output"),
               "OUTCOME": outcome, "SAME": same, "CONFIG": "infra/jumpstart.yaml", "KEY": "abc", "STACK": STACK, "STACK_DIR": f"infra/{STACK}"}
        done = subprocess.run(["bash", "-e", "-c", step("plan", "Read what changes")], cwd=self.root, env=env, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual((self.root / "output").read_text(), "name=jumpstart-report-abc-foundation--access\n")
        return json.loads((self.root / "jumpstart-report-abc-foundation--access.json").read_text()), done.stdout

    def test_compares_with_the_base(self):
        topic = {"aws_sns_topic.alerts": {"name": "alerts"}}
        self.folder(".", plan({}, topic))
        self.assertFalse(self.run_step()[0]["compared"])
        (self.root / "output").unlink()
        self.folder(".jumpstart-base", plan({}, topic))
        found, _ = self.run_step()
        self.assertTrue(found["compared"])
        self.assertEqual((found["here"]["items"], len(found["main"]["items"])), ([], 1))

    def test_the_base_has_the_same_terraform(self):
        self.folder(".", plan({}, {"aws_sns_topic.alerts": {"name": "alerts"}}))
        found, _ = self.run_step(same="true")
        self.assertTrue(found["compared"])
        self.assertEqual((found["here"]["items"], len(found["main"]["items"])), ([], 1))

    def test_when_the_base_needs_a_plan_of_its_own(self):
        run = lambda *args: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args], cwd=self.root, check=True, capture_output=True, text=True).stdout.strip()
        (self.root / "infra").mkdir(exist_ok=True)
        code = self.root / "infra/main.tf"
        code.write_text('# See README.md.\nissuer = "token.actions.githubusercontent.com"\n')
        run("init", "-q", "-b", "main")
        run("add", "infra")
        run("commit", "-qm", "base")
        base = run("rev-parse", "HEAD")
        run("checkout", "-qb", "change")
        run("commit", "-qm", "change", "--allow-empty")
        run("checkout", "-q", "main")
        run("merge", "-q", "--no-ff", "-m", "merge", "change")
        (self.root / "bin").mkdir(exist_ok=True)
        # Answers as GitHub would, and filters as gh does.
        (self.root / "bin/gh").write_text('#!/bin/bash\n[[ "$2" == repos/acme/infra/compare/*...* ]] || exit 1\njq "$4" "$ANSWER"\n')
        (self.root / "bin/gh").chmod(0o755)
        same, plan_it = "same=true\n", f"commit={base}\n"
        docs = [{"filename": ".github/workflows/ci.yml"}, {"filename": "docs/a.md"}]
        for files, expected in ((docs, same), ([*docs, {"filename": "infra/main.tf"}], plan_it), (docs * 150, plan_it),
                                ([{"filename": "docs/b.md", "previous_filename": "infra/b.tf"}], plan_it), (None, plan_it)):
            with self.subTest(files=files and files[:3]):
                (self.root / "answer.json").write_text(json.dumps({"files": files}) if files else "")
                self.assertEqual(self.base_step(), expected)
        (self.root / "answer.json").write_text(json.dumps({"files": docs}))
        code.write_text('x = file("../docs/a.md")\n')
        self.assertEqual(self.base_step(), plan_it)

    def base_step(self):
        (self.root / "output").write_text("")
        env = {**os.environ, "PATH": f"{self.root}/bin:{os.environ['PATH']}", "GITHUB_OUTPUT": str(self.root / "output"),
               "GITHUB_REPOSITORY": "acme/infra", "INFRA_DIR": "infra", "ANSWER": str(self.root / "answer.json")}
        done = subprocess.run(["bash", "-e", "-c", step("plan", "Find the base branch's commit")], cwd=self.root, env=env, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        return (self.root / "output").read_text()

    def test_a_stack_the_base_does_not_have(self):
        self.folder(".", plan({}, {"aws_sns_topic.alerts": {"name": "alerts"}}))
        (self.root / ".jumpstart-base").mkdir()
        found, _ = self.run_step()
        self.assertTrue(found["compared"])
        self.assertEqual(len(found["here"]["items"]), 1)

    def test_a_base_that_does_not_plan(self):
        self.folder(".", plan({}, {"aws_sns_topic.alerts": {"name": "alerts"}}))
        self.folder(".jumpstart-base", None)
        found, said = self.run_step()
        self.assertFalse(found["compared"])
        self.assertIn("::warning title=Report::foundation/access doesn't plan on the base branch", said)

    def test_failed_and_unread(self):
        self.assertEqual(self.run_step("failed")[0], {"stack": STACK, "failed": True})
        (self.root / "output").unlink()
        self.folder(".", "not a plan")
        found, said = self.run_step()
        self.assertEqual(found, {"stack": STACK, "unread": True})
        self.assertIn("::warning title=Report::The report can't read the plan for foundation/access.", said)

    def test_a_plan_from_terraform(self):
        self.folder(".", None)
        folder = self.root / "infra" / STACK
        (folder / "main.tf").write_text('variable "hidden" {\n  default   = "hide-me"\n  sensitive = true\n}\nresource "terraform_data" "a" {\n  input = { size = "small", hidden = var.hidden }\n}\n'
                                        'check "old" {\n  assert {\n    condition     = terraform_data.a.input.size == "large"\n    error_message = "Too small."\n  }\n}\n')
        env = {**os.environ, "CHECKPOINT_DISABLE": "1"}
        for args in (["init"], ["plan", "-out=tfplan"]):
            subprocess.run(["terraform", f"-chdir={folder}", *args], check=True, env=env, capture_output=True)
        (self.root / ".jumpstart-base").mkdir()
        found, _ = self.run_step(path=os.environ["PATH"])
        self.assertEqual(found["here"]["items"], [["add", "terraform data", "`a`", "", False]])
        self.assertEqual(found["warnings"], ["Too small."])
        self.assertNotIn("hide-me", json.dumps(found))


if __name__ == "__main__":
    unittest.main()
