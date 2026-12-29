"""Runs container-build's and image-rescan's real scan steps against made-up
findings, with a stand-in for the scanner.

The rule: a pull request fails only on High and Critical vulnerabilities it
adds. Main fails on the ones a change added, and on one published later once it
has stayed for 2 days (Critical) or 7 days (High). Just before that, a build of
main patches system packages itself. One with no fix yet is never
reported (Trivy leaves it out); a secret in the image always fails. Needs bash,
jq and PyYAML:

    python3 -m unittest tests.test_scan_rule -v
"""
import base64
import hashlib
import json
import os
import pathlib
import re
import subprocess
import tarfile
import tempfile
import time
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


NOW = int(time.time())


class Step(unittest.TestCase):
    def run_step(self, code, out_dir, files, env, baseline=True, built=None, seen=None, worked_out=None, built_at=None):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            for folder in ("bin", "fake", "work", "temp/baseline", "temp/seen", "temp/image", f"temp/{out_dir}"):
                (tmp / folder).mkdir(parents=True)
            (tmp / "bin/docker").write_text(DOCKER)
            (tmp / "bin/docker").chmod(0o755)
            for name, value in {"dockerfile": report(), "sbom": {"parts": 1}, "main": report(), **files}.items():
                (tmp / f"fake/{name}.json").write_text(json.dumps(value))
            if baseline:
                (tmp / "temp/baseline/sbom.cdx.json").write_text("{}")
            with tarfile.open(tmp / "temp/image/image.tar", "w"):
                pass
            (tmp / "work/Dockerfile").write_text("FROM x\n")
            if worked_out:
                (tmp / "temp/worked-out").mkdir()
                (tmp / "temp/worked-out/fix.json").write_text(json.dumps(worked_out))
            if built_at:
                (tmp / "temp/baseline/built-at").write_text(f"{built_at}\n")
            for folder, since in (("baseline", built), ("seen", seen)):
                if since is not None:
                    (tmp / f"temp/{folder}/since.json").write_text(json.dumps(since))
            done = subprocess.run(
                ["bash", "-c", code], cwd=tmp / "work", capture_output=True, text=True,
                env={"PATH": f"{tmp}/bin:{os.environ['PATH']}", "FAKE": str(tmp / "fake"),
                     "OUT_DIR": str(tmp / "temp" / out_dir), "RUNNER_TEMP": str(tmp / "temp"),
                     "GITHUB_WORKSPACE": str(tmp / "work"), "TRIVY_IMAGE": "trivy", "SERVICE": "api", "GITHUB_SHA": "abc",
                     "GITHUB_STEP_SUMMARY": str(tmp / "summary"), "GITHUB_OUTPUT": str(tmp / "output"), **env})
            read = lambda name: (tmp / name).read_text() if (tmp / name).exists() else ""
            self.since = json.loads(read(f"temp/{out_dir}/since.json") or read("temp/seen/since.json") or "null")
            return done, read("summary"), read("output")


