#!/usr/bin/env python3
"""Turns a Jumpstart access request into one grant line in infra/jumpstart.yaml.

  grant.py parse ISSUE_BODY_FILE           print the request as JSON, or exit 2 with the reason
  grant.py apply REQUEST_JSON CONFIG       add or extend the grant line in CONFIG; print what changed

Deterministic on purpose: the agent decides what to do with the result, but
the line itself is always written the same way. Needs PyYAML (pip install pyyaml).
"""
import json
import re
import sys
from datetime import date

try:
    import yaml
except ImportError:
    sys.exit("PyYAML is required: pip install pyyaml")

FENCE = re.compile(r"^```yaml[ \t]+access-request[ \t]*\n(.*?)^```[ \t]*$", re.M | re.S)
SYSTEMS = {"aws", "github", "cloudflare", "google"}
TOKEN = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")          # scope, role
TICKET = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,63}$")
EMAIL = re.compile(r"^[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}$")
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TOP = re.compile(r"^[A-Za-z_][\w-]*\s*:")
GRANT_LINE = re.compile(r"^(\s+)-\s*\{.*\}\s*(#.*)?$")


def fail(reason):
    print(json.dumps({"ok": False, "reason": reason}))
    sys.exit(2)


def parse(body_file):
    blocks = FENCE.findall(open(body_file, encoding="utf-8").read())
    if len(blocks) != 1:
        fail(f"expected exactly one ```yaml access-request block, found {len(blocks)}")
    try:
        r = yaml.safe_load(blocks[0])
    except yaml.YAMLError as e:
        fail(f"the request block is not valid YAML: {e}")
    if not isinstance(r, dict):
        fail("the request block is not a mapping")
    req = {
        "request_id": str(r.get("request_id", "")).strip(),
        "requester": str(r.get("requester", "")).strip().lower(),
        "requested_at": str(r.get("requested_at", "")).strip(),
        "system": str(r.get("system", "")).strip(),
        "scope": str(r.get("scope", "")).strip(),
        "role": str(r.get("role", "")).strip(),
        "expires": str(r.get("expires", "")).strip(),
        "ticket": str(r.get("ticket") or "").strip(),
        "justification": str(r.get("justification") or "").strip(),
        "approvers": [str(t) for t in (r.get("approvers") or []) if TOKEN.match(str(t))],
    }
    problems = []
    if not TICKET.match(req["request_id"]):
        problems.append("request_id must be letters, digits, . _ / -")
    if not EMAIL.match(req["requester"]):
        problems.append("requester must be an email address")
    if req["system"] not in SYSTEMS:
        problems.append(f"system must be one of {', '.join(sorted(SYSTEMS))}")
    if not TOKEN.match(req["scope"]) or not TOKEN.match(req["role"]):
        problems.append("scope and role must be lowercase letters, digits and dashes")
    if not DAY.match(req["expires"]):
        problems.append("expires must be YYYY-MM-DD")
    else:
        try:
            if date.fromisoformat(req["expires"]) < date.today():
                problems.append("expires is in the past")
        except ValueError:
            problems.append("expires is not a real date")
    if req["ticket"] and not TICKET.match(req["ticket"]):
        problems.append("ticket must be letters, digits, . _ / -")
    if problems:
        fail("; ".join(problems))
    print(json.dumps({"ok": True, "request": req}))


def grant_line(req, indent="  "):
    ticket = req["ticket"] or req["request_id"]
    return (f'{indent}- {{ person: {req["requester"]}, system: {req["system"]}, scope: {req["scope"]}, '
            f'role: {req["role"]}, expires: "{req["expires"]}", ticket: {ticket} }}')


def apply(req_file, config):
    req = json.load(open(req_file, encoding="utf-8"))
    req = req.get("request", req)
    text = open(config, encoding="utf-8").read()
    data = yaml.safe_load(text) or {}
    lines = text.splitlines()

    people = {str(p.get("email", "")).lower(): p for p in (data.get("people") or []) if isinstance(p, dict)}
    person = people.get(req["requester"])
    if person is None:
        fail(f"{req['requester']} is not in people in {config}")
    if str(person.get("status", "active")) != "active":
        fail(f"{req['requester']} is suspended")
    if req["system"] == "github" and not person.get("github"):
        fail(f"{req['requester']} has no github username in people, so GitHub can't be granted")

    start = next((i for i, l in enumerate(lines) if re.match(r"^grants\s*:", l)), None)
    if start is None:
        fail(f"{config} has no top-level grants key")
    end = next((i for i in range(start + 1, len(lines)) if TOP.match(lines[i])), len(lines))
    head = lines[start].split("#", 1)[0].strip()
    if head != "grants:" and not re.fullmatch(r"grants\s*:\s*\[\s*\]", head):
        fail("grants must be a block list, one flow-style line per grant")

    existing = None
    indent = "  "
    for i in range(start + 1, end):
        m = GRANT_LINE.match(lines[i])
        if not m:
            if lines[i].strip() and not lines[i].strip().startswith("#"):
                fail(f"line {i + 1} under grants isn't a one-line grant; fix the file by hand first")
            continue
        indent = m.group(1)
        g = (yaml.safe_load(lines[i].strip()) or [{}])[0]
        same = (str(g.get("person", "")).lower() == req["requester"] and str(g.get("system", "aws")) == req["system"]
                and str(g.get("scope")) == req["scope"] and str(g.get("role")) == req["role"])
        if same:
            existing = (i, str(g.get("expires")))

    new = grant_line(req, indent)
    if existing and existing[1] >= req["expires"]:
        print(json.dumps({"ok": True, "action": "unchanged", "reason": f"already granted until {existing[1]}", "line": existing[0] + 1}))
        return
    if existing:
        lines[existing[0]] = new
        lapsed = existing[1] < date.today().isoformat()
        action, number = ("renewed" if lapsed else "extended"), existing[0] + 1
    else:
        if head != "grants:":
            lines[start] = "grants:"
        last = max([i for i in range(start, end) if GRANT_LINE.match(lines[i])] or [start])
        lines.insert(last + 1, new)
        action, number = "added", last + 2
    with open(config, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + ("\n" if text.endswith("\n") else ""))
    print(json.dumps({"ok": True, "action": action, "line": number, "grant": new.strip()}))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "parse":
        parse(sys.argv[2])
    elif len(sys.argv) == 4 and sys.argv[1] == "apply":
        apply(sys.argv[2], sys.argv[3])
    else:
        sys.exit(__doc__)
