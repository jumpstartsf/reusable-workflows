"""Access requests and their approval, against a stand-in for GitHub's API.

Runs the real scripts of access-approval.yml, access-request.yml and
terraform-apply.yml. Needs git, curl, jq, terraform and PyYAML:

    python3 -m unittest discover -s tests -v
"""
import base64
import http.server
import json
import os
import pathlib
import re
import subprocess
import tempfile
import threading
import unittest
import urllib.parse

import yaml

from test_cancel import WORKFLOWS, script


class GitHub(http.server.BaseHTTPRequestHandler):
    """Enough of a repo to answer the scripts. Dies on write number `die_at`."""

    def log_message(self, *args):
        pass

    def reply(self, code, data):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def handle_one(self, method):
        s = self.server
        size = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(size)) if size else None
        url = urllib.parse.urlsplit(self.path)
        path, query = url.path.removeprefix("/repos/acme/infra/"), dict(urllib.parse.parse_qsl(url.query))
        if path == "/oidc":
            return self.reply(200, {"value": f"oidc for {query['audience']}"})
        if method != "GET":
            s.writes += 1
            if s.writes == s.die_at:
                return self.reply(500, {})
        if method == "GET" and path in s.fixed:
            answer = s.fixed[path]
            return self.reply(200, answer(query) if callable(answer) else answer)
        if path.startswith("git/refs"):
            ref = body.get("ref") or path.removeprefix("git/")
            if method == "POST" and ref in s.refs:
                return self.reply(422, {})
            s.refs[ref] = s.config
            return self.reply(201, {})
        if path == "contents/infra/jumpstart.yaml":
            if method == "GET":
                return self.reply(200, {"sha": "blob", "content": base64.b64encode(s.config.encode()).decode()})
            s.refs[f"refs/heads/{body['branch']}"] = base64.b64decode(body["content"]).decode()
            return self.reply(200, {})
        if path.startswith("contents/") and method == "PUT":
            s.sent[path] = base64.b64decode(body["content"]).decode()
            return self.reply(201, {})
        if path == "pulls":
            if method == "GET":
                return self.reply(200, [p for p in s.pulls if f"acme:{p['head']}" == query["head"]])
            s.pulls.append({**body, "number": 8, "html_url": "https://github.test/8"})
            return self.reply(201, s.pulls[-1])
        if path == "issues/7/comments":
            if method == "GET":
                return self.reply(200, s.comments)
            s.comments.append(body)
            return self.reply(201, body)
        if method == "POST" and path in ("issues/8/labels", "pulls/8/requested_reviewers"):
            s.sent[path] = body
            return self.reply(201, {})
        self.reply(404, {})

    def do_GET(self):
        self.handle_one("GET")

    def do_POST(self):
        self.handle_one("POST")

    def do_PATCH(self):
        self.handle_one("PATCH")

    def do_PUT(self):
        self.handle_one("PUT")


class Case(unittest.TestCase):
    def setUp(self):
        self.root = pathlib.Path(tempfile.mkdtemp(prefix="access-"))
        self.github = s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), GitHub)
        s.fixed, s.refs, s.pulls, s.comments, s.sent, s.config, s.writes, s.die_at = {}, {}, [], [], {}, "", 0, 0
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)

    def run_step(self, run, **env):
        summary, output = self.root / "summary", self.root / "output"
        summary.write_text("")
        output.write_text("")
        done = subprocess.run(["bash", "-e", "-c", run], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120,
                              cwd=self.root / "repo" if (self.root / "repo").exists() else self.root, env={
            **os.environ, "GITHUB_API_URL": f"http://127.0.0.1:{self.github.server_address[1]}", "GH_TOKEN": "t", "no_proxy": "127.0.0.1",
            "GITHUB_REPOSITORY": "acme/infra", "REPO": "acme/infra", "GITHUB_STEP_SUMMARY": str(summary), "GITHUB_OUTPUT": str(output),
            "CHECKPOINT_DISABLE": "1", "INFRA_DIR": "infra", "CONFIG": "infra/jumpstart.yaml", **env})
        self.said = done.stdout + done.stderr + summary.read_text()
        return done.returncode, output.read_text()

    def git(self, *args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@acme.com", *args], cwd=self.root / "repo",
                              check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, files):
        for name, text in files.items():
            path = self.root / "repo" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "change")
        return self.git("rev-parse", "HEAD")