class ContainerBuild(Step):
    def scan(self, image, main=None, pull_request=True, baseline=True, fail_on="HIGH", dockerfile=None, patched=None, **since):
        files = {"image": image, "main": main or report(), "dockerfile": dockerfile or report()}
        done, summary, _ = self.run_step(
            script("container-build.yml", "scan", "Trivy"), "trivy-out", files,
            {"DOCKERFILE": "Dockerfile", "FAIL_ON": fail_on, "CACHE": "/tmp/trivy-cache",
             "ONLY_ADDED": str(pull_request).lower(), "ON_MAIN": str(not pull_request).lower(), "PATCHED": json.dumps(patched or {})}, baseline, **since)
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

    def test_main_fails_on_a_flaw_a_change_added(self):
        done, _ = self.scan(report([flaw("CVE-1", "openssl")]), pull_request=False)
        self.assertEqual(done.returncode, 1)
        self.assertEqual(self.since, {"CVE-1 openssl": 0})

    def test_main_keeps_failing_on_a_flaw_a_change_added(self):
        both = report([flaw("CVE-1", "openssl")])
        done, _ = self.scan(both, main=both, pull_request=False, built={"CVE-1 openssl": 0}, seen={"CVE-1 openssl": NOW})
        self.assertEqual(done.returncode, 1)
        self.assertEqual(self.since, {"CVE-1 openssl": 0})

    def test_a_flaw_published_since_the_last_build_gets_time_on_main(self):
        both = report([flaw("CVE-1", "left-pad", cls="lang-pkgs")])
        done, summary = self.scan(both, main=both, pull_request=False)
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn("or main stops deploying", done.stdout)
        self.assertIn("(fix by ", summary)
        self.assertAlmostEqual(self.since["CVE-1 left-pad"], time.time(), delta=120)

    def test_the_time_runs_from_when_it_was_first_seen(self):
        for severity, days, code in (("CRITICAL", 1.9, 0), ("CRITICAL", 2.1, 1), ("HIGH", 6.9, 0), ("HIGH", 7.1, 1)):
            both = report([flaw("CVE-1", "left-pad", severity)])
            old, new = {"CVE-1 left-pad": int(NOW - days * 86400)}, {"CVE-1 left-pad": NOW}
            for since in ({"built": old, "seen": new}, {"built": new, "seen": old}, {"seen": old}):
                with self.subTest(severity=severity, days=days, since=since):
                    done, _ = self.scan(both, main=both, pull_request=False, **since)
                    self.assertEqual(done.returncode, code, done.stdout)
                    self.assertEqual(self.since, old)

    def test_a_secret_fails_main_beside_a_flaw_with_time(self):
        both = report([flaw("CVE-1", "openssl")])
        done, _ = self.scan(report([flaw("CVE-1", "openssl")], secrets=["aws-key"]), main=both, pull_request=False)
        self.assertEqual(done.returncode, 1)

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


    def test_a_library_new_to_main_starts_its_fix_right_away(self):
        library, system = report([flaw("CVE-1", "tar", cls="lang-pkgs")]), report([flaw("CVE-1", "openssl")])
        starts = lambda image, on_main="true", built=None: "libraries=true" in self.run_step(
            script("container-build.yml", "scan", "Trivy"), "trivy-out", {"image": image, "main": image},
            {"FAIL_ON": "HIGH", "ONLY_ADDED": "false", "ON_MAIN": on_main, "DOCKERFILE": "Dockerfile", "PATCHED": "{}", "CACHE": "/tmp/trivy-cache"}, built=built)[2]
        self.assertTrue(starts(library))
        self.assertFalse(starts(library, built={"CVE-1 tar": NOW - 86400}))
        self.assertFalse(starts(library, on_main="false"))
        self.assertFalse(starts(system))

    def test_what_the_build_patched_is_kept_for_the_next_one(self):
        old = {"CVE-1 openssl": NOW - 8 * 86400}
        done, _ = self.scan(report(), main=report(), pull_request=False, patched=old)
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual(self.since, old)

    def test_a_pull_request_does_not_add_what_main_patched(self):
        """Its own image isn't patched, and main's parts list no longer has the flaw."""
        done, summary = self.scan(report([flaw("CVE-1", "openssl")]), main=report(), built={"CVE-1 openssl": NOW - 8 * 86400})
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn("(already on main)", summary)


