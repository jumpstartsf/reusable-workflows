"""Cuts a release off after each of its API calls, then re-runs it.

Runs the real scripts of semver-release.yml and release-tag.yml against a local
git remote and a stand-in for `gh`. However far the first run got, the re-run
must end with the tag, one GitHub release and, for semver-release, the major
tag on the released commit.

    python3 -m unittest discover -s tests -v
"""
import json
import os
import pathlib
import subprocess
import tempfile
import unittest

import yaml

from test_cancel import script

FOLDER = pathlib.Path(__file__).parent.parent / ".github" / "workflows"

GH = r'''#!/usr/bin/env python3
"""gh api for refs and releases. Dies on write number $DIE_AT, as a cancel would."""
import json, os, pathlib, re, subprocess, sys
root = pathlib.Path(os.environ["FAKE_GITHUB"])
args = sys.argv[2:]
method, route, fields, i = "GET", None, {}, 0
while i < len(args):
    if args[i] == "-X": method = args[i + 1]; i += 2
    elif args[i] in ("-f", "-F"): k, v = args[i + 1].split("=", 1); fields[k] = v; i += 2
    elif args[i] == "--jq": i += 2
    else: route = args[i]; i += 1
route = route.split("/", 3)[3]
git = lambda *a: subprocess.run(["git", "-C", str(root / "remote"), *a], capture_output=True, text=True)
releases = json.loads((root / "releases.json").read_text())
if method != "GET":
    count = int((root / "writes").read_text()) + 1
    (root / "writes").write_text(str(count))
    if count == int(os.environ.get("DIE_AT", 0)):
        os.killpg(0, 9)
if route.startswith("releases/tags/"):
    if route.split("/")[-1] not in releases: sys.exit(1)
elif route == "releases":
    if fields["tag_name"] in releases: sys.exit("release exists")
    releases[fields["tag_name"]] = fields.get("previous_tag_name", "")
    (root / "releases.json").write_text(json.dumps(releases))
elif method == "GET":
    sys.exit(git("rev-parse", "-q", "--verify", "refs/" + route.split("ref/")[1]).returncode)
elif method == "POST":
    if git("rev-parse", "-q", "--verify", fields["ref"]).returncode == 0: sys.exit("ref exists")
    git("update-ref", fields["ref"], fields["sha"]).check_returncode()
else:
    git("update-ref", "refs/" + route.split("refs/")[1], fields["sha"]).check_returncode()
print("https://github.test/release")
'''


class Rerun(unittest.TestCase):
    def setUp(self):
        self.root = pathlib.Path(tempfile.mkdtemp(prefix="release-"))
        (self.root / "bin").mkdir()
        (self.root / "bin" / "gh").write_text(GH)
        (self.root / "bin" / "gh").chmod(0o755)
        (self.root / "releases.json").write_text('{"v1.0.0": ""}')
        (self.root / "writes").write_text("0")
        self.git("init", "-q", "--bare", "-b", "main", "remote", cwd=self.root)
        self.git("clone", "-q", "remote", "seed", cwd=self.root)
        seed = self.root / "seed"
        self.git("commit", "-q", "--allow-empty", "-m", "first", cwd=seed)
        self.git("tag", "v1.0.0", cwd=seed)
        self.git("tag", "v1", cwd=seed)
        (seed / "release.yaml").write_text("version: v1.1.0\n")
        self.git("add", ".", cwd=seed)
        self.git("commit", "-q", "-m", "feat: second", cwd=seed)
        self.git("push", "-q", "origin", "HEAD:main", "--tags", cwd=seed)
        self.commit = self.git("rev-parse", "HEAD", cwd=seed)

    def git(self, *args, cwd):
        who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
        return subprocess.run(["git", *who, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()

    def tag(self, name):
        return self.git("rev-parse", name + "^{commit}", cwd=self.root / "remote")

    def run_job(self, steps, die_at=0, **env):
        """The job's steps in a fresh clone, as on a new runner. A step is (script, needs an output)."""
        work = pathlib.Path(tempfile.mkdtemp(dir=self.root))
        self.git("clone", "-q", str(self.root / "remote"), "repo", cwd=work)
        output = work / "output"
        output.touch()
        for code, when in steps:
            out = dict(line.split("=", 1) for line in output.read_text().splitlines())
            if when and not out.get(when):
                continue
            r = subprocess.run(["bash", "-e", "-c", code], cwd=work / "repo", capture_output=True, text=True,
                               start_new_session=True, env={
                **os.environ, "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}", "FAKE_GITHUB": str(self.root),
                "DIE_AT": str(die_at), "GITHUB_OUTPUT": str(output), "GITHUB_STEP_SUMMARY": str(work / "summary"),
                "GITHUB_EVENT_NAME": "push", "GITHUB_SHA": self.commit, "COMMIT": self.commit, "MAIN_BRANCH": "main",
                "REPO": "o/r", "WORK": str(work), "RELEASE_FILE": "release.yaml",
                **{k.upper(): v for k, v in out.items()}, **env})
            if r.returncode:
                return r
        return r

    def check(self, steps, writes, major):
        for die_at in range(1, writes + 1):
            with self.subTest(cut_off_at_call=die_at):
                self.setUp()
                self.assertNotEqual(self.run_job(steps, die_at).returncode, 0)
                again = self.run_job(steps)
                self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
                self.assertEqual(self.tag("v1.1.0"), self.commit)
                self.assertEqual(json.loads((self.root / "releases.json").read_text()),
                                 {"v1.0.0": "", "v1.1.0": "v1.0.0" if major else ""})
                if major:
                    self.assertEqual(self.tag("v1"), self.commit)
                before = (self.root / "writes").read_text()
                self.assertEqual(self.run_job(steps).returncode, 0)
                self.assertEqual((self.root / "writes").read_text(), before, "a finished release was written again")

    def test_semver_release(self):
        self.check([(script("semver-release.yml", "release", "Next version"), None),
                    (script("semver-release.yml", "release", "Tag, publish and move the major tag"), "version")],
                   writes=3, major=True)

    def test_semver_release_without_tagging(self):
        steps = yaml.safe_load((FOLDER / "semver-release.yml").read_text())["jobs"]["release"]["steps"]
        writes = [s for s in steps if "RELEASE_APP_PRIVATE_KEY" in json.dumps(s) or "steps.app." in json.dumps(s)]
        self.assertEqual([s["if"] for s in writes], ["inputs.tag && steps.next.outputs.version != ''"] * 2)
        output = self.root / "next"
        self.assertEqual(self.run_job([(script("semver-release.yml", "release", "Next version") + f'\ncp "$GITHUB_OUTPUT" {output}', None)]).returncode, 0)
        self.assertIn(f"version=v1.1.0\ncommit={self.commit}\nmajor=v1\n", output.read_text())

    def test_release_tag(self):
        self.check([(script("release-tag.yml", "tag", "Release script"), None),
                    (script("release-tag.yml", "tag", "Read the release"), None),
                    (script("release-tag.yml", "tag", "Tag and publish"), "version")],
                   writes=2, major=False)


if __name__ == "__main__":
    unittest.main()