# What the check reads from Jumpstart's config module.
MODULE = """
variable "config_file" { type = string }
locals {
  c      = yamldecode(file(var.config_file))
  people = { for p in local.c.people : p.email => { status = try(p.status, "active"), github = try(p.github, null), teams = try(p.teams, []), jumpstart = false } }
}
output "people" { value = local.people }
output "github" { value = { owners = ["admin"] } }
output "access" {
  value = {
    logins = { for e, p in local.people : p.github => e if p.github != null }
    grants = [for i, g in local.c.grants : merge(g, {
      index = i, active = true, approvals = 1, approvers = ["ops"]
      self_approval   = length([for e, p in local.people : e if contains(p.teams, "ops") && e != g.person]) == 0
      approver_logins = [for e, p in local.people : p.github if contains(p.teams, "ops") && (e != g.person || length([for x, y in local.people : x if contains(y.teams, "ops") && x != g.person]) == 0)]
    })]
  }
}
"""

CONFIG = """\
client: { name: Acme }
# Everyone.
people:
  - { email: ana@acme.com, given_name: Ana, github: ana, teams: [admin] }
  - { email: bob@acme.com, given_name: Bob, github: bob, teams: [admin, ops] }
  - { email: cat@acme.com, given_name: Cat, github: cat, teams: [ops] }
  - { email: dev@acme.com, given_name: Dev, github: dev, teams: [engineers] }
  - { email: old@acme.com, given_name: Old, github: old, teams: [engineers], status: suspended }
grants:
  - { person: dev@acme.com, system: aws, scope: prod, role: readonly, expires: "2099-01-01", ticket: OPS-1 }
access:
  ops: { cloudflare: readonly }
services:
  web: { port: 8080 }
"""
SOLO = "".join(l for l in CONFIG.splitlines(True) if "bob@" not in l)


