"""Releases through the client's own GitHub access service (release-publish.yml).

Runs the workflow's real script with a stand-in `aws` whose function answers what a
test says:

    python3 -m unittest tests.test_release_publish -v
"""
import json
import os
import pathlib
import re
import subprocess
import tempfile
import unittest

import yaml

FOLDER = pathlib.Path(__file__).parent.parent / ".github" / "workflows"
COMMIT = "a" * 40

AWS = r"""#!/usr/bin/env python3
import json, os, pathlib, sys
args = sys.argv[1:]
value = lambda name: args[args.index(name) + 1]
root = pathlib.Path(os.environ["ROOT"])
assert args[:2] == ["lambda", "invoke"] and value("--qualifier") == "live", args
event = json.loads(pathlib.Path(value("--payload").removeprefix("file://")).read_text())
(root / "call").write_text(json.dumps({
    "function": value("--function-name"), "event": event,
    "role": os.environ["AWS_ROLE_ARN"], "token": pathlib.Path(os.environ["AWS_WEB_IDENTITY_TOKEN_FILE"]).read_text().strip()}))
error = os.environ.get("ERROR")
refused = os.environ.get("REFUSED")
if os.environ.get("OLDER") and "proof" in event:
    refused = "This function doesn't take proof."
pathlib.Path(args[-1]).write_text(json.dumps({"errorMessage": error} if error else {"refused": refused} if refused else {"url": "https://github.test/release"}))
print("Unhandled" if error else "None")
"""
CURL = r"""#!/usr/bin/env bash
printf '{"value": "token-for-%s"}\n' "${@: -1:1}" | sed 's/-https.*audience=/-/'
"""


class Publish(unittest.TestCase):
    def publish(self, **env):
        root = pathlib.Path(tempfile.mkdtemp(prefix="publish-"))
        (root / "bin").mkdir()
        for name, code in (("aws", AWS), ("curl", CURL)):
            (root / "bin" / name).write_text(code)
            (root / "bin" / name).chmod(0o755)
        step, = yaml.safe_load((FOLDER / "release-publish.yml").read_text())["jobs"]["publish"]["steps"]
        run = subprocess.run(["bash", "-e", "-c", step["run"]], capture_output=True, text=True, timeout=60, env={
            **os.environ, "PATH": f"{root / 'bin'}:{os.environ['PATH']}", "ROOT": str(root), "GITHUB_OUTPUT": str(root / "output"),
            "GITHUB_STEP_SUMMARY": str(root / "summary"), "GITHUB_REPOSITORY": "acme/web", "GITHUB_RUN_ID": "1",
            "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "x", "ACTIONS_ID_TOKEN_REQUEST_URL": "https://token.test?a=b",
            "NAME": "aws-mgmt-github-access", "ACCOUNT_ID": "111122223333", "AWS_REGION": "us-west-2",
            "VERSION": "v1.2.3", "COMMIT": COMMIT, "HOTFIX": "", "MESSAGE": "", "MOVE_MAJOR": "false", **env})
        call = root / "call"
        output = root / "output"
        return run, json.loads(call.read_text()) if call.exists() else None, output.read_text() if output.exists() else ""

    def test_a_commit_of_main(self):
        run, call, output = self.publish()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(call, {
            "function": "aws-mgmt-github-access-tag-release-fn", "event": {"repository": "web", "tag": "v1.2.3", "commit": COMMIT, "proof": "token-for-github-access-app"},
            "role": "arn:aws:iam::111122223333:role/aws-mgmt-github-access-tag-release-job-role", "token": "token-for-sts.amazonaws.com"})
        self.assertEqual(output, "url=https://github.test/release\n")

    def test_a_hotfix_keeps_its_message(self):
        message = 'Hotfix-Of: v1.2.2\nPull-Request: #7\n\nWhy: "it\'s $(down)"'
        _, call, _ = self.publish(HOTFIX="7", MESSAGE=message)
        self.assertEqual(call["event"], {"repository": "web", "tag": "v1.2.3", "commit": COMMIT, "proof": "token-for-github-access-app", "hotfix": 7, "message": message})

    def test_a_library_moves_its_major_tag(self):
        _, call, _ = self.publish(MOVE_MAJOR="true")
        self.assertIs(call["event"]["move_major"], True)

    def test_an_older_service_that_takes_no_proof(self):
        run, call, output = self.publish(OLDER="1")
        self.assertEqual((run.returncode, call["event"]), (0, {"repository": "web", "tag": "v1.2.3", "commit": COMMIT}))
        self.assertEqual(output, "url=https://github.test/release\n")

    def test_says_why_it_was_refused(self):
        for how in ("REFUSED", "ERROR"):
            with self.subTest(how):
                run, _, output = self.publish(**{how: "v1.3.0 is newer than v1.2.3."})
                self.assertEqual((run.returncode, output), (1, ""))
                self.assertIn("v1.3.0 is newer than v1.2.3.", run.stderr)

    def test_a_value_that_is_not_one_calls_nothing(self):
        for bad in ({"VERSION": "v1"}, {"COMMIT": "main"}, {"HOTFIX": "7; id"}, {"NAME": "x/y"}, {"ACCOUNT_ID": ""}, {"AWS_REGION": "us west"}):
            with self.subTest(bad):
                run, call, _ = self.publish(**bad)
                self.assertEqual((run.returncode, call), (1, None))
                self.assertIn("::error::", run.stdout)

    def test_the_job_can_only_sign_in(self):
        job = yaml.safe_load((FOLDER / "release-publish.yml").read_text())["jobs"]["publish"]
        self.assertEqual(job["permissions"], {"id-token": "write"})
        self.assertEqual(re.findall(r"secrets\.(\w+)", json.dumps(job)), ["AWS_MGMT_ACCOUNT_ID"])


if __name__ == "__main__":
    unittest.main()
