"""The dev-setup skill finds what a repo says about running it, and its files
fit together.

    python3 -m unittest tests.test_dev_setup -v
"""
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

import yaml

SKILL = pathlib.Path(__file__).parent.parent / "skills" / "dev-setup"
FILES = {
    "CONTRIBUTING.md": "See https://example.com/contributing\n",
    "AGENTS.md": "Never open a pull request with AI-written changes.\n",
    "go.mod": "module app\n\ngo 1.27.0\n",
    "main.go": 'package main\n\n//go:embed static/*\nvar pages embed.FS\n\nvar key = os.Getenv("APP_KEY")\n',
    ".gitignore": "static/\n",
    "Makefile": "DB := postgres://app@localhost/app\n",
    "gui/.travis.yml": "script: npm test\n",
    "gui/package.json": '{"scripts": {"build": "x", "test": "y"}, "engines": {"node": ">=16"}}',
    "gui/package-lock.json": "{}",
    "gui/yarn.lock": "",
    "docker-compose.yml": """services:
  db:
    image: postgres:12
    environment:
      POSTGRES_USER: app
      # a comment
      POSTGRES_PASSWORD: hunter2

    volumes: [db:/data]
  app:
    ports:
      - "5001:5001"
    environment:
      - APP_DB=host=db
""",
}


class Scan(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as repo:
            for name, text in FILES.items():
                path = pathlib.Path(repo, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
            subprocess.run(["git", "init", "-q", repo], check=True)
            cls.out = subprocess.run([sys.executable, SKILL / "scripts" / "scan.py", repo],
                                     check=True, capture_output=True, text=True).stdout

    def test_finds_what_is_there(self):
        for line in [
            "`AGENTS.md:1` Never open a pull request",
            "`CONTRIBUTING.md` is little more than a link",
            "`go.mod`: go 1.27.0",
            "`gui/package.json` scripts: build, test",
            "`gui/` has competing lock files: package-lock.json, yarn.lock",
            "`gui/.travis.yml` (not in the repo's root",
            "`docker-compose.yml`: postgres:12",
            "environment: POSTGRES_USER, POSTGRES_PASSWORD",
            "environment: APP_DB",
            "ports: 5001:5001",
            "Database address fixed to localhost: `Makefile:1`",
            "`main.go:3` embeds `static/`, which isn't in Git",
            "`APP_KEY`",
        ]:
            with self.subTest(line):
                self.assertIn(line, self.out)

    def test_never_prints_a_value(self):
        self.assertNotIn("hunter2", self.out)
        self.assertNotIn("host=db", self.out)


class Assets(unittest.TestCase):
    def test_scripts_are_executable_and_parse(self):
        for name in ["verify.sh", "bin/dev"]:
            path = SKILL / "assets" / "devcontainer" / name
            with self.subTest(name):
                self.assertTrue(os.access(path, os.X_OK))
                subprocess.run(["bash", "-n", path], check=True)

    def test_the_check_runs_the_script_the_skill_copies(self):
        workflow = yaml.safe_load((SKILL / "assets" / "dev-container.yml").read_text())
        self.assertEqual(workflow["permissions"], {"contents": "read"})
        self.assertIn(".devcontainer/verify.sh", workflow["jobs"]["verify"]["steps"][-1]["run"])

    def test_nothing_reaches_the_host(self):
        compose = yaml.safe_load((SKILL / "assets" / "devcontainer" / "compose.yaml").read_text())
        dev = compose["services"]["dev"]
        self.assertIn("no-new-privileges:true", dev["security_opt"])
        for port in dev["ports"]:
            self.assertTrue(port.startswith("127.0.0.1:"), port)
        for volume in dev["volumes"]:
            self.assertNotIn("docker.sock", volume)


if __name__ == "__main__":
    unittest.main()