class SystemPackages(Step):
    """Which system packages a build patches, only what the scan would stop main for,
    and when it works out a fix for the Dockerfile: right away, once."""

    def look(self, image, main=None, patch="overdue", fresh="false", baseline=True, **since):
        done, _, output = self.run_step(
            script("container-build.yml", "build", "System packages with a fix"), "patch", {"image": image, "main": main or report()},
            {"FAIL_ON": "HIGH", "PATCH": patch, "FRESH": fresh, "DOCKERFILE": "Dockerfile", "CACHE": "/tmp/trivy-cache"}, baseline, **since)
        self.assertEqual(done.returncode, 0, done.stderr)
        return dict(line.split("=") for line in output.split())

    def overdue(self, *args, **kwargs):
        return int(self.look(*args, **kwargs)["overdue"])

    def test_every_build_works_out_the_fix_for_what_it_finds(self):
        both = report([flaw("CVE-1", "openssl"), flaw("CVE-3", "zlib", "MEDIUM")])
        for since in ({}, {"built": {"CVE-1 openssl": NOW - 86400}}):
            self.assertEqual(self.look(both, main=both, **since), {"overdue": "0", "todo": "true"})
        self.assertEqual(self.look(report([flaw("CVE-3", "zlib", "MEDIUM")])), {"overdue": "0", "todo": "false"})

    def test_it_does_not_work_out_the_same_fix_again_within_a_day(self):
        both = report([flaw("CVE-1", "openssl")])
        last = {"at": NOW - 3600, "dockerfile": hashlib.sha256(b"FROM x\n").hexdigest(), "keys": ["CVE-1 openssl", "CVE-2 gone"]}
        for change, fresh, todo in (({}, "false", "false"), ({}, "true", "true"), ({"at": NOW - 90000}, "false", "true"),
                                    ({"dockerfile": "other"}, "false", "true"), ({"keys": ["CVE-2 gone"]}, "false", "true")):
            with self.subTest(change=change, fresh=fresh):
                self.assertEqual(self.look(both, main=both, fresh=fresh, worked_out={**last, **change})["todo"], todo)

    def test_it_waits_until_the_days_have_run_out(self):
        for severity, days, want in (("CRITICAL", 1.9, 0), ("CRITICAL", 2.1, 1), ("HIGH", 6.9, 0), ("HIGH", 7.1, 1)):
            both = report([flaw("CVE-1", "openssl", severity)])
            with self.subTest(severity=severity, days=days):
                self.assertEqual(self.overdue(both, main=both, seen={"CVE-1 openssl": int(NOW - days * 86400)}), want)

    def test_one_published_since_the_last_build_is_left_alone(self):
        both = report([flaw("CVE-1", "openssl")])
        self.assertEqual(self.overdue(both, main=both), 0)

    def test_it_patches_again_until_the_base_image_has_the_fix(self):
        built = {"CVE-1 openssl": NOW - 8 * 86400}
        self.assertEqual(self.overdue(report([flaw("CVE-1", "openssl")]), built=built), 1)
        self.assertEqual(self.overdue(report(), built=built), 0)

    def test_a_lost_parts_list_does_not_stop_main(self):
        self.assertEqual(self.overdue(report([flaw("CVE-1", "openssl")]), baseline=False), 1)

    def test_only_what_would_stop_the_deploy(self):
        both = report([flaw("CVE-3", "zlib", "MEDIUM"), flaw("CVE-1", "openssl")])
        self.assertEqual(self.overdue(both, main=both, built={"CVE-3 zlib": 1, "CVE-1 openssl": NOW}), 0)

    def test_always_patches_right_away(self):
        both = report([flaw("CVE-1", "openssl")])
        self.assertEqual(self.overdue(both, main=both, patch="always"), 1)


# Builds "work" unless $FAILS matches the Dockerfile. A scan finds what is in $LEFT.
BUILDER = r"""#!/usr/bin/env bash
case "$1 $2" in
  "buildx build") ! grep -qE "$FAILS" "${!#}/Dockerfile" ;;
  "buildx imagetools") echo "\"sha256:$(printf 'b%.0s' {1..64})\"" ;;
  *) case " $* " in *" --input "*) echo "$LEFT" ;; *) echo "$LEFT_IN_BASE" ;; esac ;;
esac
"""


