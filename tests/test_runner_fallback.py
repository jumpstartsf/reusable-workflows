"""Runs runner-fallback.yml's script against a stand-in for `gh`.

A run is moved only when all it does is wait for one of the client's machines.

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

GH = r"""#!/usr/bin/env python3
import json, os, pathlib, subprocess, sys
state = pathlib.Path(os.environ["FAKE_GITHUB"])
run = json.loads(state.read_text())
args = sys.argv[2:]
jq = args[args.index("--jq") + 1] if "--jq" in args else "."
if "POST" in args:
    action = next(a for a in args if "/actions/runs/" in a).rsplit("/", 1)[1]
    left = [j for j in run["jobs"] if j["status"] != "completed"]
    run["did"].append(action if action == "cancel" or not left else f"{action} too early")
    run["status"] = "completed"
    state.write_text(json.dumps(run))
else:
    # As on GitHub, a cancelled run is completed before its jobs are.
    if run["did"] and args[0].partition("?")[0].endswith("/jobs"):
        if run["slow"]:
            run["slow"] -= 1
        else:
            for j in run["jobs"]:
                j["status"] = "completed"
        state.write_text(json.dumps(run))
    subprocess.run(["jq", "-r", jq], input=json.dumps(run), text=True, check=True)
"""

OWN, HOSTED = ["jumpstart-pc"], ["ubuntu-24.04"]


def job(status, labels):
    return {"status": status, "labels": labels}


class RunnerFallback(unittest.TestCase):
    def did(self, jobs, run_id="5", **run):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            gh = tmp / "gh"
            gh.write_text(GH)
            gh.chmod(0o755)
            state = tmp / "run.json"
            state.write_text(json.dumps({"status": "queued", "run_attempt": 1, "html_url": "u", "jobs": jobs, "did": [], "slow": 0, **run}))
            env = {**os.environ, "PATH": f"{tmp}{os.pathsep}{os.environ['PATH']}", "FAKE_GITHUB": str(state), "REPO": "acme/web",
                   "RUN_ID": run_id, "GH_TOKEN": "t", "GITHUB_STEP_SUMMARY": str(tmp / "summary.md")}
            done = subprocess.run(["bash", "-c", script("runner-fallback.yml", "move", "Run the waiting jobs again")], env=env, capture_output=True, text=True)
            return json.loads(state.read_text())["did"], done.returncode

    def test_moves_a_run_that_only_waits(self):
        jobs = [job("completed", HOSTED), job("queued", OWN), job("queued", HOSTED)]
        self.assertEqual(self.did(jobs), (["cancel", "rerun-failed-jobs"], 0))

    def test_waits_for_the_last_job_to_stop(self):
        self.assertEqual(self.did([job("queued", OWN), job("queued", OWN)], slow=2), (["cancel", "rerun-failed-jobs"], 0))

    def test_leaves_other_runs_alone(self):
        for name, jobs, run in [
            ("a job is running", [job("queued", OWN), job("in_progress", HOSTED)], {}),
            ("an approval is open", [job("queued", OWN), job("waiting", HOSTED)], {}),
            ("a machine took the job", [job("in_progress", OWN)], {}),
            ("it waits for GitHub", [job("queued", HOSTED)], {}),
            ("it is a second attempt", [job("queued", OWN)], {"run_attempt": 2}),
            ("it finished", [job("completed", OWN)], {"status": "completed"}),
        ]:
            with self.subTest(name):
                self.assertEqual(self.did(jobs, **run), ([], 0))

    def test_refuses_an_id_that_is_not_a_number(self):
        self.assertEqual(self.did([job("queued", OWN)], run_id="5/../6"), ([], 1))


class OwnMachines(unittest.TestCase):
    """The plan and check classes can be someone's own machine."""

    def test_a_job_that_can_sign_in_runs_there_only_for_a_pull_request(self):
        # A run on main can sign in to Google, which has no read-only sign-in.
        guarded = r"^\$\{\{ format\(github\.event_name == 'pull_request' && fromJSON\([^{}]*'\{\}'\)\.plan \|\| "
        found = []
        for path in sorted((pathlib.Path(__file__).parent.parent / ".github/workflows").glob("*.yml")):
            flow = yaml.safe_load(path.read_text())
            for name, job in flow["jobs"].items():
                runs_on = str(job.get("runs-on", ""))
                own = runs_on.count(").plan") + runs_on.count(").check")
                permissions = job.get("permissions", flow.get("permissions"))
                if not own or (isinstance(permissions, dict) and permissions.get("id-token") != "write"):
                    continue
                with self.subTest(f"{path.name}: {name}"):
                    found.append(path.name)
                    self.assertEqual(own, 1)
                    self.assertRegex(runs_on, guarded)
        self.assertEqual(found, ["terraform-plan.yml"])


if __name__ == "__main__":
    unittest.main()
