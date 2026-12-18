# Changelog

From v1.2.0 on, each merge to `main` is released automatically and its notes
are on the GitHub release (README, "Releases and `v1`"). Callers use `@v1`.

## v1.2.0 to v1.4.0

- New `semver-release.yml` and `release.yml`: every commit on `main` that
  passes lint gets the next `vX.Y.Z` tag, a GitHub release, and moves `v1`.
  Callers move from `@latest` or a SHA to `@v1`.
- `release-tag.yml` reads `RELEASE_APP_PRIVATE_KEY` from the `release`
  environment and no longer declares a `release_app_private_key` secret,
  which came through empty. Callers in the same org pass `secrets: inherit`.
- `release-tag.yml` takes `tag` (default `true`). Clients, which call it from
  another org and so can't pass `secrets: inherit`, set `tag: false` and tag
  in their own `release` environment job (Jumpstart starter's `release.yml`).

## v1.1.0

- Trivy is pulled from `ghcr.io/aquasecurity/trivy`, same digest, instead
  of Docker Hub, whose pull limits were failing scans.
- `container-build` fails on fixable HIGH and CRITICAL vulnerabilities
  (was CRITICAL only), warns on fixable LOW and MEDIUM ones, and still
  never reports a vulnerability that has no fix yet.
- Runner classes: every job runs on the label its class (`light`,
  `terraform`, `docker`, `build`) has in the caller's `JUMPSTART_RUNNERS`
  repository variable, and on the `runner` input when the variable or the
  class is missing. `{0}` and `{1}` in a label become the run ID and attempt,
  for CodeBuild-hosted runners. No change for callers without the variable.

## v1.0.0 (`jumpstart-report.yml` and the license shipped in v1.1.0)

- New `jumpstart-report.yml`: the nightly Google and Cloudflare status report
  Jumpstart's console reads, written with the client's own read credentials
  as the artifact `jumpstart-report`. Does nothing for a `self-managed`
  client.
- `jumpstart-report.yml`: writes the report under `runner.temp`
  (`upload-artifact` refuses `..` paths), and signs Google's delegation JWT as
  the service account itself, so it needs no grant beyond what the identity
  stack already uses.
- Licensed under the Elastic License 2.0 (`LICENSE`).
- Name overrides: `ecs-deploy.yml` takes `role_name`, `ecr_repository`,
  `source_ecr_repository`, `task_family`, `container_name`, `cluster` and
  `ecs_service`; `terraform-plan.yml` and `terraform-apply.yml` take
  `role_name`. Empty keeps Jumpstart's names. Each is validated.
- `access-approval.yml`: on a pull request, the config module's source is
  read from the base branch, so a PR can no longer point the approval check
  at a module of its own (it could set its own approvers). A PR that changes
  the source gets a warning. A failed `init` now prints why.
- `terraform-plan.yml`, `terraform-apply.yml`, `access-approval.yml`: optional
  secret `modules_ssh_key`, a read-only deploy key for Jumpstart's private
  modules. Kept in `RUNNER_TEMP`, checked, and used with GitHub's published
  host keys only.
- Every workflow: `runner` input (`scan_runner` in `container-build`) for
  larger or self-hosted runners. `terraform-plan`, `terraform-apply` and
  `terraform-module-test`: every job has a timeout, the main one set by
  `timeout_minutes`.
- `terraform-plan`, `terraform-apply`: `aws_region` is validated. Role ARNs
  use the region's partition, so GovCloud regions work; China regions fail
  with a clear error.
- `terraform-plan`: the PR comment step edits only its own comments.
- `terraform-apply.yml`, `terraform-plan.yml`, `terraform-module-test.yml`:
  the loops that read exit codes now turn off `-e`. The runner starts
  `bash -e`, so `plan -detailed-exitcode` returning 2 (changes to make)
  ended the step before anything applied. Seen on Jumpstart's first infra
  apply.
- `terraform-module-test.yml`: a module that takes aliased providers
  (`configuration_aliases`) now validates. Before validate, each alias is
  declared in a temporary `zz_ci_validate_providers.tf`, removed before
  tests run. Terraform 1.17 otherwise fails with "Provider configuration
  not present" (seen on Jumpstart's `aws-log-archive`).
- `secret-scan.yml` (new): the required check `secrets / scan`. Scans every
  commit of a pull request, or a push to `main`, with gitleaks (release
  binary pinned by checksum) and the base branch's `.gitleaks.toml` and
  `.gitleaksignore`; lists `gitleaks:allow` lines for review; run by hand,
  scans the whole history. No credentials. This repo's `lint.yml` runs it
  too.
- Released infrastructure: `main` applies every stack except those of the
  environments that deploy from release tags; a release tag applies theirs.
  - `terraform-apply.yml`: new `skip_envs` and `only_envs`. A stack belongs
    to an environment when a path segment is its name (`envs/prod`,
    `services/api/prod`). `only_envs` runs only on a release tag. Applies
    queue per kind (`main`, or each release).
  - `terraform-plan.yml`: new `skip_envs`, `only_envs` and `ref`, for the
    release PR's plan of prod and nightly drift of prod at the latest
    release.
  - `release-tag.yml`: runs its checks on the release PR too, without the
    environment, app or tag, and outputs `plan_ref`. The check covers the
    infra apply (any workflow that calls `release-resolve.yml`).
  - Release script: hand runs named `... (partial)` aren't counted as a
    commit's run.
- Account IDs and region from GitHub variables: `aws_account_id` and
  `aws_region` in `terraform-plan`, `terraform-apply` and `ecs-deploy` (and
  `source_environment`, `source_account_id` in `ecs-deploy`) are now
  optional. Empty reads the job's GitHub environment variables
  (`AWS_ACCOUNT_ID`, `AWS_REGION`, `SOURCE_ENVIRONMENT`,
  `SOURCE_AWS_ACCOUNT_ID`) or the repository's `AWS_MGMT_ACCOUNT_ID` and
  `AWS_REGION`. Callers that pass them keep working.
- Releases: `main` deploys to the environments that deploy from `main`;
  release tags (`vX.Y.Z`) deploy to the rest with the image the source
  environment ran for that commit, never rebuilt.
  - `release-tag.yml` (new): after a reviewed PR to `release.yaml` merges,
    checks the version (semver, new, higher), the commit (on `main`) and
    every deploy workflow's run there, then tags with the release GitHub App
    and publishes a GitHub release with generated notes.
  - `release-resolve.yml` (new): finds the successful run on `main` that
    built a service at the tagged commit or before it, and outputs its
    image tag prefix.
  - `ecs-deploy.yml`: `artifact`, `digest` and `tag` are now optional. New
    `source_environment`, `source_account_id`, `source_tag_prefix` and
    `release` copy a released image from the source environment's ECR by
    digest.
- `terraform-plan.yml`: a Trivy scan of the client's Terraform and of
  `infra/` and `.github/` for secrets, in a job with no credentials; plans
  every `infra/` stack in parallel, one PR comment per stack (counts,
  destroys listed first, full plan folded); drift check with
  `fail_on_changes`. Read-only credentials only; fork PRs skipped.
- `terraform-apply.yml`: apply from `main` in the `infra` environment, in
  dependency order, one stack at a time. Stops on any destroy or replace
  unless run by hand with `allow_destroy`. Skips `foundation/bootstrap`.
- AWS sign-in through a GitHub OIDC token file renewed every two minutes:
  the management account through `AWS_ROLE_ARN`, each member account
  directly as its own `aws-<scope>-terraform-<plan|apply>-role`
  (`TF_VAR_ci_role`, `TF_VAR_oidc_token_file`). No
  `configure-aws-credentials`, no role chaining.
- `container-build.yml`: build once (OCI archive, GitHub layer cache), test
  that image with the caller's `test_command`, scan it with Trivy (fixable
  vulnerabilities, secrets, Dockerfile advice) and keep a CycloneDX SBOM.
