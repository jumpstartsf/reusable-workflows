"""Cancels the plan and apply steps the way GitHub's runner does.

Takes the real scripts out of terraform-plan.yml and terraform-apply.yml, runs
them against stacks whose state sits in a small local server, and cancels them
halfway. A stack must never end up locked, or with resources its state doesn't
know. Needs terraform and PyYAML, and no cloud account:

    python3 -m unittest discover -s tests -v

What the runner does to a cancelled step (GitHub's "Workflow cancellation"
reference): SIGINT to the step's shell only, SIGTERM after 7.5 seconds, SIGKILL
2.5 seconds later. Then it runs the steps whose `if` still holds, and at the
end of the job kills every process the job left behind.
"""
import http.server
import json
import os
import pathlib
import re
import signal
import subprocess
import tempfile
import threading
import time
import unittest
import uuid

import yaml

WORKFLOWS = pathlib.Path(__file__).parent.parent / ".github" / "workflows"


def script(workflow, job, step):
    steps = yaml.safe_load((WORKFLOWS / workflow).read_text())["jobs"][job]["steps"]
    return next(s["run"] for s in steps if s.get("name") == step)


class State(http.server.BaseHTTPRequestHandler):
    """Terraform's http backend: state and lock per path."""

    states, locks, history = {}, {}, []
    slow_read, slow_write = {}, {}  # seconds, per path

    def log_message(self, *args):
        pass

    def answer(self, code, body=b""):
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def handle_any(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        stack = self.path.split("?")[0]
        self.history.append((self.command, stack))
        if self.command == "LOCK":
            if stack in self.locks:
                return self.answer(423, self.locks[stack])
            self.locks[stack] = body
        elif self.command == "UNLOCK":
            self.locks.pop(stack, None)
        elif self.command == "POST":
            time.sleep(self.slow_write.get(stack, 0))
            self.states[stack] = json.loads(body)
        elif self.command == "GET":
            time.sleep(self.slow_read.get(stack, 0))
            if stack not in self.states:
                return self.answer(404)
            return self.answer(200, json.dumps(self.states[stack]).encode())
        self.answer(200)

    do_GET = do_POST = do_LOCK = do_UNLOCK = handle_any


class Job:
    """One job on a runner: a folder of stacks, and steps that share it."""

    def __init__(self, server, stacks):
        self.id = uuid.uuid4().hex
        self.root = pathlib.Path(tempfile.mkdtemp(prefix="cancel-"))
        self.temp = self.root / "temp"
        self.temp.mkdir()
        self.summary_file = self.root / "summary.md"
        self.output = b""
        for name, code in stacks.items():
            folder = self.root / "infra" / name
            folder.mkdir(parents=True)
            (folder / "main.tf").write_text('terraform {\n  backend "http" {}\n}\n' + code)
            url = f"{server}/{self.id}/{name}"
            (folder / "backend.hcl").write_text(
                "".join(f'{k} = "{v}"\n' for k, v in {
                    "address": url, "lock_address": url, "unlock_address": url,
                    "lock_method": "LOCK", "unlock_method": "UNLOCK"}.items()))
        (self.temp / "stacks.txt").write_text("".join(f"{s}\n" for s in stacks))
        self.env = {
            **os.environ, "RUNNER_TRACKING_ID": self.id, "RUNNER_TEMP": str(self.temp),
            "GITHUB_STEP_SUMMARY": str(self.summary_file), "GITHUB_OUTPUT": str(self.root / "output"),
            "GITHUB_REF_NAME": "main", "INFRA_DIR": str(self.root / "infra"),
            "TF_IN_AUTOMATION": "true", "TF_INPUT": "false", "CHECKPOINT_DISABLE": "1",
            "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1",
            "ALLOW_DESTROY": "false", "ACCESS_REMOVAL_TYPES": "",
        }

    def step(self, run, cancel_when=None, **env):
        """Runs a step; cancels it as soon as cancel_when() is true."""
        file = self.temp / f"{uuid.uuid4().hex}.sh"
        file.write_text(run)
        with open(self.root / "log", "ab") as log:
            p = subprocess.Popen(["bash", "-e", str(file)], env={**self.env, **env}, stdout=log, stderr=log,
                                 stdin=subprocess.DEVNULL)
            if cancel_when:
                end = time.time() + 60
                while not cancel_when():
                    if p.poll() is not None or time.time() > end:
                        raise AssertionError("the step ended before it could be cancelled:\n" + self.log())
                    time.sleep(0.05)
                for sig, grace in ((signal.SIGINT, 7.5), (signal.SIGTERM, 2.5), (signal.SIGKILL, None)):
                    p.send_signal(sig)
                    try:
                        p.wait(grace)
                        break
                    except subprocess.TimeoutExpired:
                        pass
            return p.wait(120)

    def end(self):
        """The runner's last act: kill every process still carrying the job's ID."""
        killed = []
        for d in pathlib.Path("/proc").iterdir():
            try:
                if d.name.isdigit() and self.id.encode() in (d / "environ").read_bytes():
                    killed.append((d / "comm").read_text().strip())
                    os.kill(int(d.name), signal.SIGKILL)
            except OSError:
                pass
        time.sleep(0.2)
        return killed

    def log(self):
        return (self.root / "log").read_text(errors="replace")

    def summary(self):
        return self.summary_file.read_text() if self.summary_file.exists() else ""

    def locked(self):
        return [s for s in State.locks if s.startswith(f"/{self.id}/")]

    def calls(self, method):
        return [s for m, s in State.history if m == method and s.startswith(f"/{self.id}/")]

    def resources(self, stack):
        state = State.states.get(f"/{self.id}/{stack}", {"resources": []})
        return {r["name"]: r["instances"][0].get("status", "ok") for r in state["resources"] if r["instances"]}


QUICK = 'resource "terraform_data" "quick" {}\n'
SLOW = QUICK + """
resource "terraform_data" "slow" {
  depends_on = [terraform_data.quick]
  provisioner "local-exec" { command = "%s" }
}
resource "terraform_data" "after" { depends_on = [terraform_data.slow] }
"""


class Cancel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), State)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.plan = script("terraform-plan.yml", "plan", "Plan")
        cls.apply = script("terraform-apply.yml", "apply", "Plan and apply each stack")
        cls.stop = script("terraform-apply.yml", "apply", "Stop Terraform cleanly")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def job(self, stacks):
        return Job(f"http://127.0.0.1:{self.server.server_port}", stacks)

    def cancel_apply(self, job, when, grace="240"):
        job.step(self.apply, cancel_when=when)
        job.step(self.stop, JOB_STATUS="cancelled", GRACE_SECONDS=grace)
        self.assertNotIn("terraform", job.end(), job.log())

    def test_plan_never_locks(self):
        # Plans take no lock, so there is nothing to leave behind.
        job = self.job({"a": QUICK})
        folder = job.root / "infra" / "a"
        subprocess.run(["terraform", f"-chdir={folder}", "init", "-backend-config=backend.hcl"], env=job.env,
                       check=True, capture_output=True)
        self.assertEqual(job.step(self.plan, STACK="a", STACK_DIR=str(folder)), 0, job.log())
        self.assertIn("outcome=changes", (job.root / "output").read_text())
        self.assertEqual(job.calls("LOCK"), [])

    def test_apply_cancelled_while_applying(self):
        job = self.job({"a": SLOW % "sleep 60", "b": QUICK})
        self.cancel_apply(job, lambda: "Executing" in job.log())
        self.assertEqual(job.locked(), [], job.log())
        self.assertEqual(job.resources("a"), {"quick": "ok", "slow": "tainted"})
        self.assertEqual(job.resources("b"), {})
        self.assertIn("`a`: stopped while applying. Terraform saved its state", job.summary())
        self.assertIn("Not reached: `b`", job.summary())

    def test_apply_cancelled_while_planning(self):
        job = self.job({"a": QUICK, "b": QUICK})
        State.slow_read[f"/{job.id}/a"] = 3
        self.cancel_apply(job, lambda: job.calls("LOCK"))
        self.assertEqual(job.locked(), [], job.log())
        self.assertEqual(job.resources("a"), {}, "it went on to apply")
        self.assertIn("`a`: stopped while planning", job.summary())

    def test_apply_that_does_not_stop_is_reported(self):
        job = self.job({"a": SLOW % "sleep 60"})
        State.slow_write[f"/{job.id}/a"] = 20  # still saving when its time is up
        self.cancel_apply(job, lambda: "Executing" in job.log(), grace="4")
        self.assertIn("`a`: cut off while applying", job.summary())

    def test_apply_left_alone(self):
        job = self.job({"a": SLOW % "sleep 1", "b": QUICK})
        self.assertEqual(job.step(self.apply), 0, job.log())
        self.assertEqual(job.step(self.stop, JOB_STATUS="success", GRACE_SECONDS="240"), 0)
        self.assertEqual(job.end(), [])
        self.assertEqual(job.locked(), [])
        self.assertEqual(job.resources("a"), {"quick": "ok", "slow": "ok", "after": "ok"})
        self.assertEqual(job.summary(), "## Apply\n- ✅ `a`: applied\n- ✅ `b`: applied\n")

    def test_locked_stack_names_the_holder(self):
        job = self.job({"a": QUICK})
        State.locks[f"/{job.id}/a"] = json.dumps(
            {"ID": "1234", "Path": "a", "Operation": "OperationTypeApply", "Who": "runner@gone", "Version": "1.17.2",
             "Created": "2026-12-21T20:39:37Z", "Info": ""}).encode()
        self.assertEqual(job.step(self.apply.replace("-lock-timeout=5m", "-lock-timeout=0s")), 1)
        self.assertRegex(job.summary(), re.compile(r"plan failed.*locked.*1234.*runner@gone.*2026-12-21", re.S))


if __name__ == "__main__":
    unittest.main()