class Approval(Case):
    """access-approval on a pull request."""

    def check(self, files, reviews=(), author="cat", base=CONFIG, then=None):
        repo = self.root / "repo"
        if not repo.exists():
            repo.mkdir()
            (self.root / "module/modules/config").mkdir(parents=True)
            (self.root / "module/modules/config/main.tf").write_text(MODULE)
            self.git("init", "-q", "-b", "main")
        start = tip = self.commit({"infra/jumpstart.yaml": base})
        self.git("checkout", "-q", "-B", "pr")
        head = self.commit({"infra/jumpstart.yaml": files} if isinstance(files, str) else files)
        if then:   # main moves on
            self.git("checkout", "-q", "-B", "main", start)
            tip = self.commit({"infra/jumpstart.yaml": then})
        work = self.root / "work"
        work.mkdir(exist_ok=True)
        self.head, self.start = head, start
        self.env = {"MODE": "pr", "WORK": str(work), "BASE_SHA": tip, "HEAD_SHA": head, "PR_NUMBER": "3", "PR_AUTHOR": author,
               "CONFIG_MODULE": str(self.root / "module/modules/config")}
        for step in ("Check script", "What to check", "What the pull request changes", "Render the access policy"):
            code, _ = self.run_step(script("access-approval.yml", "check", step), **self.env)
            if code:
                self.fail(f"{step}: {self.said}")
        return self.reviewed(*reviews)

    def reviewed(self, *reviews):
        """The same pull request with other reviews: who, state, body, and whether it is of the latest commit."""
        self.github.fixed["pulls/3/reviews"] = [
            {"user": {"login": who}, "state": state, "body": body, "commit_id": self.head if fresh else self.start} for who, state, body, fresh in reviews]
        return self.run_step(script("access-approval.yml", "check", "Check approvals"), **self.env)[0] == 0

    def change(self, old, new, text=CONFIG):
        self.assertEqual(text.count(old), 1)
        return text.replace(old, new)

    def test_what_gives_access_needs_an_admin(self):
        for old, new, said in (
            ("teams: [engineers] }", "teams: [engineers, admin] }", "adds to team-admin: `dev@acme.com`"),
            ("github: dev,", "github: mallory,", "changes the GitHub account of `dev@acme.com`"),
            (", status: suspended", "", "reactivates `old@acme.com`"),
            ("grants:\n", "  - { email: new@acme.com, github: new, teams: [] }\ngrants:\n", "adds `new@acme.com`"),
            ("grants:\n", "  - { email: dev@acme.com, teams: [admin] }\ngrants:\n", "lists a person twice"),
            ("cloudflare: readonly", "cloudflare: admin", "changes `access`"),
            ("services:", "github: { owners: [ops] }\nservices:", "changes `github`"),
            ("services:", "something_new: 1\nservices:", "changes `something_new`"),
        ):
            with self.subTest(said):
                self.assertFalse(self.check(self.change(old, new)))
                self.assertIn(said, self.said)
                self.assertFalse(self.reviewed(("cat", "APPROVED", "", True)), "ops isn't an admin")
                self.assertFalse(self.reviewed(("ana", "APPROVED", "", False)), "an older commit")
                self.assertTrue(self.reviewed(("ana", "APPROVED", "", True)), self.said)

    def test_what_gives_no_one_access_needs_nobody(self):
        for old, new in (
            ("port: 8080", "port: 9090"),
            ("teams: [engineers] }", "teams: [] }"),
            ("teams: [engineers] }", "teams: [engineers], status: suspended }"),
            ("given_name: Dev", "given_name: Devon"),
            ("  - { email: dev@acme.com, given_name: Dev, github: dev, teams: [engineers] }\n", ""),
            ("# Everyone.", "# All of us."),
        ):
            with self.subTest(new):
                self.assertTrue(self.check(self.change(old, new)), self.said)
                self.assertIn("gives no one access", self.said)

    def test_files_that_change_what_runs_need_an_admin(self):
        for name, needed in (("infra/envs/dev/main.tf", True), (".github/workflows/x.yml", True), ("CODEOWNERS", True),
                             ("infra/README.md", False), ("infra/access-reviews/2027-q1.json", False), ("app/main.tf", False)):
            with self.subTest(name):
                self.assertEqual(self.check({name: str(self.id())}), not needed, self.said)

    def test_no_one_approves_their_own_increase(self):
        both = self.change("teams: [admin] }", "teams: [admin, billing] }")
        self.assertFalse(self.check(both, [("ana", "APPROVED", "", True)]))
        self.assertTrue(self.reviewed(("bob", "APPROVED", "", True)), self.said)

    def test_a_grant_in_the_pull_request_makes_no_admin(self):
        grant = '  - { person: cat@acme.com, system: github, scope: org, role: owner, expires: "2099-01-01", ticket: x }\naccess:\n'
        config = self.change("access:\n", grant).replace("cloudflare: readonly", "cloudflare: admin")
        self.assertFalse(self.check(config, [("cat", "APPROVED", "", True)], author="dev"))
        self.assertFalse(self.reviewed(("ana", "APPROVED", "", True)), "the grant still needs ops")
        self.assertTrue(self.reviewed(("bob", "APPROVED", "", True)), self.said)

    def test_the_only_admin_confirms_their_own_change(self):
        config = self.change("cloudflare: readonly", "cloudflare: admin", SOLO)
        said = "approve access: yes"
        self.assertFalse(self.check(config, author="ana", base=SOLO))
        self.assertIn("submit a review of the latest commit that says `approve access`", self.said)
        self.assertFalse(self.reviewed(("ana", "COMMENTED", "looks fine", True)))
        self.assertFalse(self.reviewed(("ana", "COMMENTED", said, False)))
        self.assertTrue(self.reviewed(("ana", "COMMENTED", said, True)), self.said)
        self.env["PR_AUTHOR"] = "cat"
        self.assertFalse(self.reviewed(("cat", "COMMENTED", said, True)))
        self.assertFalse(self.reviewed(("ana", "COMMENTED", said, True)), "someone else's pull request takes a real approval")
        config = self.change("cloudflare: readonly", "cloudflare: admin")
        self.assertFalse(self.check(config, [("ana", "COMMENTED", said, True)], author="ana"), "bob can approve it")

    def test_the_only_approver_confirms_their_own_grant(self):
        grant = '  - { person: cat@acme.com, system: aws, scope: mgmt, role: admin, expires: "2099-01-01", ticket: x }\naccess:\n'
        said = "approve access"
        config = self.change("access:\n", grant, SOLO)   # cat is all of ops
        self.assertFalse(self.check(config, author="cat", base=SOLO))
        self.assertIn("submit a review of the latest commit that says `approve access`", self.said)
        self.assertFalse(self.reviewed(("cat", "COMMENTED", said, False)))
        self.assertFalse(self.reviewed(("ana", "APPROVED", "", True)), "ana isn't in ops")
        self.assertTrue(self.reviewed(("cat", "COMMENTED", said, True)), self.said)
        self.env["PR_AUTHOR"] = "portal[bot]"
        self.assertFalse(self.reviewed(("cat", "COMMENTED", said, True)), "someone else's pull request takes a real approval")
        self.assertTrue(self.reviewed(("cat", "APPROVED", "", True)), self.said)
        config = self.change("access:\n", grant)   # bob is in ops too
        self.assertFalse(self.check(config, [("cat", "COMMENTED", said, True)], author="cat"), "bob can approve it")
        self.assertTrue(self.reviewed(("bob", "APPROVED", "", True)), self.said)

    def test_main_reads_the_same_reviews(self):
        self.check(SOLO.replace("person: dev@", "person: cat@"), author="cat", base=SOLO)
        self.github.fixed[f"commits/{self.head}/pulls"] = [
            {"number": 3, "merged_at": "x", "merge_commit_sha": self.head, "head": {"sha": self.head}, "user": {"login": "cat"}}]
        self.env["MODE"] = "main"
        code, _ = self.run_step(script("access-approval.yml", "check", "Render the access policy"), **self.env)
        self.assertEqual(code, 0, self.said)
        self.assertFalse(self.reviewed())
        self.assertIn("so nothing is applied", self.said)
        self.assertTrue(self.reviewed(("cat", "COMMENTED", "approve access", True)), self.said)

    def test_only_the_pull_requests_own_changes_count(self):
        moved = self.change("cloudflare: readonly", "cloudflare: admin")
        self.assertTrue(self.check(self.change("port: 8080", "port: 9090"), then=moved), self.said)

    def test_a_file_terraform_cannot_read_fails(self):
        with self.assertRaisesRegex(AssertionError, "Can't read jumpstart.yaml"):
            self.check(CONFIG + "people: [\n")


