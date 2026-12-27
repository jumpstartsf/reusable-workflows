"""Where the workflows that read jumpstart.yaml get the config module from.

They run each workflow's own "Find the config module" step: Jumpstart's repos on
GitHub pass, over HTTPS or with a deploy key over SSH, and nothing else does.
Every workflow that downloads the module can also be given that key.

    python3 -m unittest discover -s tests -v
"""
import os
import pathlib
import subprocess
import tempfile
import unittest

import yaml

from test_cancel import WORKFLOWS, script

FIND = {"access-review": "review", "drift-report": "report", "jumpstart-evidence": "evidence", "jumpstart-evidence-export": "export",
        "jumpstart-report": "report", "sandbox-cleanup": "cleanup"}
GOOD = ["git::https://github.com/jumpstartsf/modules.git//modules/config?ref=v1",
        "git::ssh://git@github.com/jumpstartsf/modules-pro.git//modules/config?ref=v1",
        "git::ssh://git@github.com/acme/modules.git//modules/config"]
BAD = ["git::ssh://git@evil.example/jumpstartsf/modules.git//modules/config?ref=v1",
       "git::ssh://root@github.com/jumpstartsf/modules.git//modules/config?ref=v1",
       "git::https://github.com/jumpstartsf/other.git//modules/config?ref=v1",
       "git::https://github.com.evil.example/a/modules.git//modules/config",
       "../../modules//modules/config"]


def found(workflow, source):
    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)
        stack = tmp / "infra" / "foundation" / "identity"
        stack.mkdir(parents=True)
        (stack / "main.tf").write_text(f'module "config" {{\n  source = "{source}"\n}}\n')
        out = tmp / "out"
        env = {**os.environ, "INFRA_DIR": str(tmp / "infra"), "GITHUB_OUTPUT": str(out)}
        subprocess.run(["bash", "-c", script(f"{workflow}.yml", FIND[workflow], "Find the config module")], env=env, capture_output=True, text=True)
        text = out.read_text() if out.exists() else ""
        return text.removeprefix("source=").strip()


class ModulesSource(unittest.TestCase):
    def test_takes_jumpstarts_repos_over_https_and_ssh(self):
        for workflow in FIND:
            for source in GOOD:
                with self.subTest(workflow=workflow, source=source):
                    self.assertEqual(found(workflow, source), source)

    def test_refuses_anything_else(self):
        for workflow in FIND:
            for source in BAD:
                with self.subTest(workflow=workflow, source=source):
                    self.assertEqual(found(workflow, source), "")

    def test_every_download_can_use_the_key(self):
        for path in sorted(WORKFLOWS.glob("*.yml")):
            # The module tests run inside the modules' own repo.
            if path.name == "terraform-module-test.yml":
                continue
            flow = yaml.safe_load(path.read_text())
            for name, job in flow["jobs"].items():
                steps = job.get("steps") or []
                init = next((n for n, s in enumerate(steps) if "terraform -chdir" in s.get("run", "") and " init " in s["run"]), None)
                if init is None:
                    continue
                with self.subTest(workflow=path.name, job=name):
                    # YAML reads the key `on` as true.
                    self.assertIn("modules_ssh_key", flow[True]["workflow_call"]["secrets"])
                    key = next((n for n, s in enumerate(steps) if s.get("name") == "Jumpstart modules key"), None)
                    self.assertIsNotNone(key)
                    self.assertLess(key, init)


if __name__ == "__main__":
    unittest.main()
