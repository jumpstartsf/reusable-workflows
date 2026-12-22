"""Runs container-build's and image-rescan's real scan steps against made-up
findings, with a stand-in for the scanner.

The rule: a pull request fails only on High and Critical vulnerabilities it
adds; main fails on any of them; one with no fix yet is never reported (Trivy
leaves it out); a secret in the image always fails. Needs bash, jq and PyYAML:

    python3 -m unittest tests.test_scan_rule -v
"""
import json
import os
import pathlib
import subprocess
import tempfile
import unittest

import yaml

WORKFLOWS = pathlib.Path(__file__).parent.parent / ".github" / "workflows"

# Answers `docker run ... trivy <image|config|sbom> ...` from files in $FAKE.
DOCKER = """#!/usr/bin/env bash
args=" $* "
case "$args" in
  *" sbom "*) name=main ;;
  *" config "*) name=dockerfile ;;
  *" cyclonedx "*) name=sbom ;;
  *) name=image ;;
esac
out="${args##*--output /out/}"; out="${out%% *}"
cat "$FAKE/$name.json" > "$OUT_DIR/$out"
"""


def script(workflow, job, step):
    steps = yaml.safe_load((WORKFLOWS / workflow).read_text())["jobs"][job]["steps"]
    return next(s["run"] for s in steps if s.get("name") == step)


def flaw(id, package, severity="HIGH", installed="1.0", cls="os-pkgs"):
    return {"cls": cls, "v": {"VulnerabilityID": id, "PkgName": package, "Severity": severity,
                              "InstalledVersion": installed, "FixedVersion": "2.0"}}


def report(flaws=(), secrets=()):
    results = [{"Target": f["cls"], "Class": f["cls"], "Vulnerabilities": [f["v"]]} for f in flaws]
    results += [{"Target": "/app/.env", "Secrets": [{"RuleID": s, "Severity": "HIGH", "Title": s, "StartLine": 1}]}
                for s in secrets]
    return {"Results": results}


class Step(unittest.TestCase):
    def run_step(self, code, out_dir, files, env, baseline=True):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            for folder in ("bin", "fake", "work", "temp/baseline", "temp/image", f"temp/{out_dir}"):
                (tmp / folder).mkdir(parents=True)
            (tmp / "bin/docker").write_text(DOCKER)
            (tmp / "bin/docker").chmod(0o755)
            for name, value in {"dockerfile": report(), "sbom": {"parts": 1}, "main": report(), **files}.items():
                (tmp / f"fake/{name}.json").write_text(json.dumps(value))
            if baseline:
                (tmp / "temp/baseline/sbom.cdx.json").write_text("{}")
            done = subprocess.run(
                ["bash", "-c", code], cwd=tmp / "work", capture_output=True, text=True,
                env={"PATH": f"{tmp}/bin:{os.environ['PATH']}", "FAKE": str(tmp / "fake"),
                     "OUT_DIR": str(tmp / "temp" / out_dir), "RUNNER_TEMP": str(tmp / "temp"),
                     "GITHUB_WORKSPACE": str(tmp / "work"), "TRIVY_IMAGE": "trivy", "SERVICE": "api",
                     "GITHUB_STEP_SUMMARY": str(tmp / "summary"), "GITHUB_OUTPUT": str(tmp / "output"), **env})
            read = lambda name: (tmp / name).read_text() if (tmp / name).exists() else ""
            return done, read("summary"), read("output")


