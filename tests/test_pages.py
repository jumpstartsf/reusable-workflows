"""Runs pages-deploy.yml's scripts with stand-ins for gh, curl and wrangler.

It may upload only what was built from exactly this commit's files.

    python3 -m unittest discover -s tests -p test_pages.py -v
"""
import io
import json
import os
import pathlib
import subprocess
import tarfile
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
STEPS = yaml.safe_load((ROOT / ".github/workflows/pages-deploy.yml").read_text())["jobs"]["deploy"]["steps"]
SHA, FLAGS = "c" * 40, ["nodejs_compat"]


class Steps(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = pathlib.Path(tmp.name)
        self.work = self.dir / "work"
        for d in ("bin", "work/site", "pages-bundle"):
            (self.dir / d).mkdir(parents=True)

    def fake(self, name, body):
        path = self.dir / "bin" / name
        path.write_text("#!/usr/bin/env bash\n" + body)
        path.chmod(0o755)

    def run_step(self, name, **env):
        (self.dir / "output").write_text("")
        base = {"PATH": f"{self.dir}/bin:{os.environ['PATH']}", "RUNNER_TEMP": str(self.dir), "WORK": str(self.work),
                "GITHUB_OUTPUT": str(self.dir / "output"), "GITHUB_STEP_SUMMARY": str(self.dir / "summary"),
                "GITHUB_REPOSITORY": "acme/web", "GITHUB_REF_NAME": "main", "GITHUB_SHA": SHA, "GITHUB_SERVER_URL": "https://github.com",
                "PROJECT": "acme-web-dev", "CLOUDFLARE_ACCOUNT_ID": "a" * 32, "HEALTH_CHECK": "/healthz", "HAS_TOKEN": "true", "ENV_NAME": "dev", "GATE": ""}
        run = next(s["run"] for s in STEPS if s.get("name") == name)
        r = subprocess.run(["bash", "-e", "-c", run], env=base | env, cwd=self.dir, capture_output=True, text=True)
        r.outputs = dict(line.split("=", 1) for line in (self.dir / "output").read_text().splitlines())
        return r

    def unpack(self, extra=None, tree="t1"):
        self.fake("gh", "echo t1")
        with tarfile.open(self.dir / "pages-bundle/site.tar.gz", "w:gz") as tar:
            def add(name, data=b"x"):
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
            add("bundle.json", json.dumps({"tree": tree, "compatibility_date": "2025-09-01", "compatibility_flags": FLAGS}).encode())
            add("dist/index.html")
            add("dist/_worker.js/index.js")
            if isinstance(extra, str):
                add(extra)
            elif extra:
                tar.addfile(extra)
        return self.run_step("Built from these files")

    def test_every_step_after_the_check_stops_when_the_branch_moved_on(self):
        for step in STEPS[1:]:
            self.assertEqual(step["if"], "steps.check.outputs.newest == 'true'")
        self.fake("gh", f"echo {SHA}")
        self.assertEqual(self.run_step("Check the inputs").outputs, {"newest": "true"})
        self.fake("gh", f"echo {'d' * 40}")
        self.assertEqual(self.run_step("Check the inputs").outputs, {"newest": "false"})
        self.fake("gh", "exit 1")
        self.assertNotEqual(self.run_step("Check the inputs").returncode, 0)

    def test_refuses_wrong_inputs(self):
        self.fake("gh", f"echo {SHA}")
        for env in ({"PROJECT": "a b"}, {"CLOUDFLARE_ACCOUNT_ID": ""}, {"HEALTH_CHECK": "@evil.com"}, {"HAS_TOKEN": "false"}):
            with self.subTest(env):
                self.assertEqual(self.run_step("Check the inputs", **env).returncode, 1)

    def test_a_gate_replaces_the_key_and_needs_githubs_sign_in(self):
        self.fake("gh", f"echo {SHA}")
        gate, signed = {"HAS_TOKEN": "false", "GATE": "https://gate.acme.workers.dev"}, {"ACTIONS_ID_TOKEN_REQUEST_URL": "https://github/token?v=1"}
        self.assertEqual(self.run_step("Check the inputs", **gate, **signed).returncode, 0)
        for env in (gate, gate | signed | {"GATE": "http://gate.acme.dev"}, gate | signed | {"GATE": "https://gate.acme.dev/x"}, gate | signed | {"GATE": "https://a&b"}):
            with self.subTest(env):
                self.assertEqual(self.run_step("Check the inputs", **env).returncode, 1)

    def test_unpacks_the_site(self):
        r = self.unpack()
        self.assertEqual(r.returncode, 0, r.stderr)
        files = sorted(str(p.relative_to(self.work / "site")) for p in (self.work / "site").rglob("*") if p.is_file())
        self.assertEqual(files, ["_worker.js/index.js", "index.html"])
        self.assertEqual(json.loads((self.work / "built").read_text()), ["2025-09-01", FLAGS])

    def test_refuses_any_other_bundle(self):
        link = tarfile.TarInfo("dist/x")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
        for name, kw in {"other files": {"tree": "t2"}, "a link": {"extra": link}, "outside": {"extra": "dist/../../x"}, "beside": {"extra": "x"}}.items():
            with self.subTest(name):
                r = self.unpack(**kw)
                self.assertEqual(r.returncode, 1)
                self.assertIn("::error::", r.stderr)
                self.assertFalse(any(p.is_file() for p in (self.work / "site").rglob("*")))

    def upload(self, date="2025-09-01", success=True, **env):
        (self.work / "built").write_text(json.dumps([date, FLAGS]))
        answer = {"success": success, "errors": [{"message": "no"}], "result": {"production_branch": "live", "deployment_configs": {
            "production": {"compatibility_date": "2025-09-01", "compatibility_flags": FLAGS}}}}
        (self.dir / "answer").write_text(json.dumps(answer))
        self.fake("curl", f'echo "$@" >> "{self.dir}/curl"; case "$*" in *audience=*) echo \'{{"value":"signed"}}\' ;; *) cp "{self.dir}/answer" "${{@: -1}}" ;; esac')
        self.fake("wrangler", f'echo "$@" > "{self.dir}/wrangler"; echo "$CLOUDFLARE_API_TOKEN $CLOUDFLARE_API_BASE_URL $ACTIONS_ID_TOKEN_REQUEST_TOKEN" > "{self.dir}/key"; echo \'{{"type":"pages-deploy","url":"https://1.acme.pages.dev"}}\' > "$WRANGLER_OUTPUT_FILE_PATH"')
        return self.run_step("Upload", **{"CLOUDFLARE_API_TOKEN": "k"} | env)

    def test_uploads_to_the_projects_own_branch(self):
        r = self.upload()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.outputs, {"url": "https://1.acme.pages.dev"})
        self.assertIn(f"pages deploy site --project-name acme-web-dev --branch live --commit-hash {SHA}", (self.dir / "wrangler").read_text())

        self.assertEqual((self.dir / "key").read_text().split(), ["k"])

    def test_uploads_through_the_gate_with_a_sign_in_made_for_it(self):
        r = self.upload(CLOUDFLARE_API_TOKEN="", GATE="https://gate.acme.workers.dev", ACTIONS_ID_TOKEN_REQUEST_URL="https://github/token?v=1", ACTIONS_ID_TOKEN_REQUEST_TOKEN="t")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.dir / "key").read_text().split(), ["signed", "https://gate.acme.workers.dev/client/v4"])
        ask, read = (self.dir / "curl").read_text().splitlines()
        self.assertIn("https://github/token?v=1&audience=https://gate.acme.workers.dev", ask)
        self.assertIn(f"https://gate.acme.workers.dev/client/v4/accounts/{'a' * 32}/pages/projects/acme-web-dev ", read)
        self.assertIn("::add-mask::signed", r.stdout)

    def test_uploads_nothing_built_for_other_settings_or_without_access(self):
        for kw in ({"date": "2024-01-01"}, {"success": False}):
            with self.subTest(kw):
                self.assertEqual(self.upload(**kw).returncode, 1)
                self.assertFalse((self.dir / "wrangler").exists())

    def test_health(self):
        for code, result in (("200", 0), ("503", 1)):
            self.fake("curl", f"echo -n {code}")
            self.assertEqual(self.run_step("Check its health", URL="https://1.acme.pages.dev", PAUSE="0").returncode, result)


if __name__ == "__main__":
    unittest.main()
