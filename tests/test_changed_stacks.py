"""Which stacks a pull request's plan leaves out (terraform-plan's changed_only).

They run the workflow's own steps on a merge commit. Terraform is a stand-in
that gives jumpstart.yaml back as the config module's values.

    python3 -m unittest discover -s tests -v
"""
import json
import os
import pathlib
import subprocess
import tempfile
import unittest

from test_cancel import script
from test_plan_sources import git, write

SOURCE = "git::https://github.com/jumpstartsf/modules.git//modules/config?ref=v1.40.5"
CONFIG = f'module "config" {{\n  source      = "{SOURCE}"\n  config_file = "${{path.root}}/../../jumpstart.yaml"\n}}\n'
TERRAFORM = """#!/usr/bin/env python3
import json, pathlib, sys
folder = pathlib.Path(sys.argv[1].removeprefix("-chdir="))
values = json.loads((folder / "jumpstart.yaml").read_text())
if values.get("broken"):
    sys.exit("Error: broken")
if sys.argv[2] == "show":
    print(json.dumps({"output_changes": {"config": {"after": values, "after_unknown": False}}}))
"""
BASE = {"runners": {"machines": {"desktop": 1}}, "apps": {"sites": {"app": {"host": "a"}}}, "tags": {"org": "x"}}
STACKS = {
    "a/github": CONFIG + "# See README.md and ../x.\nmachines = module.config.runners.machines\n",
    "a/sites": CONFIG + 'hosts = module.config.apps.sites["app"].host\ntags = module.config.tags\n',
    "a/alone": 'issuer = "token.actions.githubusercontent.com"\n',
}


class ChangedStacks(unittest.TestCase):
    def pick(self, change, stacks=None, settings=BASE):
        """The stacks planned when a pull request changes these files (None deletes one)."""
        stacks = {**STACKS, **(stacks or {})}
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            repo = tmp / "repo"
            repo.mkdir()
            (tmp / "terraform").write_text(TERRAFORM)
            (tmp / "terraform").chmod(0o755)
            git(repo, "init", "-qb", "main")
            write(repo, {"infra/jumpstart.yaml": json.dumps(settings), "ci.yml": "", "infra/a/github/notes.md": "",
                         **{f"infra/{s}/main.tf": text for s, text in stacks.items()}})
            git(repo, "commit", "-qm", "base")
            git(repo, "checkout", "-qb", "change")
            write(repo, {path: json.dumps(text) if isinstance(text, dict) else text for path, text in change.items()})
            git(repo, "commit", "-qm", "change")
            git(repo, "checkout", "-q", "main")
            git(repo, "merge", "-q", "--no-ff", "-m", "merge", "change")
            r = subprocess.run(["bash", "-c", script("terraform-plan.yml", "stacks", "Pick the stacks this can change")], cwd=repo, capture_output=True, text=True, env={
                "PATH": f"{tmp}:{os.environ['PATH']}", "RUNNER_TEMP": str(tmp), "GITHUB_OUTPUT": str(tmp / "output"), "INFRA_DIR": "infra", "STACKS": json.dumps(list(stacks))})
            self.assertEqual(r.returncode, 0, r.stderr)
            out = {k: json.loads(v) for k, v in (l.split("=", 1) for l in (tmp / "output").read_text().splitlines())}
            self.assertEqual(sorted(out["list"] + out["skipped"]), sorted(stacks))
            return out["list"]

    def test_only_the_stack_whose_folder_differs(self):
        self.assertEqual(self.pick({"infra/a/alone/main.tf": "x = 1\n"}), ["a/alone"])

    def test_only_the_stacks_whose_settings_differ(self):
        for settings, expected in (({"runners": {"machines": {"desktop": 3}}}, ["a/github"]),
                                   ({"apps": {"sites": {"app": {"host": "b"}}}}, ["a/sites"]),
                                   # An index isn't followed, so all of apps.sites counts.
                                   ({"apps": {"sites": {"app": {"host": "a"}, "new": {}}}}, ["a/sites"]),
                                   ({"runners": {}, "tags": {}}, ["a/github", "a/sites"])):
            with self.subTest(settings=settings):
                self.assertEqual(self.pick({"infra/jumpstart.yaml": {**BASE, **settings}}), expected)

    def test_one_is_always_planned(self):
        for change in ({"ci.yml": "x"}, {"infra/a/github/notes.md": "x"}, {"infra/jumpstart.yaml": {**BASE, "unused": 1}}):
            with self.subTest(change=change):
                self.assertEqual(self.pick(change), ["a/github"])

    def test_settings_that_cannot_be_compared(self):
        self.assertEqual(self.pick({"infra/jumpstart.yaml": {**BASE, "broken": 1}}), ["a/github", "a/sites"])
        self.assertEqual(self.pick({"infra/jumpstart.yaml": BASE}, settings={**BASE, "broken": 1}), ["a/github", "a/sites"])

    def test_what_it_cannot_tell_is_planned(self):
        odd = {
            "another file": 'x = file("${path.module}/../../jumpstart.yaml")\n',
            "a shared module": 'module "m" {\n  source = "../../shared"\n}\n',
            "a workflow": 'x = file(".github/workflows/ci.yml")\n',
            "a comment in a heredoc": 'x = <<E\n# ${file("../../y")}\nE\n',
            "its own config module": CONFIG.replace("jumpstartsf", "acme"),
            "another client's settings": CONFIG.replace("/../../", "/../"),
            "more given to the config module": CONFIG.replace("}\n", '  defaults_file = "x"\n}\n'),
        }
        for what, text in odd.items():
            with self.subTest(what):
                self.assertEqual(self.pick({"ci.yml": "x"}, {"a/odd": text}), ["a/odd"])

    def test_every_setting_when_a_stack_passes_them_all_on(self):
        self.assertEqual(self.pick({"infra/jumpstart.yaml": {**BASE, "unused": 1}}, {"a/all": CONFIG + "x = module.config\n"}), ["a/all"])

    def test_only_on_a_merge_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = pathlib.Path(tmp)
            git(repo, "init", "-q")
            write(repo, {"a": "1"})
            git(repo, "commit", "-qm", "one")
            subprocess.run(["bash", "-c", script("terraform-plan.yml", "stacks", "Settings changed")], cwd=repo, check=True, capture_output=True,
                           env={"PATH": os.environ["PATH"], "GITHUB_OUTPUT": str(repo / "output"), "CONFIG": "infra/jumpstart.yaml"})
            self.assertFalse((repo / "output").exists())


if __name__ == "__main__":
    unittest.main()