class FixForTheDockerfile(unittest.TestCase):
    """The change to the Dockerfile that a pull request makes when the build had to patch."""

    def fix(self, dockerfile, fails="^$", left=(), left_in_base=("openssl",), family="debian", user="65532", packages=("openssl",)):
        found = lambda names: json.dumps({"Results": [{"Packages": [{"Name": "openssl", "Version": "2.0"}],
                                                       "Vulnerabilities": [{"VulnerabilityID": "CVE-1", "PkgName": n} for n in names]}]})
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            for folder in ("bin", "work/built"):
                (tmp / folder).mkdir(parents=True)
            (tmp / "bin/docker").write_text(BUILDER)
            (tmp / "bin/docker").chmod(0o755)
            (tmp / "Dockerfile").write_text(dockerfile)
            (tmp / "work/built/index.json").write_text(json.dumps({"manifests": [{"digest": "sha256:0"}]}))
            (tmp / "work/report.json").write_text(json.dumps({**report([flaw("CVE-1", p) for p in packages]), "Metadata": {
                "OS": {"Family": family, "Name": "13.1"}, "ImageConfig": {"config": {"User": user}}}}))
            done = subprocess.run(["bash", "-c", script("container-build.yml", "build", "Fix for the Dockerfile")], cwd=tmp, capture_output=True, text=True, env={
                "PATH": f"{tmp}/bin:{os.environ['PATH']}", "WORK": str(tmp / "work"), "DOCKERFILE": "./Dockerfile", "GITHUB_SHA": "abc",
                "PLATFORM": "linux/arm64", "BUILDER": "b", "CACHE": "/tmp/c", "TRIVY_IMAGE": "trivy", "GITHUB_STEP_SUMMARY": str(tmp / "summary"),
                "FAILS": fails, "LEFT": found(left), "LEFT_IN_BASE": found(left_in_base)})
            self.assertEqual(done.returncode, 0, done.stderr)
            groups = json.loads((tmp / "work/security-fix.json").read_text())["groups"]
        if not groups:
            return dockerfile, None
        [group] = groups
        text = base64.b64decode(group["files"].get("Dockerfile", "")).decode()
        self.assertEqual(bool(text), bool(group["fixed"]))
        return text, group

    def test_it_upgrades_the_packages_and_keeps_the_user(self):
        text, group = self.fix("FROM debian:13\nUSER 65532\n")
        self.assertTrue(text.startswith("FROM debian:13\nUSER 65532\n\n# jumpstart-security-fix start: openssl\n"))
        self.assertRegex(text, r"USER root\nRUN apt-get update[^#]*--only-upgrade[^#]* openssl [^#]*\nUSER 65532\n# jumpstart-security-fix end\n$")
        self.assertEqual([(r["package"], r["from"], r["to"]) for r in group["fixed"]], [("openssl", "1.0", "2.0")])
        self.assertNotIn("USER root", self.fix("FROM debian:13\n", user="")[0])

    def test_without_a_shell_another_stage_unpacks_them(self):
        text, _ = self.fix("# syntax=docker/dockerfile:1\nFROM go AS build\n\n# No shell.\nFROM distroless\nCMD x\n", fails="^RUN apt-get update .*install|only-upgrade")
        self.assertEqual(re.findall(r"^(?:FROM|# No|COPY|CMD|# syntax).*", text, re.M), [
            "# syntax=docker/dockerfile:1", "FROM go AS build", "FROM public.ecr.aws/docker/library/debian:13-slim AS jumpstart-security-fix", "# No shell.",
            "FROM distroless", "CMD x", "COPY --from=jumpstart-security-fix /fix/ /"])

    def test_a_pinned_base_moves_to_its_newest_image_when_that_has_the_fix(self):
        pinned = f"FROM debian:13@sha256:{'a' * 64}\n"
        self.assertEqual(self.fix(pinned, left_in_base=())[0], f"FROM debian:13@sha256:{'b' * 64}\n")
        self.assertIn("--only-upgrade", self.fix(pinned)[0])

    def test_a_later_fix_replaces_the_lines_of_an_earlier_one(self):
        once, _ = self.fix("FROM debian:13\n", packages=("zlib",))
        twice, _ = self.fix(once)
        self.assertEqual(twice.count("jumpstart-security-fix start"), 1)
        self.assertIn("start: openssl zlib\n", twice)

    def test_the_same_change_twice_is_none(self):
        for fails in ("^$", "only-upgrade"):  # with a shell and without
            once, _ = self.fix("FROM go AS build\n\nFROM debian:13\nCMD x\n\n", fails=fails)
            self.assertIsNone(self.fix(once, fails=fails)[1])
            again, _ = self.fix(once, fails=fails, packages=("zlib",))
            self.assertEqual(again.replace("openssl zlib", "openssl"), once)

    def test_it_says_when_nothing_works(self):
        text, group = self.fix("FROM debian:13\n", fails=".")
        self.assertEqual((text, [r["package"] for r in group["left"]]), ("", ["openssl"]))


