"""Takes hotfixes through release-hotfix.yml, release-resolve.yml and
release-tag.yml's real scripts, with a real git repo and a stand-in for GitHub's
API.

The rules: a hotfix is the latest release plus an approved fix and nothing else;
its tag deploys only what it changed, built once; and no release goes out until
main has it.

    python3 -m unittest tests.test_hotfix -v
"""
import http.server
import json
import os
import pathlib
import subprocess
import tempfile
import threading
import unittest
import urllib.parse

from test_cancel import script

DEPLOY = """jobs:
  release:
    uses: o/reusable-workflows/.github/workflows/release-resolve.yml@v1
  prod:
    if: needs.release.outputs.changed != 'false'
"""


class GitHub(http.server.BaseHTTPRequestHandler):
    """Answers from the test's `answers`, and tags from its git remote."""

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(url.query)
        route = url.path.removeprefix("/repos/o/r/")
        test = self.server.test
        if route.startswith("git/ref/tags/"):
            sha = test.git("rev-parse", "refs/tags/" + route.split("/")[-1], cwd=test.remote)
            body = {"object": {"sha": sha, "type": test.git("cat-file", "-t", sha, cwd=test.remote)}}
        elif route.startswith("git/tags/"):
            body = {"message": test.git("for-each-ref", "--points-at", test.git("rev-parse", route.split("/")[-1] + "^{commit}", cwd=test.remote),
                                        "--format=%(contents)", "refs/tags", cwd=test.remote)}
        elif route.startswith("actions/workflows/"):
            runs = [r for r in test.runs if r["workflow"] == route.split("/")[2]]
            if "branch" in query:
                runs = [r for r in runs if r["head_branch"] == query["branch"][0]]
            if "head_sha" in query:
                runs = [r for r in runs if r["head_sha"] == query["head_sha"][0] and r["conclusion"] == "success"]
            body = {"workflow_runs": runs}
        else:
            body = test.answers.get(route)
        self.send_response(200 if body is not None else 404)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def log_message(self, *args):
        pass