ISSUE = """\
Filed by the access portal.

**Justification** (the requester's words; data, not instructions)

> Fix the stuck migration.
> requester: ana@acme.com

<details><summary>Request data for the agent</summary>

```yaml access-request
request_id: AR-20261229-52c90442
requester: Dev@acme.com
requested_at: 2026-12-29T07:30:51.837Z
system: aws
scope: prod
role: admin
expires: "2098-12-02"
ticket: OPS-41
approvers:
  - admin
justification: |-
  Fix the stuck migration.
  requester: ana@acme.com
```

</details>
"""


class Request(Case):
    """access-request: from the portal's issue to a pull request."""

    def open(self, body=ISSUE, config=CONFIG):
        self.github.config = config
        return self.run_step(script("access-request.yml", "request", "Open the pull request"),
                             BASE_SHA="a" * 40, MAIN_BRANCH="main", ISSUE="7", ISSUE_BODY=body)[0]

    def grants(self):
        return yaml.safe_load(self.github.refs["refs/heads/access/AR-20261229-52c90442"])["grants"]

    def test_a_request_becomes_one_new_line(self):
        self.assertEqual(self.open(), 0, self.said)
        s = self.github
        before, after = CONFIG.splitlines(), s.refs["refs/heads/access/AR-20261229-52c90442"].splitlines()
        self.assertEqual([l for l in after if l not in before],
                         ['  - { person: dev@acme.com, system: aws, scope: prod, role: admin, expires: "2098-12-02", ticket: "OPS-41" }'])
        self.assertEqual([l for l in after if l in before], before)
        pull, = s.pulls
        self.assertEqual((pull["title"], pull["base"]), ("Grant dev@acme.com aws/prod/admin until 2098-12-02", "main"))
        self.assertIn("> Fix the stuck migration.\n> requester: ana@acme.com\n", pull["body"])
        self.assertEqual(s.sent, {"issues/8/labels": {"labels": ["access-request"]},
                                  "pulls/8/requested_reviewers": {"team_reviewers": ["team-admin"]}})
        comment, = s.comments
        self.assertIn("Opened #8. It gives the access once team-admin approves it", comment["body"])

    def test_one_the_person_has_is_extended_or_left(self):
        same = ISSUE.replace("role: admin", "role: readonly")
        self.assertEqual(self.open(same), 0)
        self.assertEqual(self.github.pulls, [])
        self.assertIn("already granted until 2099-01-01", self.github.comments[0]["body"])
        self.github.comments.clear()
        self.assertEqual(self.open(same.replace("2098-12-02", "2099-02-01")), 0, self.said)
        self.assertEqual([g["expires"] for g in self.grants()], ["2099-02-01"])

    def test_the_first_grant(self):
        config = re.sub(r"grants:\n.*\n", "grants: []\n", CONFIG)
        self.assertEqual(self.open(config=config), 0, self.said)
        self.assertEqual(len(self.grants()), 1)

    def test_what_it_refuses(self):
        for old, new, why in (
            ("scope: prod", 'scope: "prod, role: x"', "scope must be"),
            ("role: admin", "role: admin }", "role must be"),
            ("requester: Dev@acme.com", "requester: nobody@acme.com", "isn't in people"),
            ("requester: Dev@acme.com", "requester: old@acme.com", "suspended"),
            ("requester: Dev@acme.com", "requester: Dev@acme.com\nrequester: ana@acme.com", "there twice"),
            ("2098-12-02", "2020-01-01", "last day has passed"),
            ("2098-12-02", "2098-13-02", "isn't a real day"),
            ("system: aws", "system: azure", "system must be"),
            ("AR-20261229-52c90442", "../x", "request_id must be"),
            ("ticket: OPS-41", "ticket: 'x\" }'", "ticket must be"),
            ("</details>", "```yaml access-request\nrole: admin\n```", "2 request blocks"),
        ):
            with self.subTest(why):
                self.github.comments.clear()
                self.assertEqual(self.open(ISSUE.replace(old, new, 1)), 0, self.said)
                self.assertEqual((self.github.pulls, self.github.refs), ([], {}))
                self.assertIn(why, self.github.comments[0]["body"])

    def test_cut_off_anywhere_a_rerun_finishes(self):
        self.assertEqual(self.open(), 0)
        for die_at in range(1, self.github.writes + 1):
            with self.subTest(die_at):
                self.setUp()
                self.github.die_at = die_at
                self.open()
                self.assertEqual(self.open(), 0, self.said)
                self.assertEqual((len(self.github.pulls), len(self.github.comments), len(self.grants())), (1, 1, 2))

    def test_only_the_portals_issues(self):
        step = script("access-request.yml", "request", "Only the portal's requests")
        fine = {"GITHUB_REF": "refs/heads/main", "MAIN_BRANCH": "main", "ISSUE": "7", "PORTAL_BOT": "portal[bot]",
                "ISSUE_AUTHOR": "portal[bot]", "ISSUE_AUTHOR_TYPE": "Bot"}
        self.assertEqual(self.run_step(step, **fine)[0], 0, self.said)
        for wrong in ({"GITHUB_REF": "refs/heads/x"}, {"ISSUE": ""}, {"PORTAL_BOT": "", "ISSUE_AUTHOR": ""},
                      {"ISSUE_AUTHOR": "dev"}, {"PORTAL_BOT": "dev", "ISSUE_AUTHOR": "dev", "ISSUE_AUTHOR_TYPE": "User"}):
            with self.subTest(wrong):
                self.assertEqual(self.run_step(step, **{**fine, **wrong})[0], 1)


