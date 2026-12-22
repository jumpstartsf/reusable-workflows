# Agent guide: reusable-workflows

These workflows run in every client's repo with that client's AWS, Google,
GitHub and Cloudflare credentials, and clients call them `@v1`. A mistake
here reaches every client on their next run. Follow the `iac-devops` skill;
this file adds what is specific to this repo.

## Rules

- `v1` never breaks a caller. Add inputs only with defaults; never
  remove or rename an input or output; never make a job need a permission
  callers don't already grant. If a change can't meet that, put it in a new
  workflow file (`<name>-v2.yml`).
- Never put `${{ inputs.* }}`, `${{ github.event.* }}` or any other caller- or
  user-supplied value directly in a `run:` script. Pass it through `env:` and
  quote it (`"$NAME"`).
- Pin every action to a full commit SHA with its version in a comment
  (`uses: actions/checkout@<sha> # v7.0.1`). Pin container images by digest.
  Never use `trivy-action`, `setup-trivy`, or any scanner from a moving tag.
- Scan, build and test jobs get `contents: read` and nothing else: no
  `id-token`, no secrets in their environment.
- AWS sign-in is the OIDC token file pattern (see README, "How CI signs
  in"). Never add stored keys, and never chain roles through the management
  account to reach a member account.
- Grant the least permission per job. A reusable workflow can only reduce
  permissions.
- Expressions have no arithmetic. Do sums in the script.
- Names of AWS roles, repositories, clusters and services come from the
  `iac-devops` naming rules by default. A client with other names overrides
  them through optional inputs (`role_name`, `ecr_repository`, `cluster`, ...)
  that default to empty, meaning the derived name. Validate every override
  against the AWS name rules before using it.
- Checkout always uses `persist-credentials: false`.
- Write credentials (apply, deploy) only ever come from a GitHub environment
  that deploys from `main`, or, for an environment that deploys from release
  tags, from its own environment (`prod`, `infra-prod`), which accepts
  release tags only. Pull request jobs use read-only credentials.
- `skip_envs` and `only_envs` find an environment's stacks by path segment;
  in `terraform-apply`, `only_envs` must refuse any run that isn't on a tag.
  Keep the filter the same in `terraform-plan` and `terraform-apply`.
- Account IDs and regions come from inputs or, when empty, from the GitHub
  variables `AWS_ACCOUNT_ID`, `AWS_REGION`, `SOURCE_ENVIRONMENT`,
  `SOURCE_AWS_ACCOUNT_ID` and `AWS_MGMT_ACCOUNT_ID`. Validate the value
  (12 digits, a region name) before using it, and never rename a variable:
  Jumpstart's github stack sets them by these names.
- Any run can be cancelled at any moment (README, "Cancelling a run"). GitHub
  signals only the step's shell and kills it 10 seconds later. So: a plan
  takes no lock; an apply runs Terraform through `tf` and is stopped by the
  "Stop Terraform cleanly" step; a concurrency group whose waiting runs each
  matter sets `queue: max`; and a step that makes several changes in a row can
  be re-run after any of them. Add a test to `tests/` when you add a step that
  changes something.
- A pull request's scan fails only on what it adds, `main`'s on everything
  fixable. Compare against `main`'s parts list, never against a list a pull
  request could have written, and count everything as added when there is no
  list (`tests/test_scan_rule.py`).
- Images are built once, in `container-build`, and deployed by digest. Never
  add a build step to a deploy workflow.
- No step may run `terraform destroy`, `import` or `state` commands, or
  upload a JSON plan (it holds sensitive values in clear).
- `access-approval` fails closed: if it can't read a review, a PR or the
  config, the check fails and nothing applies. Never add a path that passes
  on an error, and never let a grantee's own approval count.
- `secret-scan` fails closed and never takes its rules from the pull
  request: the config and `.gitleaksignore` come from the base branch, and
  the checkout's `.gitleaksignore` is removed before scanning. Never print a
  finding's value, and escape file names in workflow commands (they come
  from the pull request). Bump the gitleaks version and its checksum
  together.
- Grow `access_removal_types` only with types whose delete takes access away
  and that config rebuilds at any time. Never a user, account, repo, zone or
  anything holding data.
- Releases never build. `release-resolve` and `release-tag` fail closed: a
  run that failed, was cancelled, is still running or can't be found stops
  the release. Both embed the same release script; change it in both and
  keep the copies identical. A run named `... (partial)` (a hand run of
  chosen infra stacks) never counts as a commit's run. Tags are created only with the release app's
  token, never `GITHUB_TOKEN` (its tags start no workflows), and the app's
  key only ever comes from the `release` environment.
- `skills/` is a release copy of skills from Jumpstart's agent-skills
  collection. Edit them there, with their evals, then copy the folder here
  without `evals/`.

## Before releasing

1. `pre-commit run --all-files` (gitleaks), `actionlint` and the tests
   (`python3 -m unittest discover -s tests`) pass (`actionlint` runs
   `shellcheck` on every script). Install the hook once per clone with
   `pre-commit install`.
2. Check callers against these definitions: copy the Jumpstart starter's
   `.github/workflows/` next to these files, rewrite `uses:` to
   `./.github/workflows/<file>.yml`, and run `actionlint` on the copy.
3. Dry-run changed scripts locally with stubs where possible (the token
   renewal, the Trivy summary and thresholds, the ECR digest checks, the
   plan and apply loops against a `terraform_data` stack, the release
   script against a stubbed runs API and a local git history).
4. `end-to-end.yml` runs `container-build` and `service-check` on the app in
   `tests/app`. Run any other changed workflow once on a sandbox client from
   the branch's commit SHA before merging: the merge releases it to every
   `@v1` caller.
5. Title the PR so the bump is right (`feat:` minor, `feat!:` major,
   anything else patch). `release.yml` tags `vX.Y.Z`, publishes the release
   and moves `v1`; never tag by hand.

## Keep in step

- The caller templates in the `modules` repo, `starter/.github/workflows/`,
  and the CI section of Jumpstart's `docs/plan.md` and `docs/runbook.md`.
- Jumpstart's config module (`modules/config`): role names, OIDC subjects
  and the deploy naming the workflows assume. The member-account provider
  pattern in `starter/infra/foundation/logs/main.tf` reads `TF_VAR_ci_role`
  and `TF_VAR_oidc_token_file`, which these workflows set.
- The input tables in `README.md`.
- Jumpstart's `docs/access-requests.md`: the grant line, the policy and the
  approval rules that `access-approval`, `access-cleanup` and the
  `jumpstart-access-request` skill implement.
- Lessons go into the `iac-devops` skill's `references/lessons.md`.