class ContainerBuild(Step):
    def scan(self, image, main=None, pull_request=True, baseline=True, fail_on="HIGH", dockerfile=None):
        files = {"image": image, "main": main or report(), "dockerfile": dockerfile or report()}
        done, summary, _ = self.run_step(
            script("container-build.yml", "scan", "Trivy"), "trivy-out", files,
            {"DOCKERFILE": "Dockerfile", "FAIL_ON": fail_on, "CACHE": "/tmp/trivy-cache",
             "PULL_REQUEST": str(pull_request).lower()}, baseline)
        self.assertIn(done.returncode, (0, 1), done.stderr)
        self.assertNotIn("jq: error", done.stderr)
        return done, summary

    def test_a_flaw_already_on_main_only_warns_on_a_pull_request(self):
        both = report([flaw("CVE-1", "openssl")])
        done, summary = self.scan(both, main=both)
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn("::warning title=Trivy::1 fixable finding(s) at HIGH or above are already on main", done.stdout)
        self.assertIn("(already on main)", summary)

    def test_a_flaw_the_pull_request_adds_fails(self):
        done, _ = self.scan(report([flaw("CVE-1", "openssl"), flaw("CVE-2", "left-pad", cls="lang-pkgs")]),
                            main=report([flaw("CVE-1", "openssl")]))
        self.assertEqual(done.returncode, 1)
        self.assertIn("::error title=Trivy::1 vulnerability", done.stdout)

    def test_the_same_flaw_in_another_package_is_new(self):
        done, _ = self.scan(report([flaw("CVE-1", "libssl")]), main=report([flaw("CVE-1", "openssl")]))
        self.assertEqual(done.returncode, 1)

    def test_a_bump_that_keeps_the_flaw_is_not_new(self):
        done, _ = self.scan(report([flaw("CVE-1", "openssl", installed="1.1")]), main=report([flaw("CVE-1", "openssl")]))
        self.assertEqual(done.returncode, 0, done.stdout)

    def test_main_fails_on_any_fixable_flaw(self):
        both = report([flaw("CVE-1", "openssl")])
        done, summary = self.scan(both, main=both, pull_request=False)
        self.assertEqual(done.returncode, 1)
        self.assertNotIn("already on main", summary)

    def test_without_a_parts_list_everything_counts_as_new(self):
        both = report([flaw("CVE-1", "openssl")])
        done, _ = self.scan(both, main=both, baseline=False)
        self.assertEqual(done.returncode, 1)

    def test_a_secret_always_fails(self):
        done, _ = self.scan(report(secrets=["aws-key"]))
        self.assertEqual(done.returncode, 1)

    def test_lesser_flaws_and_dockerfile_advice_never_fail(self):
        advice = {"Results": [{"Target": "Dockerfile", "Misconfigurations": [
            {"ID": "DS-0002", "Severity": "HIGH", "Title": "root user"}]}]}
        for pull_request in (True, False):
            done, _ = self.scan(report([flaw("CVE-3", "zlib", "MEDIUM")]), pull_request=pull_request, dockerfile=advice)
            self.assertEqual(done.returncode, 0, done.stdout)
            self.assertIn("1 fixable finding(s) below HIGH", done.stdout)


class ImageRescan(Step):
    def rescan(self, main, baseline=True):
        done, summary, output = self.run_step(
            script("image-rescan.yml", "scan", "Rescan"), "rescan", {"scan": main, "main": main},
            {"FAIL_ON": "HIGH"}, baseline)
        self.assertEqual(done.returncode, 0, done.stderr)
        return summary, output

    def test_a_system_package_starts_a_rebuild(self):
        summary, output = self.rescan(report([flaw("CVE-1", "openssl")]))
        self.assertIn("rebuild=true", output)
        self.assertIn("libraries=0", output)
        self.assertIn("a rebuild", summary)

    def test_a_library_needs_a_person(self):
        _, output = self.rescan(report([flaw("CVE-2", "left-pad", cls="lang-pkgs")]))
        self.assertNotIn("rebuild=true", output)
        self.assertIn("libraries=1", output)

    def test_nothing_to_do(self):
        _, output = self.rescan(report([flaw("CVE-3", "zlib", "MEDIUM")]))
        self.assertNotIn("rebuild=true", output)
        self.assertIn("libraries=0", output)

    def test_no_parts_list_builds_fresh(self):
        _, output = self.rescan(report(), baseline=False)
        self.assertIn("rebuild=true", output)


if __name__ == "__main__":
    unittest.main()
