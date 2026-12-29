"""Runs ci-scope.yml's script against a stand-in for `gh`.

It may leave a check out only when that check can't tell anything new.

    python3 -m unittest discover -s tests -v
"""
import json
import os
import pathlib
import subprocess
import tempfile
import unittest

import yaml

from test_cancel import WORKFLOWS, script

GH = r"""#!/usr/bin/env python3
import json, os, sys
answers = json.loads(open(os.environ["FAKE_GITHUB"]).read())
path = sys.argv[2].removeprefix("repos/acme/web/")
if path not in answers:
    sys.exit(f"HTTP 404: {path}")
print(json.dumps(answers[path]))
"""

AREAS = """
deps: *package-lock.json .github/workflows/ci.yml
dev: * !*.md !docs/*
"""
RUNS = "actions/workflows/ci.yml/runs?head_sha=head&event=pull_request&per_page=1"


def merged(**change):
    """GitHub's answers after a merge whose pull request tested the same files."""
    pull = {"number": 7, "merge_commit_sha": "main", "merged_at": "2026-01-01", "head": {"sha": "head", "repo": {"full_name": "acme/web"}}}
    pull |= change.pop("pull", {})
    run = {"status": "completed", "conclusion": "success", "html_url": "u", "id": 42} | change.pop("run", {})
    answers = {
        "git/commits/main": {"tree": {"sha": "t1"}},
        "git/commits/head": {"tree": {"sha": change.pop("tree", "t1")}},
        "commits/main/pulls": [pull],
        RUNS: {"workflow_runs": [run]},
    }
    for path in change.pop("missing", []):
        del answers[path]
    return answers


class Scope(unittest.TestCase):
    def run_it(self, answers, event="push", areas=AREAS, changed="", code=0):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            (tmp / "gh").write_text(GH)
            (tmp / "gh").chmod(0o755)
            (tmp / "answers").write_text(json.dumps(answers))
            env = {**os.environ, "PATH": f"{tmp}{os.pathsep}{os.environ['PATH']}", "FAKE_GITHUB": str(tmp / "answers"),
                   "GITHUB_REPOSITORY": "acme/web", "EVENT": event, "SHA": "main", "PR": "7", "CHANGED": str(changed), "AREAS": areas,
                   "WORKFLOW_REF": "acme/web/.github/workflows/ci.yml@refs/heads/main",
                   "GITHUB_OUTPUT": str(tmp / "out"), "GITHUB_STEP_SUMMARY": str(tmp / "summary")}
            done = subprocess.run(["bash", "-e", "-c", script("ci-scope.yml", "scope", "Decide")], env=env, capture_output=True, text=True)
            self.assertEqual(done.returncode, code, done.stderr)
            if code:
                return None
            out = dict(line.split("=", 1) for line in (tmp / "out").read_text().splitlines())
            # The run is named exactly when it replaces this one.
            self.assertEqual(out["run"], "42" if out["tested"] == "true" else "")
            return out["tested"], json.loads(out["skip"])

    def changes(self, *files, count=None, **kw):
        listed = [f if isinstance(f, dict) else {"filename": f} for f in files]
        return self.run_it({"pulls/7/files?per_page=100&page=1": listed}, "pull_request", changed=len(files) if count is None else count, **kw)

    def test_a_merge_the_pull_request_tested_is_left_out(self):
        self.assertEqual(self.run_it(merged()), ("true", ["deps", "dev"]))

    def test_any_other_push_is_checked_in_full(self):
        for name, answers in {
            "the files differ": merged(tree="t2"),
            "its checks failed": merged(run={"conclusion": "failure"}),
            "its checks were cancelled": merged(run={"conclusion": "cancelled"}),
            "its checks still run": merged(run={"status": "in_progress", "conclusion": None}),
            "it never ran": merged() | {RUNS: {"workflow_runs": []}},
            "it came from a fork": merged(pull={"head": {"sha": "head", "repo": {"full_name": "eve/web"}}}),
            "the fork is gone": merged(pull={"head": {"sha": "head", "repo": None}}),
            "another commit merged it": merged(pull={"merge_commit_sha": "other"}),
            "it isn't merged": merged(pull={"merged_at": None}),
            "nobody opened one": merged() | {"commits/main/pulls": []},
            "GitHub doesn't answer": {},
            "GitHub answers half": merged(missing=[RUNS]),
        }.items():
            with self.subTest(name):
                self.assertEqual(self.run_it(answers), ("false", []))

    def test_other_events_run_everything(self):
        for event in ("schedule", "workflow_dispatch"):
            self.assertEqual(self.run_it(merged(), event), ("false", []))

    def test_a_pull_request_leaves_out_what_it_cannot_affect(self):
        for files, skip in [
            (["README.md", "docs/a/b.png"], ["deps", "dev"]),
            (["src/a.ts", "README.md"], ["deps"]),
            (["package-lock.json"], []),
            (["tools/pages/package-lock.json"], []),
            ([{"filename": "docs/a.txt", "previous_filename": "src/a.txt"}], ["deps"]),
        ]:
            with self.subTest(files):
                self.assertEqual(self.changes(*files), ("false", skip))

    def test_an_unsure_pull_request_runs_everything(self):
        self.assertEqual(self.changes("README.md", count=2), ("false", []))
        self.assertEqual(self.changes(count=0), ("false", []))
        self.assertEqual(self.run_it({}, "pull_request", changed=1), ("false", []))

    def test_no_areas(self):
        self.assertEqual(self.run_it(merged(), areas=""), ("true", []))
        self.assertEqual(self.run_it({}, "pull_request", areas="", changed=1), ("false", []))

    def test_refuses_areas_it_cannot_read(self):
        for areas in ("dev", "dev:", "Dev x: *"):
            self.run_it(merged(), areas=areas, code=1)

    def test_every_job_that_can_be_left_out_survives_a_failed_scope(self):
        # Without !cancelled(), a failed scope skips the job, and GitHub counts
        # a skipped check as passed.
        jobs = yaml.safe_load((WORKFLOWS / "lint.yml").read_text())["jobs"]
        waiting = [job for job in jobs.values() if job.get("needs") == "scope"]
        self.assertEqual(len(waiting), 2)
        for job in waiting:
            self.assertEqual(job["if"], "${{ !cancelled() && needs.scope.outputs.tested != 'true' }}")
        jobs = yaml.safe_load((WORKFLOWS / "end-to-end.yml").read_text())["jobs"]
        for name in ("patch", "worker", "check"):
            self.assertIn("!cancelled()", jobs[name]["if"])


if __name__ == "__main__":
    unittest.main()
