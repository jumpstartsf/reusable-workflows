"""Runs security-fix's own script, with stand-ins for Trivy and cargo.

    python3 -m unittest tests.test_security_fix -v
"""
import json
import os
import pathlib
import subprocess
import tempfile
import unittest

from test_cancel import script

# Reports the versions the lock file holds: old is vulnerable, stuck always is.
TRIVY = r"""#!/usr/bin/env python3
import json, pathlib
packages = dict(l.split() for l in pathlib.Path("svc/Cargo.lock").read_text().splitlines())
flaws = {("tar", "1.0.0"): "1.0.5, 2.0.0", ("stuck", "1.0.0"): "2.0.0"}
print(json.dumps({"Results": [{"Target": "svc/Cargo.lock", "Type": "cargo",
    "Packages": [{"ID": f"{n}@{v}", "Name": n, "Version": v, "Relationship": "direct" if n == "parent" else "indirect",
                  "DependsOn": ["stuck@1.0.0"] if n == "parent" else []} for n, v in packages.items()],
    "Vulnerabilities": [{"VulnerabilityID": "CVE-" + n, "PkgID": f"{n}@{v}", "PkgName": n, "InstalledVersion": v, "FixedVersion": flaws[n, v],
                         "Severity": "HIGH"} for n, v in packages.items() if (n, v) in flaws]}]}))
"""
CARGO = """#!/usr/bin/env bash
echo "$*" >> "$HOME/calls"
if [ "$3" = tar@1.0.0 ]; then sed -i 's/tar 1.0.0/tar 1.0.5/' Cargo.lock; else exit 1; fi
"""


class Update(unittest.TestCase):
    def test_it_updates_what_it_can_and_names_the_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            for folder in ("bin", "repo/svc", "out"):
                (tmp / folder).mkdir(parents=True)
            for name, body in (("trivy", TRIVY), ("cargo", CARGO)):
                (tmp / "bin" / name).write_text(body)
                (tmp / "bin" / name).chmod(0o755)
            (tmp / "repo/svc/Cargo.lock").write_text("tar 1.0.0\nstuck 1.0.0\nparent 3.0.0\n")
            git = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *a], cwd=tmp / "repo", check=True, capture_output=True)
            git("init", "-q")
            git("add", ".")
            git("commit", "-q", "-m", "x")
            r = subprocess.run(["bash", "-e", "-c", script("security-fix.yml", "fix", "Fix")], cwd=tmp / "repo", capture_output=True, text=True, env={
                "PATH": f"{tmp}/bin:{os.environ['PATH']}", "HOME": str(tmp), "OUT": str(tmp / "out"), "TRIVY": "trivy",
                "GITHUB_STEP_SUMMARY": str(tmp / "summary")})
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            [group] = json.loads((tmp / "out/fixes.json").read_text())["groups"]
            self.assertEqual([(x["package"], x["from"], x["to"]) for x in group["fixed"]], [("tar", "1.0.0", "1.0.5")])
            self.assertEqual([x["package"] for x in group["left"]], ["stuck"])
            self.assertEqual(list(group["files"]), ["svc/Cargo.lock"])
            self.assertEqual((tmp / "calls").read_text().splitlines()[-1], "update --package parent@3.0.0")
            self.assertIn("| stuck | 1.0.0 | needs a person (2.0.0) |", (tmp / "summary").read_text())


if __name__ == "__main__":
    unittest.main()
