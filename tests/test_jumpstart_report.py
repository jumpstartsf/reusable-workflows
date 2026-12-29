"""What the nightly status report says about Cloudflare Pages.

Runs the real script out of jumpstart-report.yml against a made-up Cloudflare.
Needs PyYAML:

    python3 -m unittest tests.test_jumpstart_report -v
"""
import io
import json
import os
import pathlib
import tempfile
import unittest
import unittest.mock
import urllib.error

import yaml

WORKFLOW = pathlib.Path(__file__).parent.parent / ".github" / "workflows" / "jumpstart-report.yml"
STEPS = yaml.safe_load(WORKFLOW.read_text())["jobs"]["report"]["steps"]
SCRIPT = compile(next(s["run"] for s in STEPS if s.get("name") == "Report").split("<<'PY'\n", 1)[1].rsplit("PY\n", 1)[0], "jumpstart-report.yml", "exec")
PROJECTS = "/accounts/a1/pages/projects"


def deploy(environment, status, branch="main"):
    return {"environment": environment, "latest_stage": {"status": status}, "deployment_trigger": {"metadata": {"branch": branch}}, "created_on": "2026-03-01T00:00:00Z"}


def pages(web):
    """The report's Pages projects. web: path without its query -> result."""
    asked = []

    def urlopen(request, timeout=None):
        path, _, query = request.full_url.removeprefix("https://api.cloudflare.com/client/v4").partition("?")
        asked.append((path, query))
        if path not in web:
            raise urllib.error.HTTPError(request.full_url, 403, "no", {}, io.BytesIO())
        return io.BytesIO(json.dumps({"result": web[path], "result_info": {"total_pages": 1}}).encode())

    with tempfile.TemporaryDirectory() as temp:
        out = pathlib.Path(temp) / "report.json"
        env = {"REPO": "acme/infra", "SHA": "abc", "OUT": str(out), "CLOUDFLARE_API_TOKEN": "x", "CLOUDFLARE_ACCOUNT": "a1", "GOOGLE_SA_TOKEN": "", "GOOGLE_SIGN_IN": "skipped", "COMPLIANCE_SOURCE": ""}
        with unittest.mock.patch.dict(os.environ, env), unittest.mock.patch("urllib.request.urlopen", urlopen), unittest.mock.patch("builtins.print"):
            exec(SCRIPT, {"__name__": "report"})
        return json.loads(out.read_text())["cloudflare"]["pages"], asked


class Pages(unittest.TestCase):
    PROJECT = {"name": "web", "latest_deployment": deploy("preview", "success", "fix"), "canonical_deployment": deploy("production", "success")}

    def test_a_preview_does_not_hide_a_failed_production_deploy(self):
        found, asked = pages({PROJECTS: [self.PROJECT], f"{PROJECTS}/web/deployments": [deploy("production", "failure")]})
        self.assertEqual({k: found[0]["latest"][k] for k in ("environment", "branch", "status")}, {"environment": "production", "branch": "main", "status": "failure"})
        self.assertIn((f"{PROJECTS}/web/deployments", "env=production&per_page=1"), asked)

    def test_without_the_list_it_says_what_is_live(self):
        found, _ = pages({PROJECTS: [self.PROJECT]})
        self.assertEqual((found[0]["latest"]["environment"], found[0]["latest"]["status"]), ("production", "success"))

    def test_never_deployed(self):
        found, _ = pages({PROJECTS: [self.PROJECT], f"{PROJECTS}/web/deployments": []})
        self.assertIsNone(found[0]["latest"])


if __name__ == "__main__":
    unittest.main()