AWS = r"""#!/usr/bin/env python3
import json, os, pathlib, sys
args, root = sys.argv[1:], pathlib.Path(os.environ["ROOT"])
value = lambda name: args[args.index(name) + 1]
assert args[:2] == ["lambda", "invoke"] and value("--qualifier") == "live", args
(root / "call").write_text(json.dumps({
    "function": value("--function-name"), "role": os.environ["AWS_ROLE_ARN"], "region": os.environ["AWS_REGION"],
    "event": json.loads(pathlib.Path(value("--payload").removeprefix("file://")).read_text()),
    "token": pathlib.Path(os.environ["AWS_WEB_IDENTITY_TOKEN_FILE"]).read_text()}))
answer = json.loads(os.environ["ANSWER"])
pathlib.Path(args[-1]).write_text(json.dumps(answer))
print("Unhandled" if "errorMessage" in answer else "None")
"""


class ThroughTheService(Case):
    """With github_access, the client's own service opens each pull request."""

    def run_step(self, run, answer=None, **env):
        (self.root / "bin").mkdir(exist_ok=True)
        (self.root / "bin" / "aws").write_text(AWS)
        (self.root / "bin" / "aws").chmod(0o755)
        url = f"http://127.0.0.1:{self.github.server_address[1]}/oidc?x=y"
        code, _ = super().run_step(run, **{
            "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}", "ROOT": str(self.root), "GITHUB_RUN_ID": "1",
            "ANSWER": json.dumps(answer or {"number": 8, "url": "https://github.test/8", "opened": True, "asked": True}),
            "ACTIONS_ID_TOKEN_REQUEST_URL": url, "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "x",
            "GITHUB_ACCESS": "aws-mgmt-github-access", "ACCOUNT_ID": "111122223333", "AWS_REGION": "us-west-2", **env})
        call = self.root / "call"
        self.called = json.loads(call.read_text()) if call.exists() else None
        call.unlink(missing_ok=True)
        return code

    def request(self, **more):
        self.github.config = CONFIG
        return self.run_step(script("access-request.yml", "request", "Open the pull request"),
                             BASE_SHA="a" * 40, MAIN_BRANCH="main", ISSUE="7", ISSUE_BODY=ISSUE, **more)

    def test_a_request(self):
        self.assertEqual(self.request(), 0, self.said)
        event = self.called.pop("event")
        self.assertEqual(self.called, {
            "function": "aws-mgmt-github-access-open-pull-request-fn", "region": "us-west-2", "token": "oidc for sts.amazonaws.com",
            "role": "arn:aws:iam::111122223333:role/aws-mgmt-github-access-open-pull-request-job-role"})
        file, = event.pop("files")
        self.assertEqual((file["path"], len(yaml.safe_load(file["content"])["grants"])), ("infra/jumpstart.yaml", 2))
        self.assertIn("> Fix the stuck migration.", event.pop("body"))
        self.assertEqual(event, {
            "repository": "infra", "branch": "jumpstart/access/AR-20261229-52c90442", "commit": "a" * 40, "labels": ["access-request"],
            "title": "Grant dev@acme.com aws/prod/admin until 2098-12-02", "review_teams": ["team-admin"]})
        self.assertEqual((self.github.refs, self.github.pulls, self.github.sent), ({}, [], {}), "the job itself writes only the comment")
        self.assertIn("Opened #8. It gives the access once team-admin approves it", self.github.comments[0]["body"])

    def test_a_rerun_leaves_the_pull_request_that_is_there(self):
        self.github.pulls.append({"number": 8, "head": "jumpstart/access/AR-20261229-52c90442"})
        self.assertEqual((self.request(), self.called), (0, None), self.said)
        self.assertIn("Opened #8", self.github.comments[0]["body"])

    def test_no_pull_request_is_a_failure_that_says_why(self):
        for answer in ({"refused": "Someone else pushed"}, {"errorMessage": "Someone else pushed"}):
            self.assertEqual(self.request(answer=answer), 1)
            self.assertIn("Someone else pushed", self.said)
        for wrong, why in (({"ACCOUNT_ID": ""}, "AWS_MGMT_ACCOUNT_ID"), ({"AWS_REGION": "x"}, "AWS_REGION"), ({"GITHUB_ACCESS": "a b"}, "github_access must be")):
            self.assertEqual((self.request(**wrong), self.called), (1, None))
            self.assertIn(why, self.said)
        self.assertEqual(self.github.comments, [])

    def cleanup(self):
        work = self.root / "work"
        work.mkdir(exist_ok=True)
        config = self.root / "infra" / "jumpstart.yaml"
        config.parent.mkdir(exist_ok=True)
        config.write_text(CONFIG.replace("2099-01-01", "2020-01-01"))
        env = {"WORK": str(work), "BASE_SHA": "a" * 40}
        self.assertEqual(self.run_step(script("access-cleanup.yml", "cleanup", "Find expired grants"), **env), 0, self.said)
        self.assertEqual(self.run_step(script("access-cleanup.yml", "cleanup", "Open the PR"), **env), 0, self.said)

    def test_a_cleanup(self):
        self.cleanup()
        event = self.called["event"]
        self.assertEqual((event["branch"], event["title"]), ("jumpstart/access-cleanup", "Remove expired grants"))
        self.assertEqual(yaml.safe_load(event["files"][0]["content"])["grants"], [])
        self.assertIn("ticket: OPS-1", event["body"])
        self.assertIn("Opened #8", self.said)
        self.github.pulls.append({"number": 9, "head": "jumpstart/access-cleanup"})
        self.cleanup()
        self.assertEqual((self.called, "already open: #9" in self.said), (None, True))

    def review(self, **more):
        for name in ("review.md", "review.json"):
            (self.root / name).write_text(name)
        return self.run_step(script("access-review.yml", "review", "Open the PR"), SHA="a" * 40, QUARTER="2026-q4", MD="review.md", JSON="review.json",
                             BRANCH="jumpstart/access-review-2026-q4", REVIEWERS="team-security", SUMMARY="4 people", **more)

    def test_a_review(self):
        self.assertEqual(self.review(), 0, self.said)
        event = self.called["event"]
        self.assertEqual((event["title"], event["review_teams"], [f["path"] for f in event["files"]]), ("Access review 2026 Q4", ["team-security"], ["review.json", "review.md"]))
        self.assertNotIn("Couldn't ask", self.said)
        self.assertEqual(self.review(answer={"number": 8, "url": "u", "opened": True, "asked": False}), 0)
        self.assertIn("Couldn't ask team-security to review", self.said)

    def test_a_review_with_an_app_of_its_own(self):
        self.assertEqual(self.review(GITHUB_ACCESS=""), 0, self.said)
        self.assertIsNone(self.called)
        self.assertEqual(self.github.sent, {"contents/review.json": "review.json", "contents/review.md": "review.md",
                                            "pulls/8/requested_reviewers": {"team_reviewers": ["team-security"]}})
        self.assertIn("Opened https://github.test/8", self.said)