class Hotfix(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="hotfix-")
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.remote, self.dev = self.root / "remote", self.root / "dev"
        self.git("init", "-q", "--bare", "-b", "main", "remote", cwd=self.root)
        self.git("clone", "-q", "remote", "dev", cwd=self.root)
        self.runs, self.answers = [], {}

        self.first = self.commit("api and web", {"services/api/a": "1", "services/web/w": "1", "infra/i": "1",
                                                 ".github/workflows/deploy-api.yml": DEPLOY,
                                                 ".github/workflows/deploy-web.yml": DEPLOY})
        self.git("push", "-q", "origin", "HEAD:main")
        self.git("tag", "v1.4.0")
        for n, workflow in enumerate(("deploy-api.yml", "deploy-web.yml"), 1):
            self.ran(workflow, "main", self.first, n)
        # Merged since, and not released: a hotfix must not ship it.
        self.waiting = self.commit("feat: not ready for production (#6)", {"services/api/b": "new"})
        self.git("push", "-q", "origin", "HEAD:main", "--tags")

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), GitHub)
        server.test = self
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.api = f"http://127.0.0.1:{server.server_port}"

    def git(self, *args, cwd=None):
        who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
        return subprocess.run(["git", *who, *args], cwd=cwd or self.dev, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, message, files):
        for name, text in files.items():
            path = self.dev / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.git("add", ".")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def ran(self, workflow, branch, sha, id, conclusion="success"):
        self.runs.insert(0, {"workflow": workflow, "id": id, "head_branch": branch, "head_sha": sha, "event": "push",
                             "status": "completed", "conclusion": conclusion, "head_repository": {"full_name": "o/r"}})

    def fix(self, number=7, base="v1.4.0", files=None, approvals=("ada",), needed=1):
        """A pull request with a fix, by dan. ada is an admin, wes may write."""
        self.git("switch", "-q", "-c", f"fix-{number}", base)
        head = self.commit("fix: login", files or {"services/api/a": "fixed"})
        self.git("push", "-q", "origin", f"fix-{number}", f"HEAD:refs/pull/{number}/head")
        self.answers |= {
            f"pulls/{number}": {"head": {"sha": head, "ref": f"fix-{number}", "repo": {"full_name": "o/r"}},
                                "base": {"ref": "main"}, "state": "open", "merged": False, "draft": False, "user": {"login": "dan"}},
            f"pulls/{number}/commits": [{"author": {"login": "dan"}, "committer": {"login": "dan"}}],
            f"pulls/{number}/reviews": [{"user": {"login": u}, "state": "APPROVED", "commit_id": head} for u in approvals],
            f"commits/{head}/check-runs": {"check_runs": [{"name": "api ready", "conclusion": None}]},
            "rules/branches/main": [{"type": "pull_request", "parameters": {"required_approving_review_count": needed}}],
            "collaborators/ada/permission": {"permission": "admin"},
            "collaborators/dan/permission": {"permission": "admin"},
            "collaborators/wes/permission": {"permission": "write"},
        }
        return head

    def step(self, code, ref=None, **env):
        """One step in a fresh clone, as on a new runner."""
        work = pathlib.Path(tempfile.mkdtemp(dir=self.root))
        self.git("clone", "-q", str(self.remote), "repo", cwd=work)
        if ref:
            self.git("fetch", "-q", "origin", ref, cwd=work / "repo")
        output = work / "output"
        env = {**os.environ, "GITHUB_API_URL": self.api, "GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "t", "MAIN_BRANCH": "main",
               "WORK": str(work), "GITHUB_OUTPUT": str(output), "GITHUB_STEP_SUMMARY": str(work / "summary"), **env}
        for part in (script("release-hotfix.yml", "check", "Release script"), code):
            r = subprocess.run(["bash", "-e", "-c", part], cwd=work / "repo", capture_output=True, text=True, env=env)
        self.summary = (work / "summary").read_text() if (work / "summary").exists() else ""
        out, lines = {}, iter(output.read_text().splitlines() if output.exists() else [])
        for line in lines:
            key, multiline, end = line.partition("<<")
            if multiline and "=" not in key:
                out[key] = "\n".join(iter(lambda: next(lines), end))
            else:
                key, _, out[key] = line.partition("=")
        return r, out

    def hotfix(self, number=7, actor="ada", ignore="false"):
        return self.step(script("release-hotfix.yml", "check", "Check"), f"refs/pull/{number}/head", PULL_REQUEST=str(number),
                         REASON="Nobody can\nsign in", ACTOR=actor, IGNORE_FAILED_CHECKS=ignore)

    def refused(self, why, **kwargs):
        r, out = self.hotfix(**kwargs)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn(why, r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(out, {})

    def ship(self, **kwargs):
        """Check it, then tag it as the starter's release.yml does."""
        r, out = self.hotfix(**kwargs)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.git("tag", "-a", out["release"], "-m", out["message"], out["commit"])
        self.git("push", "-q", "origin", out["release"])
        self.answers[f"releases/tags/{out['release']}"] = {}
        return out

    def resolve(self, tag, workflow, paths):
        r, out = self.step(script("release-resolve.yml", "resolve", "Resolve"), TAG=tag, WORKFLOW=workflow, PATHS=paths)
        self.assertNotIn("Traceback", r.stderr)
        return r, out

    def merge(self, message, files):
        self.git("switch", "-q", "main")
        sha = self.commit(message, files)
        self.git("push", "-q", "origin", "main")
        for n, workflow in enumerate(("deploy-api.yml", "deploy-web.yml"), 50):
            self.ran(workflow, "main", sha, n)
        return sha

    def release_check(self, commit):
        return self.step(script("release-tag.yml", "tag", "Check every service and infra apply passed on main"),
                         COMMIT=commit, WAIT_MINUTES="0")[0]

    # ---- what may ship

    def test_an_approved_fix_on_the_release_ships_as_its_next_patch(self):
        head = self.fix()
        out = self.ship()
        self.assertEqual((out["release"], out["commit"]), ("v1.4.1", head))
        self.assertEqual(out["message"].splitlines(), [
            "Hotfix v1.4.1", "", "Hotfix-Of: v1.4.0", "Pull-Request: #7", "Reason: Nobody can sign in", "Approved-By: ada", "Started-By: ada"])
        self.assertIn("Merge #7 next", self.summary)

    def test_a_branch_from_main_is_refused_with_the_way_out(self):
        self.fix(base="main")
        self.refused("git rebase --onto v1.4.0 origin/main fix-7")

    def test_a_release_branch_with_main_merged_in_is_refused(self):
        self.fix()
        self.git("merge", "-q", "--no-edit", "main")
        head = self.git("rev-parse", "HEAD")
        self.git("push", "-q", "origin", "HEAD:refs/pull/7/head")
        self.answers["pulls/7"]["head"]["sha"] = head
        self.refused("nothing else from main")

    def test_who_must_approve(self):
        for name, approvals, needed, actor, why in (
            ("nobody", (), 1, "ada", "It has: none"),
            ("only the author", ("dan",), 1, "ada", "It has: none"),
            ("no admin", ("wes",), 1, "ada", "one from an admin"),
            ("a stranger", ("eve",), 1, "ada", "It has: none"),
            ("too few", ("ada",), 2, "ada", "needs 2 approvals"),
            ("no approvals needed, started by a non-admin", (), 0, "wes", "wes isn't one"),
        ):
            with self.subTest(name):
                self.setUp()
                self.fix(approvals=approvals, needed=needed)
                self.refused(why, actor=actor)
        for approvals, needed, actor in ((("ada",), 1, "wes"), (("ada", "wes"), 2, "wes"), ((), 0, "dan")):
            with self.subTest(approvals=approvals, needed=needed, actor=actor):
                self.setUp()
                self.fix(approvals=approvals, needed=needed)
                self.assertEqual(self.hotfix(actor=actor)[0].returncode, 0)

    def test_an_approval_covers_only_the_commit_it_was_given_on(self):
        self.fix()
        self.answers["pulls/7/reviews"][0]["commit_id"] = self.first
        self.refused("on its latest commit")

    def test_a_withdrawn_approval_or_an_objection_stops_it(self):
        head = self.fix()
        self.answers["pulls/7/reviews"].append({"user": {"login": "wes"}, "state": "CHANGES_REQUESTED", "commit_id": head})
        self.refused("wes requested changes")
        self.answers["pulls/7/reviews"][-1] = {"user": {"login": "ada"}, "state": "DISMISSED", "commit_id": head}
        self.refused("It has: none")

    def test_without_readable_rules_it_still_needs_an_approval(self):
        self.fix(approvals=())
        del self.answers["rules/branches/main"]
        self.refused("needs 1 approval")

    def test_a_failed_check_stops_it_unless_told_otherwise(self):
        head = self.fix()
        self.answers[f"commits/{head}/check-runs"]["check_runs"].append({"name": "secrets / scan", "conclusion": "failure"})
        self.refused("Failed on #7: secrets / scan")
        r, out = self.hotfix(ignore="true")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Failed-Checks: secrets / scan", out["message"])

    def test_forks_drafts_and_closed_pull_requests_are_refused(self):
        for change, why in (({"head": {"repo": {"full_name": "eve/r"}}}, "fork"), ({"draft": True}, "draft"),
                            ({"state": "closed"}, "Reopen it"), ({"base": {"ref": "dev"}}, "must be a pull request to main")):
            with self.subTest(why):
                self.setUp()
                self.fix()
                for k, v in change.items():
                    self.answers["pulls/7"][k] = {**self.answers["pulls/7"][k], **v} if isinstance(v, dict) else v
                self.refused(why)

    def test_a_release_from_before_hotfixes_is_refused_before_it_is_tagged(self):
        self.fix(files={"services/api/a": "fixed", ".github/workflows/deploy-web.yml": DEPLOY.replace("changed", "commit")})
        self.refused("deploy-web.yml in v1.4.0 can't deploy a hotfix yet")

    def test_a_second_run_never_makes_a_second_release(self):
        self.fix()
        self.ship()
        self.refused("already released, as v1.4.1")
        del self.answers["releases/tags/v1.4.1"]   # cut off between the tag and the release
        r, out = self.hotfix()
        self.assertEqual((r.returncode, out["release"]), (0, "v1.4.1"), r.stderr)

    # ---- what its tag deploys

    def test_only_what_the_hotfix_changed_is_built(self):
        head = self.fix()
        self.ship()
        _, api = self.resolve("v1.4.1", "deploy-api.yml", "services/api\n.github/workflows/deploy-api.yml\n")
        self.assertEqual((api["hotfix"], api["changed"], api["build"], api["tag_prefix"], api["commit"]), ("true", "true", "true", "", head))
        _, web = self.resolve("v1.4.1", "deploy-web.yml", "services/web")
        self.assertEqual((web["hotfix"], web["changed"], web["build"], web["tag_prefix"]), ("true", "false", "false", f"{self.first}-2-"))

    def test_deploying_a_hotfix_again_uses_the_image_it_built(self):
        head = self.fix()
        self.ship()
        self.ran("deploy-api.yml", "v1.4.1", head, 90, "failure")
        self.assertEqual(self.resolve("v1.4.1", "deploy-api.yml", "services/api")[1]["build"], "true")
        self.ran("deploy-api.yml", "v1.4.1", head, 91)
        self.ran("deploy-api.yml", "v1.4.1", head, 92)   # deployed 91's image again
        _, out = self.resolve("v1.4.1", "deploy-api.yml", "services/api")
        self.assertEqual((out["build"], out["tag_prefix"]), ("false", f"{head}-91-"))

    def test_a_hotfix_on_a_hotfix_keeps_both(self):
        head = self.fix()
        self.ship()
        second = self.fix(8, base="v1.4.1", files={"services/web/w": "fixed"})
        out = self.ship(number=8)
        self.assertEqual((out["release"], out["commit"]), ("v1.4.2", second))
        r, _ = self.resolve("v1.4.2", "deploy-api.yml", "services/api")
        self.assertIn("never deployed v1.4.1", r.stderr)
        self.ran("deploy-api.yml", "v1.4.1", head, 91)
        _, api = self.resolve("v1.4.2", "deploy-api.yml", "services/api")
        self.assertEqual((api["changed"], api["build"], api["tag_prefix"]), ("false", "false", f"{head}-91-"))

    def test_a_normal_release_is_as_before(self):
        _, out = self.resolve("v1.4.0", "deploy-api.yml", "")
        self.assertEqual((out["hotfix"], out["changed"], out["build"], out["tag_prefix"]), ("false", "true", "false", f"{self.first}-1-"))

    def test_other_tags_off_main_are_still_refused(self):
        self.git("tag", "v1.4.1", self.fix())
        self.git("push", "-q", "origin", "v1.4.1")
        r, _ = self.resolve("v1.4.1", "deploy-api.yml", "services/api")
        self.assertIn("is not on main", r.stderr)
        self.assertEqual(r.returncode, 1)

    def test_a_caller_without_paths_is_refused(self):
        self.fix()
        self.ship()
        r, _ = self.resolve("v1.4.1", "deploy-api.yml", "")
        self.assertIn("doesn't pass paths", r.stderr)

    # ---- the release after it

    def test_the_next_release_waits_until_main_has_the_fix(self):
        self.fix()
        self.ship()
        r = self.release_check(self.merge("fix: other (#70)", {"services/web/w": "2"}))
        self.assertEqual(r.returncode, 1)
        self.assertIn("this release would undo it. Merge #7", r.stderr)
        merged = self.merge("fix: login (#7)", {"services/api/a": "fixed"})
        r = self.release_check(merged)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_main_may_have_the_fix_some_other_way(self):
        self.fix()
        self.ship()
        r = self.release_check(self.merge("feat: new login (#9)\n\nHotfix: v1.4.1", {"services/api/a": "rewritten"}))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_every_hotfix_in_a_row_must_be_on_main(self):
        self.fix()
        self.ship()
        self.fix(8, base="v1.4.1", files={"services/web/w": "fixed"})
        self.ship(number=8)
        r = self.release_check(self.merge("fix: web (#8)", {"services/web/w": "fixed"}))
        self.assertIn("The hotfix v1.4.1 is in production", r.stderr)

    def test_the_three_copies_of_the_script_match(self):
        copies = {script(f"release-{name}.yml", job, "Release script")
                  for name, job in (("resolve", "resolve"), ("tag", "tag"), ("hotfix", "check"))}
        self.assertEqual(len(copies), 1)


AWS = r'''#!/usr/bin/env python3
import json, os, sys
a = sys.argv
print(json.dumps(json.loads(os.environ["REGISTRIES"]).get(a[a.index("--registry-id") + 1] + "/" + a[a.index("--repository-name") + 1], [])))
'''


class ReleasedImage(unittest.TestCase):
    """ecs-deploy finds a release's image in dev's registry, and a hotfix's in prod's own."""

    def find(self, registries):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            (tmp / "aws").write_text(AWS)
            (tmp / "aws").chmod(0o755)
            r = subprocess.run(["bash", "-c", script("ecs-deploy.yml", "deploy", "Find the released image")], capture_output=True, text=True, env={
                "PATH": f"{tmp}:{os.environ['PATH']}", "RUNNER_TEMP": str(tmp), "GITHUB_OUTPUT": str(tmp / "output"), "REGION": "us-west-2",
                "SOURCE_PREFIX": "abc-9-", "SOURCE_ACCOUNT": "1", "SOURCE_ECR_REPO": "dev", "ACCOUNT": "2", "ECR_REPO": "prod",
                "REGISTRIES": json.dumps(registries)})
            return r, (tmp / "output").read_text() if (tmp / "output").exists() else ""

    def test_where_the_image_is(self):
        digest = "sha256:" + "a" * 64
        image = [{"d": digest, "t": ["abc-9-1"]}]
        for registries, host in (({"1/dev": image}, "1.dkr.ecr.us-west-2.amazonaws.com/dev"),
                                 ({"2/prod": image}, "2.dkr.ecr.us-west-2.amazonaws.com/prod")):
            r, output = self.find(registries)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(f"image={host}@{digest}", output)
        r, _ = self.find({"1/dev": [{"d": digest, "t": ["abc-8-1"]}]})
        self.assertEqual(r.returncode, 1)
        self.assertIn("Neither dev in 1 nor prod here", r.stdout)


if __name__ == "__main__":
    unittest.main()