- `ecs-deploy.yml`: no build. Pushes the built archive to the
  environment's ECR with its digest unchanged, verifies the digest, deploys
  by digest, and fails if ECS rolled back.
- `terraform-module-test.yml`: `fmt`, `validate`, `terraform test` and a
  Trivy scan of the modules, no credentials.
- `lint.yml`: actionlint and shellcheck on this repo.
- Caches: Docker layers (per service), Terraform providers (by lock file),
  Trivy's database (by day).
- `access-approval.yml`: the `access / approval` check. In PR mode it
  renders the PR's grants against the base branch's people, teams and
  `access_policy`, then counts approvals on the PR's latest commit from the
  approving teams, never the grantee. In main mode, before apply, it traces
  every active grant through `git blame` to an approved PR, and reports
  whether the push changed only access so the caller can apply just the
  access stacks. Fails closed.
- `access-cleanup.yml`: a weekly PR, opened as a GitHub App, that deletes
  lapsed grant lines.
- `terraform-apply.yml`: `access_removal_types`, deletes that only remove
  access no longer stop the apply and are listed apart in the summary; the
  `google_idp_client_secret` secret for the Cloudflare stack; the GitHub App
  key is passed to the provider as its contents (it was a path).
- `terraform-plan.yml`: the same GitHub App key fix.
- `skills/jumpstart-access-request`: the agent skill that turns an access
  portal request into a one-line grant PR.
- Every action pinned to a commit SHA: `actions/checkout` v7.0.1,
  `actions/cache` v6.1.0, `actions/upload-artifact` v7.0.2,
  `actions/download-artifact` v8.0.2, `hashicorp/setup-terraform` v4.0.1,
  `google-github-actions/auth` v3.0.0, `docker/setup-buildx-action` v4.4.1,
  `docker/build-push-action` v7.4.0,
  `actions/create-github-app-token` v3.4.0. Trivy 0.76.2 by image digest.
  Terraform 1.17.2.