class OldRun(Case):
    """terraform-apply refuses to put an old version of infra/ back."""

    def apply(self, live, ref="refs/heads/main", only="", attempt="1", event="push", actor="ana", tags=("v1.9.0", "v1.10.0", "v1", "x")):
        repo = self.root / "repo"
        if not repo.exists():
            repo.mkdir()
            self.git("init", "-q", "-b", "main")
            self.commit({"infra/a.tf": "one"})
        mine = self.git("rev-parse", "HEAD:infra")
        self.asked = []

        def contents(query):
            self.asked.append(query["ref"])
            return [{"name": "app", "sha": "0"}, {"name": "infra", "sha": mine if live == "same" else "1" * 40}]
        self.github.fixed = {"contents": contents,
                             "tags": lambda q: [{"name": n} for n in tags] if q["page"] == "1" else [],
                             "collaborators/ana/permission": {"permission": "admin"},
                             "collaborators/dev/permission": {"permission": "write"}}
        code, _ = self.run_step(script("terraform-apply.yml", "apply", "Nothing older than what is live"), ONLY_ENVS=only,
                                GITHUB_REF=ref, GITHUB_REF_NAME=ref.split("/")[-1], GITHUB_RUN_ATTEMPT=attempt, GITHUB_EVENT_NAME=event, ACTOR=actor)
        return code == 0

    def test_main(self):
        self.assertTrue(self.apply("changed"), "a first try waits its turn")
        self.assertTrue(self.apply("same", attempt="2"), self.said)
        self.assertEqual(self.asked, ["refs/heads/main"])
        self.assertFalse(self.apply("changed", attempt="2"))
        self.assertIn("Start a new run on main", self.said)

    def test_releases(self):
        new, old = "refs/tags/v1.10.0", "refs/tags/v1.9.0"
        self.assertTrue(self.apply("changed", new, "prod"), self.said)
        self.assertFalse(self.apply("changed", old, "prod"))
        self.assertIn("v1.10.0 is the newest release", self.said)
        self.assertEqual(self.asked, ["refs/tags/v1.10.0"])
        self.assertTrue(self.apply("same", old, "prod"), self.said)

    def test_only_an_admin_applies_a_release_by_hand(self):
        new = "refs/tags/v1.10.0"
        for how in ({"attempt": "2"}, {"event": "workflow_dispatch"}):
            with self.subTest(how):
                self.assertTrue(self.apply("same", new, "prod", actor="ana", **how), self.said)
                self.assertTrue(self.apply("changed", "refs/tags/v1.9.0", "prod", actor="ana", **how), "going back to an older release")
                self.assertFalse(self.apply("same", new, "prod", actor="dev", **how))
                self.assertFalse(self.apply("same", new, "prod", actor="nobody", **how))
                self.assertIn("nobody isn't one", self.said)

    def test_an_answer_it_cannot_read_stops_it(self):
        self.github.fixed = {}
        code = self.apply("same", attempt="2")
        self.assertTrue(code)
        self.github.shutdown()
        self.github.server_close()
        self.assertFalse(self.run_step(script("terraform-apply.yml", "apply", "Nothing older than what is live"), ONLY_ENVS="prod",
                                       GITHUB_REF_NAME="v1.9.0", GITHUB_RUN_ATTEMPT="1", GITHUB_EVENT_NAME="push", ACTOR="ana")[0] == 0)


