"""What a plan may run (terraform-plan), before anything signs in.

They run the workflow's own steps. The sources need terraform, and download
nothing: the modules that aren't in the repo are listed as Terraform lists them.

    python3 -m unittest discover -s tests -v
"""
import json
import os
import pathlib
import subprocess
import tempfile
import unittest

from test_cancel import script

JUMPSTART = "git::https://github.com/jumpstartsf/modules.git//modules/config?ref=v1"
# "get" lists modules.json as Terraform would.
TERRAFORM = """#!/usr/bin/env bash
mkdir -p "$STACK_DIR/.terraform/modules" && cp "$LISTING" "$STACK_DIR/.terraform/modules/modules.json"
"""


def git(repo, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args], cwd=repo, check=True, capture_output=True)


def write(repo, files):
    for path, text in files.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text)
    git(repo, "add", "-Af")


class Sources(unittest.TestCase):
    def check(self, modules=(), files=None, **env):
        """The step's exit code and output, and the CLI config it wrote."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            repo = tmp / "repo"
            (repo / "infra/a").mkdir(parents=True)
            (tmp / "bin").mkdir()
            (tmp / "bin/terraform").write_text(TERRAFORM)
            (tmp / "bin/terraform").chmod(0o755)
            (tmp / "list.json").write_text(json.dumps({"Modules": [{"Key": "", "Source": "", "Dir": "."}, *({"Key": k, "Source": s, "Dir": d} for k, s, d in modules)]}))
            git(repo, "init", "-q")
            write(repo, {"infra/a/main.tf": "", **(files or {})})
            r = subprocess.run(["bash", "-c", script("terraform-plan.yml", "plan", "Where modules and providers come from")], cwd=repo, capture_output=True, text=True, env={
                "PATH": f"{tmp}/bin:{os.environ['PATH']}", "RUNNER_TEMP": str(tmp), "GITHUB_ENV": str(tmp / "env"), "LISTING": str(tmp / "list.json"),
                "STACK_DIR": "infra/a", "OWNER": "acme", "MODULES": "", "PROVIDERS": "", **env})
            rc = tmp / "terraform.rc"
            return r.returncode, r.stdout + r.stderr, rc.read_text() if rc.exists() else ""

    def test_terraform_kept_on_the_machine(self):
        for workflow, job in (("terraform-plan.yml", "plan"), ("terraform-module-test.yml", "test")):
            for kept in (None, "1.16.0", "1.17.2"):
                with self.subTest(workflow=workflow, kept=kept), tempfile.TemporaryDirectory() as tmp:
                    tmp = pathlib.Path(tmp)
                    env = {"PATH": os.environ["PATH"], "VERSION": "1.17.2", "RUNNER_WORKSPACE": str(tmp / "_work/app"),
                           "GITHUB_PATH": str(tmp / "path"), "GITHUB_OUTPUT": str(tmp / "output")}
                    if kept:
                        env["JUMPSTART_TERRAFORM"] = str(tmp / "kept")
                        (tmp / "kept" / kept).mkdir(parents=True)
                        (tmp / "kept" / kept / "terraform").touch(0o755)
                    subprocess.run(["bash", "-c", script(workflow, job, "Terraform on this machine")], env=env, check=True)
                    self.assertEqual((tmp / "_work/.jumpstart/terraform-1.17.2").exists(), bool(kept))
                    found = kept == "1.17.2"
                    self.assertEqual([(tmp / f).read_text() if (tmp / f).exists() else "" for f in ("output", "path")],
                                     ["found=true\n", f"{tmp}/kept/1.17.2\n"] if found else ["", ""])

    def test_known_modules(self):
        for source in (JUMPSTART, JUMPSTART.replace("v1", "v1.20.3"), "git::ssh://git@github.com/jumpstartsf/modules-pro.git//modules/x?ref=v2",
                       "git::https://github.com/jumpstartsf/github-access-app.git//module?ref=v1.2.3",
                       "git::https://github.com/Acme/infra-modules.git//vpc?ref=main", "git::ssh://git@github.com/acme/modules.git"):
            with self.subTest(source=source):
                self.assertEqual(self.check([("m", source, ".terraform/modules/m"), ("m.child", "git::https://evil.example/x", ".terraform/modules/m.child")])[0], 0)

    def test_other_modules(self):
        for source in ("git::https://github.com/evil/modules.git?ref=v1", "git::https://github.com/acme-evil/modules.git", "git::https://github.com.evil.example/acme/x.git",
                       "git::https://github.com/acme/../evil/x.git", "https://evil.example/m.zip", "registry.terraform.io/terraform-aws-modules/vpc/aws",
                       # A fork's commit can be read through Jumpstart's own repo.
                       JUMPSTART.replace("ref=v1", "ref=" + "a" * 40), JUMPSTART.replace("?ref=v1", ""), JUMPSTART + "&depth=1"):
            with self.subTest(source=source):
                code, out, _ = self.check([("m", source, ".terraform/modules/m")])
                self.assertEqual(code, 1)
                self.assertIn("isn't a known source", out)
        self.assertEqual(self.check([("m", "registry.terraform.io/terraform-aws-modules/vpc/aws", "x")], MODULES="registry.terraform.io/terraform-aws-modules")[0], 0)
        self.assertEqual(self.check([("m", "registry.terraform.io/terraform-aws-modules-evil/vpc/aws", "x")], MODULES="registry.terraform.io/terraform-aws-modules")[0], 1)

    def test_a_module_in_the_repo_is_held_to_the_same(self):
        self.assertEqual(self.check([("m", "../../lib", "../../lib")])[0], 0)
        self.assertEqual(self.check([("m", "../../lib", "../../lib"), ("m.x", "git::https://evil.example/x", "x")])[0], 1)
        self.assertEqual(self.check([("m", "../../../lib", "../../../lib")])[0], 1)

    def test_files_that_run_commands(self):
        for path, text in (("infra/a/.terraform/providers/x", ""), ("infra/a/terraform.d/plugins/x", ""), ("aws.ini", "[default]\ncredential_process = ./x")):
            with self.subTest(path=path):
                self.assertEqual(self.check(files={path: text})[0], 1)
        self.assertEqual(self.check(files={"README.md": "credential_process"})[0], 0)

    def test_providers(self):
        _, _, config = self.check(PROVIDERS="datadog/datadog example.com/a/b")
        for name in ("registry.terraform.io/hashicorp/aws", "registry.terraform.io/datadog/datadog", "example.com/a/b"):
            self.assertIn(f'"{name}"', config)
        for name in ("hashicorp/external", "hashicorp/http"):
            self.assertNotIn(name, config)
        self.assertEqual(self.check(PROVIDERS='x/*"')[0], 1)

    def test_providers_a_runner_keeps(self):
        self.assertNotIn("filesystem_mirror", self.check(JUMPSTART_PROVIDERS="/not/there")[2])
        config = self.check(JUMPSTART_PROVIDERS="/tmp")[2]
        self.assertIn('path    = "/tmp"', config)
        # The same providers are allowed from both, and no others.
        mirror, direct = config.split("direct {")
        self.assertEqual(mirror.split("include = ")[1].split("\n")[0], direct.split("include = ")[1].split("\n")[0])


USES = 'module "a" {\n  source = "git::https://github.com/jumpstartsf/modules.git//modules/a?ref=%s"\n}\nmodule "b" {\n  source = "git::ssh://git@github.com/jumpstartsf/modules-pro.git//modules/b?ref=%s"\n}\n'


class ChangedByAnApp(unittest.TestCase):
    def run_step(self, change):
        with tempfile.TemporaryDirectory() as tmp:
            repo = pathlib.Path(tmp, "repo")
            repo.mkdir()
            git(repo, "init", "-q")
            write(repo, {"infra/jumpstart.yaml": "a: 1\n", "infra/a/main.tf": "# a\n", "infra/a/uses.tf": USES % ("v1", "v1.2.3")})
            git(repo, "commit", "-qm", "base")
            change(repo)
            git(repo, "add", "-Af")
            git(repo, "commit", "-qm", "change")
            r = subprocess.run(["bash", "-c", script("terraform-plan.yml", "stacks", "Terraform changed by an app")], cwd=repo, capture_output=True, text=True,
                               env={"PATH": os.environ["PATH"], "INFRA_DIR": "infra", "APP": "x[bot]", "GITHUB_STEP_SUMMARY": f"{tmp}/summary"})
            self.assertEqual(r.stderr, "")
            return r.returncode

    def test_settings_and_other_files_are_planned(self):
        self.assertEqual(self.run_step(lambda r: write(r, {"infra/jumpstart.yaml": "a: 2\n", "infra/README.md": "x", "services/api/main.go": "x"})), 0)

    def test_a_new_release_of_jumpstarts_modules_is_planned(self):
        self.assertEqual(self.run_step(lambda r: write(r, {"infra/a/uses.tf": USES % ("v1.3.0", "v1.3.0"), ".github/workflows/infra-plan.yml": "x"})), 0)
        for text in (USES % ("v1.3.0", "v1.3.0") + "# more\n", USES % ("main", "v1.3.0"), USES % ("a" * 40, "v1.3.0"),
                     (USES % ("v1.3.0", "v1.3.0")).replace("jumpstartsf/modules.git", "evil/modules.git"), (USES % ("v1.3.0", "v1.3.0")).replace("//modules/a?", "//modules/c?")):
            with self.subTest(text=text):
                self.assertEqual(self.run_step(lambda r: write(r, {"infra/a/uses.tf": text})), 1)
        self.assertEqual(self.run_step(lambda r: (r / "infra/a/uses.tf").chmod(0o755)), 1)
        self.assertEqual(self.run_step(lambda r: (r / "infra/a/uses.tf").unlink()), 1)

    def test_code_waits_for_a_person(self):
        def link(repo):
            (repo / "infra/jumpstart.yaml").unlink()
            (repo / "infra/jumpstart.yaml").symlink_to("/proc/self/environ")
        self.assertEqual(self.run_step(link), 1)
        for path in ("infra/a/main.tf", "infra/a/x.tftpl", "infra/a/jumpstart.yaml", "lib/x.tf", "lib/x.tf.json", 'lib/"x.tf', "infra/é.tf", "infra/a b\t.tf"):
            with self.subTest(path=path):
                self.assertEqual(self.run_step(lambda r: write(r, {path: "x"})), 1)


if __name__ == "__main__":
    unittest.main()
