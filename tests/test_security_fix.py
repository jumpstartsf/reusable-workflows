"""Runs security-fix's own scripts: the update with stand-ins for Trivy and cargo,
and the pull requests against a stand-in for GitHub's API.

    python3 -m unittest tests.test_security_fix -v
"""
import base64
import hashlib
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

BOT, ACTIONS = {"login": "acme-agent[bot]"}, {"login": "github-actions[bot]"}

# Reports the versions the lock file holds: old is vulnerable, stuck always is.
TRIVY = r"""#!/usr/bin/env python3
import json, pathlib
packages = dict(l.split() for l in pathlib.Path("svc/Cargo.lock").read_text().splitlines())
flaws = {("tar", "1.0.0"): "1.0.5, 2.0.0", ("stuck", "1.0.0"): "2.0.0"}
print(json.dumps({"Results": [{"Target": "svc/Cargo.lock", "Type": "cargo",
    "Packages": [{"ID": f"{n}@{v}", "Name": n, "Version": v, "Relationship": "direct" if n == "parent" else "indirect",
                  "DependsOn": ["stuck@1.0.0"] if n == "parent" else []} for n, v in packages.items()],
    "Vulnerabilities": [{"VulnerabilityID": "CVE-" + n, "PkgID": f"{n}@{v}", "PkgName": n, "InstalledVersion": v, "FixedVersion": flaws[n, v],
                         "Severity": "HIGH"} for n, v in packages.items() if (n, v) in flaws]}]}))
"""
CARGO = """#!/usr/bin/env bash
echo "$*" >> "$HOME/calls"
if [ "$3" = tar@1.0.0 ]; then sed -i 's/tar 1.0.0/tar 1.0.5/' Cargo.lock; else exit 1; fi
"""


class Update(unittest.TestCase):
    def test_it_updates_what_it_can_and_names_the_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            for folder in ("bin", "repo/svc", "out"):
                (tmp / folder).mkdir(parents=True)
            for name, body in (("trivy", TRIVY), ("cargo", CARGO)):
                (tmp / "bin" / name).write_text(body)
                (tmp / "bin" / name).chmod(0o755)
            (tmp / "repo/svc/Cargo.lock").write_text("tar 1.0.0\nstuck 1.0.0\nparent 3.0.0\n")
            git = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *a], cwd=tmp / "repo", check=True, capture_output=True)
            git("init", "-q")
            git("add", ".")
            git("commit", "-q", "-m", "x")
            r = subprocess.run(["bash", "-e", "-c", script("security-fix.yml", "fix", "Fix")], cwd=tmp / "repo", capture_output=True, text=True, env={
                "PATH": f"{tmp}/bin:{os.environ['PATH']}", "HOME": str(tmp), "OUT": str(tmp / "out"), "TRIVY": "trivy",
                "GITHUB_STEP_SUMMARY": str(tmp / "summary")})
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            [group] = json.loads((tmp / "out/fixes.json").read_text())["groups"]
            self.assertEqual([(x["package"], x["from"], x["to"]) for x in group["fixed"]], [("tar", "1.0.0", "1.0.5")])
            self.assertEqual([x["package"] for x in group["left"]], ["stuck"])
            self.assertEqual(list(group["files"]), ["svc/Cargo.lock"])
            self.assertEqual((tmp / "calls").read_text().splitlines()[-1], "update --package parent@3.0.0")
            self.assertIn("| stuck | 1.0.0 | needs a person (2.0.0) |", (tmp / "summary").read_text())


class GitHub(http.server.BaseHTTPRequestHandler):
    def answer(self):
        test = self.server.test
        url = urllib.parse.urlparse(self.path)
        route = urllib.parse.unquote(url.path.removeprefix("/repos/o/r/"))
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or "null")
        if self.command != "GET":
            test.calls.append((self.command, route, body, self.headers["Authorization"].split()[1]))
        code, out = test.reply(self.command, route, urllib.parse.parse_qs(url.query), body)
        self.send_response(code)
        self.end_headers()
        self.wfile.write(json.dumps(out).encode())

    do_GET = do_POST = do_PATCH = answer

    def log_message(self, *args):
        pass


