"""Runs worker-build's and worker-deploy's own scripts, with stand-ins for
Trivy, wrangler and Cloudflare's API. Needs node, jq and PyYAML."""
import http.server
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import threading
import time
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
ACCOUNT = "a" * 32


def script(workflow, job, step):
    steps = yaml.safe_load((ROOT / ".github/workflows" / workflow).read_text())["jobs"][job]["steps"]
    return next(s["run"] for s in steps if s.get("name") == step)


class Cloudflare(http.server.BaseHTTPRequestHandler):
    domains, databases, health, refuse, seen = [], [], [], False, []

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.seen.append((self.path, self.headers.get("Authorization")))
        code, headers, body = 200, {}, b""
        if "/healthz" in self.path:
            code, headers = self.health.pop(0) if len(self.health) > 1 else self.health[0]
        elif self.refuse:
            code, body = 403, b'{"success": false, "errors": [{"message": "Authentication error"}]}'
        else:
            result = self.domains if "/workers/domains" in self.path else self.databases
            body = json.dumps({"success": True, "result": result}).encode()
        self.send_response(code)
        for k, v in {**headers, "Content-Length": str(len(body))}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)


class Steps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Cloudflare)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = pathlib.Path(tmp.name)
        (self.dir / "bin").mkdir()
        Cloudflare.domains = [{"service": "cf-dev-web-worker", "hostname": "web.dev.acme.com"}]
        Cloudflare.databases = [{"name": "cf-dev-web-d1-old", "uuid": "0"}, {"name": "cf-dev-web-d1", "uuid": "the-id"}]
        Cloudflare.health, Cloudflare.refuse, Cloudflare.seen = [(200, {})], False, []

    def fake(self, name, body):
        path = self.dir / "bin" / name
        path.write_text("#!/usr/bin/env bash\n" + body)
        path.chmod(0o755)

    def run_step(self, workflow, job, step, cwd=None, **env):
        for f in ("output", "summary"):
            (self.dir / f).write_text("")
        base = {
            "PATH": f"{self.dir}/bin:{os.environ['PATH']}", "HOME": str(self.dir), "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1",
            "RUNNER_TEMP": str(self.dir), "GITHUB_OUTPUT": str(self.dir / "output"), "GITHUB_STEP_SUMMARY": str(self.dir / "summary"),
            "GITHUB_REPOSITORY": "acme/app", "GITHUB_RUN_ID": "7", "GITHUB_SHA": "c" * 40, "GITHUB_SERVER_URL": "https://github.com",
        }
        r = subprocess.run(["bash", "-e", "-c", script(workflow, job, step)], cwd=cwd or self.dir,
                           env=base | {k: str(v) for k, v in env.items()}, capture_output=True, text=True)
        r.outputs = dict(line.split("=", 1) for line in (self.dir / "output").read_text().splitlines())
        r.summary = (self.dir / "summary").read_text()
        return r

    # ---- worker-build ----

    def bundle(self, config=None):
        """The Bundle step on a copy of tests/worker, with wrangler's part faked."""
        app = self.dir / "services/web"
        if not app.exists():
            shutil.copytree(ROOT / "tests/worker", app, ignore=shutil.ignore_patterns("node_modules", ".wrangler"))
        if config is not None:
            (app / "wrangler.jsonc").write_text(config)
        self.fake("npm", "exit 0")
        self.fake("npx", 'echo "$@" >> "$HOME/npx"; mkdir -p "$OUT/bundle"; echo code > "$OUT/bundle/main.js"')
        return self.run_step("worker-build.yml", "build", "Bundle once", SERVICE="web", APP="services/web",
                             OUT=self.dir / "worker", GITHUB_WORKSPACE=self.dir)

    def test_bundle_holds_everything_a_deploy_needs(self):
        r = self.bundle()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("--dry-run", (self.dir / "npx").read_text())
        files = subprocess.run(["tar", "-tzf", str(self.dir / "worker.tar.gz")], capture_output=True, text=True).stdout.split()
        for f in ("./bundle/main.js", "./assets/index.html", "./assets/_headers", "./assets/.assetsignore", "./migrations/0001_things.sql"):
            self.assertIn(f, files)
        config = json.loads((self.dir / "worker/config.json").read_text())
        self.assertEqual(config, {
            "compatibility_date": "2026-12-01", "assets": {"directory": "assets"}, "d1_databases": [{"binding": "DB"}],
            "vars": {"URL": "https://example.com/*not a comment*/"}, "env": {"prod": {"vars": {"URL": "prod"}}}})

    def test_bundle_refuses_what_a_deploy_cannot_do(self):
        good = '{"compatibility_date": "2026-12-01", %s}'
        for part, says in {
            '"routes": ["app.acme.com/*"]': "routes",
            '"containers": []': "containers",
            '"env": {"prod": {"route": "x"}}': "route in env.prod",
            '"env": {"prod": {"assets": {"directory": "public"}}}': "Set assets once",
            '"env": {"prod": {"d1_databases": [{"binding": "DB"}]}}': "Set d1_databases once",
            '"d1_databases": [{"binding": "A"}, {"binding": "B"}]': "one database",
            '"assets": {"directory": "../../.."}': "inside the app",
            '"assets": {"directory": "gone"}': "doesn't exist",
            '"vars": {': "Not valid JSON",
        }.items():
            with self.subTest(part):
                r = self.bundle(good % part)
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn(says, r.stdout)

    def scan(self, new, base=None, fail_on="HIGH", main=None, since=None):
        """The Trivy step, with what Trivy finds in the new lock file and in the
        one before: a pull request's base, or what main scanned last."""
        app = self.dir / "web"
        app.mkdir(exist_ok=True)
        for f in ("package.json", "package-lock.json"):
            (app / f).write_text("{}")
        report = lambda found: json.dumps({"Results": [{"Vulnerabilities": [
            {"VulnerabilityID": i, "PkgName": "p", "InstalledVersion": "1", "FixedVersion": "2", "Severity": s} for i, s in found]}]})
        (self.dir / "new.txt").write_text(report(new))
        (self.dir / "base.txt").write_text(report(base or main or []))
        shutil.rmtree(self.dir / "worker-main", ignore_errors=True)
        if main is not None:
            (self.dir / "worker-main").mkdir()
            (self.dir / "worker-main/package-lock.json").write_text("{}")
            (self.dir / "worker-main/since.json").write_text(json.dumps(since or {}))
        self.fake("docker", 'echo "$@" >> "$HOME/docker"\nfor a; do case "$a" in /out/*.json) f="${a#/out/}"; cp "$HOME/${f%.json}.txt" "$RUNNER_TEMP/trivy-out/$f";; esac; done')
        self.fake("curl", 'while [ "$1" != -o ]; do shift; done; echo {} > "$2"' if base is not None else "exit 22")
        return self.run_step("worker-build.yml", "build", "Trivy", SERVICE="web", APP="web", FAIL_ON=fail_on, CACHE=self.dir / "cache",
                             BASE="base" if base is not None else "", GH_TOKEN="t", TRIVY_IMAGE="trivy", GITHUB_WORKSPACE=self.dir,
                             GITHUB_API_URL="https://api.github.com",
                             MAIN=self.dir / "worker-main", ONLY_ADDED="true" if base is not None else "false")

    def test_scan_fails_only_on_what_is_added(self):
        high, critical, low = ("CVE-1", "HIGH"), ("CVE-2", "CRITICAL"), ("CVE-3", "MEDIUM")
        self.assertEqual(self.scan([]).returncode, 0)
        self.assertIn("--ignore-unfixed", (self.dir / "docker").read_text())
        self.assertEqual(self.scan([high]).returncode, 1)            # main, with one open
        self.assertEqual(self.scan([low]).returncode, 0)
        r = self.scan([high, low], base=[high])                      # a pull request that adds nothing
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("already on main", r.stdout)
        self.assertIn("1 fixable finding(s) below HIGH", r.stdout)
        self.assertEqual(self.scan([high, critical], base=[high]).returncode, 1)
        self.assertEqual(self.scan([high], fail_on="").returncode, 0)

    def test_main_gives_a_newly_published_one_time(self):
        now, high, critical = int(time.time()), ("CVE-1", "HIGH"), ("CVE-2", "CRITICAL")
        r = self.scan([high], main=[high])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("or main stops deploying", r.stdout)
        self.assertIn("(fix by ", r.summary)
        self.assertEqual(r.outputs, {"scanned": "true"})
        for flaw, days, code in ((high, 6.9, 0), (high, 7.1, 1), (critical, 1.9, 0), (critical, 2.1, 1)):
            with self.subTest(flaw=flaw, days=days):
                since = {f"{flaw[0]} p": int(now - days * 86400)}
                self.assertEqual(self.scan([flaw], main=[flaw], since=since).returncode, code)
                self.assertEqual(json.loads((self.dir / "worker-main/since.json").read_text()), since)

    def test_main_gives_one_a_change_added_no_time(self):
        high = ("CVE-1", "HIGH")
        self.assertEqual(self.scan([high], main=[]).returncode, 1)
        since = json.loads((self.dir / "worker-main/since.json").read_text())
        self.assertEqual(since, {"CVE-1 p": 0})
        self.assertEqual(self.scan([high], main=[high], since=since).returncode, 1)

    # ---- worker-deploy ----

    def deploy_step(self, step, **env):
        (self.dir / "bundle").mkdir(exist_ok=True)
        return self.run_step("worker-deploy.yml", "deploy", step, **{
            "SERVICE": "web", "ENV_NAME": "dev", "WORKER": "cf-dev-web-worker", "DATABASE": "cf-dev-web-d1", "HEALTH_CHECK": "/healthz",
            "CLOUDFLARE_ACCOUNT_ID": ACCOUNT, "CLOUDFLARE_API_TOKEN": "key", "CLOUDFLARE_API_BASE_URL": self.url, "WORK": self.dir} | env)

    def find(self, config):
        (self.dir / "bundle").mkdir(exist_ok=True)
        (self.dir / "bundle/config.json").write_text(json.dumps(config))
        return self.deploy_step("Find the Worker and its database")

    def test_find_fills_in_this_environment(self):
        r = self.find({"d1_databases": [{"binding": "DB"}], "vars": {"A": "local"}, "env": {"dev": {"vars": {"A": "dev"}}, "prod": {"vars": {"A": "prod"}}}})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.outputs, {"url": "https://web.dev.acme.com", "database": "true", "migrations": "false"})
        config = json.loads((self.dir / "bundle/wrangler.json").read_text())
        self.assertEqual(config["name"], "cf-dev-web-worker")
        self.assertEqual(config["vars"], {"A": "dev"})
        self.assertEqual(config["d1_databases"], [
            {"binding": "DB", "database_name": "cf-dev-web-d1", "database_id": "the-id", "migrations_dir": "migrations"}])
        self.assertEqual((config["no_bundle"], config["workers_dev"], config["preview_urls"]), (True, False, False))
        self.assertNotIn("env", config)
        self.assertTrue(all(auth == "Bearer key" for _, auth in Cloudflare.seen))

    def test_find_needs_no_database(self):
        Cloudflare.databases = []
        r = self.find({"env": {}})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("database", r.outputs)

    def test_find_stops_when_the_infrastructure_is_missing(self):
        app = {"d1_databases": [{"binding": "DB"}], "env": {}}
        Cloudflare.databases = Cloudflare.databases[:1]   # only one with a similar name
        r = self.find(app)
        self.assertEqual(r.returncode, 1)
        self.assertIn("cf-dev-web-d1 doesn't exist", r.stdout)
        Cloudflare.domains = []
        self.assertIn("let infra apply finish", self.find(app).stdout)
        Cloudflare.refuse = True
        r = self.find(app)
        self.assertEqual(r.returncode, 1)
        self.assertIn("Authentication error", r.stdout)

    def test_health(self):
        check = lambda **env: self.deploy_step("Check its health", URL=self.url, BEFORE="old", PAUSE="0", **env)
        Cloudflare.health = [(500, {}), (200, {}), (500, {}), (200, {})]   # the old version still answers now and then
        self.assertEqual(check().returncode, 0)
        self.assertEqual(sum("/healthz" in p for p, _ in Cloudflare.seen), 6)
        Cloudflare.health = [(500, {})]
        r = check()
        self.assertEqual(r.returncode, 1)
        self.assertIn("answered 500", r.stdout)
        Cloudflare.health = [(302, {"Location": "https://acme.cloudflareaccess.com"})]
        self.assertIn("asks for a sign-in", check().stdout)
        Cloudflare.health = [(403, {"cf-mitigated": "challenge"})]
        r = check()
        self.assertEqual(r.returncode, 0)
        self.assertIn("Bot Fight Mode", r.stdout)

    def wrangler(self, live):
        self.fake("wrangler", 'echo "$@" >> "$HOME/calls"\n[ "$1 $2" != "deployments status" ] || echo \'%s\'' % json.dumps(
            {"versions": [{"version_id": live, "percentage": 100}]} if live else {"versions": []}))
        (self.dir / "calls").write_text("")

    def test_goes_back_only_when_something_new_is_live(self):
        for live, rolls_back in (("new", True), ("old", False)):
            self.wrangler(live)
            r = self.deploy_step("Go back to the version before", BEFORE="old")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual("rollback old --name cf-dev-web-worker --yes" in (self.dir / "calls").read_text(), rolls_back)

    def test_first_deploy_has_nothing_to_go_back_to(self):
        self.wrangler(None)
        r = self.deploy_step("What is live now", HAS_DATABASE="")
        self.assertEqual((r.returncode, r.outputs["version"]), (0, ""))
        self.fake("wrangler", "exit 1")
        r = self.deploy_step("What is live now", HAS_DATABASE="")
        self.assertEqual((r.returncode, r.outputs["version"]), (0, ""))

    def test_inputs(self):
        check = lambda **env: self.deploy_step("Check the inputs", **{"HAS_TOKEN": "true", "WORK": self.dir / "work"} | env)
        self.assertEqual(check().returncode, 0)
        for env, says in (({"HAS_TOKEN": "false"}, "No CLOUDFLARE_API_TOKEN"), ({"CLOUDFLARE_ACCOUNT_ID": ""}, "account_id"),
                          ({"WORKER": "a;b"}, "Unexpected name"), ({"HEALTH_CHECK": "https://x"}, "must be a path")):
            r = check(**env)
            self.assertEqual(r.returncode, 1, env)
            self.assertIn(says, r.stdout)

    def test_the_deploy_never_runs_the_apps_code(self):
        steps = yaml.safe_load((ROOT / ".github/workflows/worker-deploy.yml").read_text())["jobs"]["deploy"]["steps"]
        self.assertFalse([s for s in steps if "actions/checkout" in s.get("uses", "")])
        self.assertFalse([s for s in steps if "npm ci" in s.get("run", "") or "npm run" in s.get("run", "")])


if __name__ == "__main__":
    unittest.main()