class Stacks(unittest.TestCase):
    """terraform-apply runs only stacks under infra_dir."""

    def order(self, asked):
        root = pathlib.Path(tempfile.mkdtemp(prefix="stacks-"))
        for folder in ("infra/foundation/bootstrap", "infra/envs/dev", "infra/no-backend", "elsewhere"):
            (root / folder).mkdir(parents=True)
            if folder != "infra/no-backend":
                (root / folder / "backend.hcl").write_text("")
        step = script("terraform-apply.yml", "apply", "Order the stacks")
        run = subprocess.run(["bash", "-e", "-c", step], cwd=root, capture_output=True, text=True, env={
            **os.environ, "STACKS": asked, "SKIP": "", "SKIP_ENVS": "", "ONLY_ENVS": "", "INFRA_DIR": "infra", "RUNNER_TEMP": str(root),
            "GITHUB_OUTPUT": str(root / "out"), "GITHUB_STEP_SUMMARY": str(root / "summary"), "GITHUB_ENV": str(root / "env")})
        found = root / "stacks.txt"
        return run.returncode, found.read_text().split() if found.exists() else [], run.stdout + run.stderr

    def test_only_what_is_there(self):
        self.assertEqual(self.order("")[:2], (0, ["foundation/bootstrap", "envs/dev"]))
        self.assertEqual(self.order("envs/dev")[:2], (0, ["envs/dev"]))
        self.assertEqual(self.order("./envs/dev/ foundation/bootstrap")[:2], (0, ["foundation/bootstrap", "envs/dev"]))
        for asked in ("../elsewhere", "envs/dev ../elsewhere", "no-backend", "envs/de.", "envs/dev/../../../elsewhere", "/tmp"):
            with self.subTest(asked):
                code, found, said = self.order(asked)
                self.assertEqual((code, found), (1, []))
                self.assertIn("isn't a stack in infra", said)


class Machines(unittest.TestCase):
    """Anyone who can push can edit the JUMPSTART_RUNNERS variables, so no job
    that can write, or sign in as more than a reader, takes its machine from them."""

    def test_no_job_with_a_key_to_everything(self):
        strict = {"terraform-apply.yml": "apply", "sandbox-cleanup.yml": "cleanup", "access-request.yml": "request",
                  "access-cleanup.yml": "cleanup", "access-review.yml": "review", "semver-release.yml": "release",
                  "release-publish.yml": "publish"}
        for name, job in strict.items():
            with self.subTest(name):
                self.assertNotIn("vars.", yaml.safe_load((WORKFLOWS / name).read_text())["jobs"][job]["runs-on"])
        no_google = "inputs.gcp_workload_identity_provider == ''"
        for name, job, guard in (("drift-report.yml", "report", no_google), ("jumpstart-report.yml", "report", no_google),
                                 ("terraform-plan.yml", "plan", no_google), ("release-tag.yml", "tag", "github.event_name == 'pull_request' &&")):
            with self.subTest(name):
                self.assertIn(guard, yaml.safe_load((WORKFLOWS / name).read_text())["jobs"][job]["runs-on"])


if __name__ == "__main__":
    unittest.main()
