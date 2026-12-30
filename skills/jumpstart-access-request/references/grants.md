# Grants and the access policy

The client's `infra/jumpstart.yaml` lists time-boxed access under `grants`,
one flow-style line per grant:

```yaml
grants:
  - { person: kim@acme.com, system: aws, scope: prod, role: admin, expires: "2026-12-07", ticket: OPS-12 }
```

One line per grant keeps the diff, `git blame` and the approval pointing at
exactly one grant: the apply checks each active grant by blaming its line and
reading the reviews of the PR that last changed it. A grant written across
several lines fails that check, and so does every apply after it.

| Field | Meaning |
| --- | --- |
| `person` | The grantee's email, as in `people`. Lowercase |
| `system` | `aws`, `github`, `cloudflare` or `google`. Missing means `aws` |
| `scope`, `role` | What they get; see below |
| `expires` | The last day the grant counts, UTC, quoted `"YYYY-MM-DD"` |
| `ticket` | The request's ticket, or its `request_id` when it has none |

## Scopes and roles

| system | scope | role |
| --- | --- | --- |
| `aws` | an environment under `environments`, or `shared`, `security`, `mgmt` (only scopes that have accounts) | a key of `aws.roles`: `admin`, `developer`, `readonly`, `audit`, `billing`, `view`. In `mgmt`, only `org-admins` can get `admin` once that team has members |
| `github` | a key of `github.repos`, or `org` for every managed repo | `read`, `triage`, `write`, `maintain`, `admin`; and `owner` with scope `org` only |
| `cloudflare` | `shared` | a key of `cloudflare.roles`: `admin`, `readonly`, `apps` |
| `google` | `org` | a key of `identity.admin_roles`: `super-admin`, `groups-admin`, `user-admin`, `help-desk`, `services-admin` |

GitHub grants need the person's `github` username in `people`.

## The access policy

`access_policy` (in the client's file, or Jumpstart's defaults when the
client has none) is an ordered list; the first rule whose `system`, `scope`
and `role` match the grant decides it. `"*"` matches anything and
`scope: protected` matches any environment with `protected: true`.

- `approvers`: teams whose members may approve. The grantee counts only
  when nobody else is in those teams.
- `approvals`: how many must approve the PR's latest commit (default 1).
- `max_days`: the latest allowed `expires` is today (UTC) plus this.

A grant that matches no rule, names an unknown person or target, or runs
longer than its rule allows fails the config's checks, so the PR's plan and
approval check fail with the reason. The portal shows only requests that
pass, so a refusal there usually means the config changed in between.

## After the PR

1. The `access / approval` check passes once enough approvers have approved
   the latest commit.
2. Merging applies the access stacks (identity, aws-sso, github,
   cloudflare) within minutes.
3. The first apply after `expires` (nightly at the latest) removes the
   access; a weekly PR deletes the expired line.
