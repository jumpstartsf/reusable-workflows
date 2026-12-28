"""Runs security-label's own scripts on a small repo, with stand-ins for Trivy
and GitHub's API. Needs bash, git, jq and PyYAML."""
import json
import os
import pathlib
import subprocess
import tempfile
import unittest

import yaml

WORKFLOW = pathlib.Path(__file__).parent.parent / ".github/workflows/security-label.yml"


def script(step):
    steps = yaml.safe_load(WORKFLOW.read_text())["jobs"]["label"]["steps"]
    return next(s["run"] for s in steps if s.get("name") == step)


class SecurityLabel(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = pathlib.Path(tmp.name)
        (self.dir / "bin").mkdir()
        # "Finds" what the lock file lists.
        self.fake("docker", 'side="${@: -1}"; side="${side##*/}"\n'
                            'cp "$RUNNER_TEMP/security-label/$side/lock.json" "$RUNNER_TEMP/security-label/$side.json"')

    def fake(self, name, body):
        path = self.dir / "bin" / name
        path.write_text("#!/usr/bin/env bash\n" + body)
        path.chmod(0o755)

    def run_step(self, step, cwd=None, **env):
        return subprocess.run(["bash", "-e", "-c", script(step)], cwd=cwd or self.dir, capture_output=True, text=True, env={
            "PATH": f"{self.dir}/bin:{os.environ['PATH']}", "HOME": str(self.dir), "RUNNER_TEMP": str(self.dir / "temp"),
            "GITHUB_OUTPUT": str(self.dir / "output"), "GITHUB_STEP_SUMMARY": str(self.dir / "summary"), "TRIVY_IMAGE": "trivy", **env})

    def compare(self, before, after):
        repo = self.dir / "repo"
        git = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *a], cwd=repo, check=True, capture_output=True)
        repo.mkdir(exist_ok=True)
        git("init", "-q")
        for flaws in (before, after):
            (repo / "lock.json").write_text(json.dumps({"Results": [{"Target": "lock", "Vulnerabilities": [
                {"VulnerabilityID": i, "PkgName": p, "Severity": "HIGH"} for i, p in flaws]}]}))
            git("add", "-A")
            git("commit", "-q", "--allow-empty", "-m", "x")
        (self.dir / "output").write_text("")
        r = self.run_step("Compare", cwd=repo)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return (self.dir / "output").read_text()

    def test_counts_what_the_pull_request_fixes(self):
        self.assertEqual(self.compare([("CVE-1", "tar"), ("CVE-2", "tar")], [("CVE-2", "tar")]), "fixes=1\n")
        self.assertIn("| CVE-1 | tar |", (self.dir / "summary").read_text())

    def test_nothing_fixed_or_only_added(self):
        self.assertEqual(self.compare([("CVE-1", "tar")], [("CVE-1", "tar")]), "")
        self.assertEqual(self.compare([], [("CVE-1", "tar")]), "")

    def test_makes_only_missing_labels_and_adds_both(self):
        self.fake("gh", 'echo "$*" >> "$HOME/calls"; [[ "$*" != *"labels/High%20Priority"* ]]')
        r = self.run_step("Label", GH_TOKEN="t", REPO="acme/app", PR="7")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = (self.dir / "calls").read_text().splitlines()
        self.assertEqual([c for c in calls if c.startswith("api repos/acme/app/labels -f")],
                         ["api repos/acme/app/labels -f name=High Priority -f color=b60205 -f description=Merge this first --silent"])
        self.assertEqual(calls[-1], "api repos/acme/app/issues/7/labels -f labels[]=High Priority -f labels[]=Security --silent")


if __name__ == "__main__":
    unittest.main()