def row(package="tar", to="1.0.5"):
    return {"id": "CVE-1", "severity": "HIGH", "package": package, "from": "1.0.0", "fix": "1.0.5", "to": to}


def group(lock="svc/Cargo.lock", fixed=(row(),), left=()):
    return {"lock": lock, "fixed": list(fixed), "left": list(left), "files": {lock: base64.b64encode(b"new").decode()} if fixed else {}}


class Open(unittest.TestCase):
    def setUp(self):
        self.calls, self.pulls, self.issues, self.commits, self.branches = [], [], [], {}, {}
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), GitHub)
        server.test = self
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.api = f"http://127.0.0.1:{server.server_port}"

    def reply(self, method, route, query, body):
        parts = route.split("/")
        if method == "GET":
            if route == "pulls":
                return 200, self.pulls
            if route == "issues":
                return 200, [i for i in self.issues if i["state"] == "open"]
            if parts[0] == "pulls":
                return 200, self.commits.get(int(parts[1]), [{"author": BOT, "parents": [1]}])
            if parts[0] == "contents":
                raw = self.branches.get(query["ref"][0])
                return (200, {"sha": hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest()}) if raw else (404, {})
            return 404, {}
        if route in ("pulls", "issues"):
            made = {"number": 100 + len(self.calls), "state": "open", "user": BOT if route == "pulls" else ACTIONS, **body}
            if route == "pulls":
                made["head"] = {"ref": body["head"], "repo": {"full_name": "o/r"}}
                self.pulls.insert(0, made)
            else:
                self.issues.append(made)
            return 201, made
        if route == "git/refs" and body["ref"].removeprefix("refs/heads/") in self.branches:
            return 422, {}
        if route.startswith("git/refs"):
            self.branches[(body.get("ref") or route.removeprefix("git/")).removeprefix("refs/heads/")] = b"new"
        if method == "PATCH" and parts[0] in ("pulls", "issues"):
            next(i for i in self.pulls + self.issues if i["number"] == int(parts[1])).update(body)
        return 200, {"sha": "abc"}

    def run_open(self, *groups, app="acme-agent"):
        self.calls.clear()
        with tempfile.TemporaryDirectory() as tmp:
            fixes = pathlib.Path(tmp, "fixes.json")
            fixes.write_text(json.dumps({"commit": "c0", "groups": groups}))
            r = subprocess.run(["bash", "-e", "-c", script("security-fix.yml", "open", "Open")], capture_output=True, text=True, env={
                "PATH": os.environ["PATH"], "GITHUB_API_URL": self.api, "REPO": "o/r", "MAIN": "main", "FIXES": str(fixes), "RUNNER_TEMP": tmp,
                "APP_TOKEN": "app" if app else "", "APP": app or "", "TOKEN": "own", "GITHUB_STEP_SUMMARY": f"{tmp}/summary"})
            self.assertNotIn("Traceback", r.stderr)
            self.summary = pathlib.Path(tmp, "summary").read_text() if r.returncode == 0 else ""
        return r

    def writes(self, route):
        return [c for c in self.calls if c[1] == route]

    def test_one_labeled_pull_request_per_lock_file(self):
        self.assertEqual(self.run_open(group(), group("package-lock.json", [row("a", "2"), row("b", "2")])).returncode, 0)
        self.assertEqual({(p["title"], p["head"]["ref"]) for p in self.pulls}, {
            ("Update tar from 1.0.0 to 1.0.5 in svc", "jumpstart/security-fix/svc"), ("Update 2 vulnerable libraries", "jumpstart/security-fix")})
        for p in self.pulls:
            self.assertIn({"labels": ["High Priority", "Security"]}, [c[2] for c in self.writes(f"issues/{p['number']}/labels")])
        # The app's token, so that the checks run.
        self.assertEqual({c[3] for c in self.calls}, {"app"})
        self.assertEqual(self.issues, [])

    def test_a_second_run_changes_nothing(self):
        self.run_open(group())
        self.run_open(group())
        self.assertEqual(len(self.pulls), 1)
        self.assertEqual([c[1] for c in self.calls if not c[1].startswith(("labels", "issues/"))], [])

    def test_it_refreshes_its_own_branch_but_not_a_persons(self):
        self.run_open(group())
        number = self.pulls[0]["number"]
        self.branches["jumpstart/security-fix/svc"] = b"old"
        self.commits[number] = [{"author": BOT, "parents": [1]}, {"author": {"login": "dan"}, "parents": [1, 2]}]   # updated from main
        self.run_open(group())
        self.assertEqual(len(self.writes("git/refs/heads/jumpstart/security-fix/svc")), 1)
        self.branches["jumpstart/security-fix/svc"] = b"old"
        self.commits[number].append({"author": {"login": "dan"}, "parents": [1]})
        self.run_open(group())
        self.assertEqual(self.calls, [])
        self.assertIn("someone has pushed to", self.summary)

    def test_one_closed_without_merging_stays_closed_until_the_fix_changes(self):
        self.run_open(group())
        self.pulls[0]["state"] = "closed"
        r = self.run_open(group())
        self.assertEqual((len(self.pulls), self.calls), (1, []))
        self.assertIn("::warning::", r.stdout)
        self.run_open(group(fixed=[row(to="1.0.6")]))
        self.assertEqual(len(self.pulls), 2)

    def test_it_does_not_repeat_dependabot(self):
        bump = {"number": 1, "state": "open", "title": "Bump tar from 1.0.0 to 1.0.5 in /svc", "user": {"login": "dependabot[bot]"},
                "head": {"ref": "dependabot/x", "repo": {"full_name": "o/r"}}}
        self.pulls.append(bump)
        self.run_open(group())
        self.assertEqual(self.calls, [])
        self.run_open(group(fixed=[row(), row("zip")]))
        self.assertEqual(len(self.pulls), 2)
        self.pulls = [{**bump, "title": "Bump tar-fs from 1.0.0 to 1.0.5 in /svc"}]
        self.branches.clear()
        self.run_open(group())
        self.assertEqual(len(self.pulls), 2)

    def test_it_closes_only_its_own_when_main_is_clean(self):
        self.run_open(group())
        self.pulls.append({"number": 5, "state": "open", "title": "x", "user": {"login": "dan"}, "head": {"ref": "jumpstart/security-fix/mine", "repo": None}})
        self.run_open()
        self.assertEqual([p["state"] for p in self.pulls], ["closed", "open"])

    def test_what_needs_a_person_is_one_labeled_issue(self):
        self.run_open(group(fixed=[], left=[row("stuck")]))
        [issue] = self.issues
        self.assertEqual(self.pulls, [])
        self.assertIn("stuck", issue["body"])
        self.assertEqual(self.writes(f"issues/{issue['number']}/labels")[0][3], "own")
        self.run_open(group(fixed=[], left=[row("stuck")]))
        self.assertEqual((len(self.issues), self.writes(f"issues/{issue['number']}")), (1, []))
        self.run_open()
        self.assertEqual(issue["state"], "closed")

    def test_without_an_app_everything_is_in_the_issue(self):
        self.run_open(group(), app=None)
        self.assertEqual((self.pulls, len(self.issues)), ([], 1))
        self.assertIn("app_client_id", self.issues[0]["body"])

    def test_only_lock_files_and_their_manifests_are_written(self):
        for path in (".github/workflows/x.yml", "svc/../../Cargo.toml", "other/Cargo.toml", "svc/build.rs"):
            with self.subTest(path):
                r = self.run_open({**group(), "files": {path: ""}})
                self.assertEqual((r.returncode, self.calls), (1, []))


if __name__ == "__main__":
    unittest.main()