class PatchWhen(unittest.TestCase):
    def test_only_on_main_unless_asked(self):
        for setting, on_main, want in (("overdue", "true", "overdue"), ("overdue", "false", ""), ("never", "true", "never"), ("never", "false", ""), ("always", "false", "always"), ("no", "true", None)):
            with self.subTest(setting=setting, on_main=on_main), tempfile.TemporaryDirectory() as tmp:
                done = subprocess.run(["bash", "-c", script("container-build.yml", "build", "Names")], capture_output=True, text=True, env={
                    "PATH": os.environ["PATH"], "GITHUB_OUTPUT": f"{tmp}/out", "SERVICE": "api", "PATCH": setting, "ON_MAIN": on_main,
                    "GITHUB_SHA": "a", "GITHUB_RUN_ID": "1", "GITHUB_RUN_ATTEMPT": "1"})
                if want is None:
                    self.assertEqual(done.returncode, 1)
                else:
                    self.assertIn(f"patch={want}\n", pathlib.Path(tmp, "out").read_text())


class ImageRescan(Step):
    def rescan(self, main, baseline=True, scheduled="true", **since):
        done, summary, output = self.run_step(
            script("image-rescan.yml", "scan", "Rescan"), "rescan", {"scan": main, "main": main},
            {"FAIL_ON": "HIGH", "SCHEDULED": scheduled}, baseline, **since)
        self.assertEqual(done.returncode, 0, done.stderr)
        return summary, output

    def test_it_leaves_out_an_image_built_in_the_last_day(self):
        flaws = report([flaw("CVE-1", "openssl")])
        self.assertEqual(self.rescan(flaws, built_at=NOW - 3600)[1], "")
        self.assertIn("rebuild=true", self.rescan(flaws, built_at=NOW - 90000)[1])
        self.assertIn("rebuild=true", self.rescan(flaws, built_at=NOW - 3600, scheduled="false")[1])

    def test_a_system_package_starts_a_rebuild(self):
        summary, output = self.rescan(report([flaw("CVE-1", "openssl")]))
        self.assertIn("rebuild=true", output)
        self.assertIn("libraries=0", output)
        self.assertIn("a rebuild", summary)

    def test_a_library_needs_a_person(self):
        _, output = self.rescan(report([flaw("CVE-2", "left-pad", cls="lang-pkgs")]))
        self.assertNotIn("rebuild=true", output)
        self.assertIn("libraries=1", output)

    def test_it_keeps_when_it_first_saw_one(self):
        old = int(NOW - 3 * 86400)
        flaws = report([flaw("CVE-1", "left-pad", cls="lang-pkgs"), flaw("CVE-2", "is-odd", cls="lang-pkgs")])
        _, output = self.rescan(flaws, seen={"CVE-1 left-pad": old, "CVE-9 gone": old})
        self.assertEqual(self.since["CVE-1 left-pad"], old)
        self.assertAlmostEqual(self.since["CVE-2 is-odd"], time.time(), delta=120)
        self.assertNotIn("CVE-9 gone", self.since)
        self.assertIn("until=on " + time.strftime("%Y-%m-%d", time.gmtime(old + 7 * 86400)), output)

    def test_one_a_change_added_already_blocks(self):
        _, output = self.rescan(report([flaw("CVE-1", "left-pad", cls="lang-pkgs")]), built={"CVE-1 left-pad": 0})
        self.assertIn("until=now", output)
        self.assertEqual(self.since, {})

    def test_nothing_to_do(self):
        _, output = self.rescan(report([flaw("CVE-3", "zlib", "MEDIUM")]))
        self.assertNotIn("rebuild=true", output)
        self.assertIn("libraries=0", output)

    def test_no_parts_list_builds_fresh(self):
        _, output = self.rescan(report(), baseline=False)
        self.assertIn("rebuild=true", output)


if __name__ == "__main__":
    unittest.main()
