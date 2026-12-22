# reusable-workflows

Reusable GitHub Actions workflows for Jumpstart clients. Jumpstart owns the
steps here; a client repo holds only short caller files that pass its own
values (service names, URLs). Account IDs and the region come from GitHub
environment and repository variables, which Jumpstart's github stack sets. Callers use `@v1`, so when
Jumpstart ships a fix, a security fix included, every client runs it on their
next run with nothing to change on their side.

| Workflow | What it does | Called from (client repo) |
| --- | --- | --- |
| [`terraform-plan.yml`](.github/workflows/terraform-plan.yml) | Scans the Terraform and the repo for secrets, and plans every `infra/` stack, one job per stack, with one PR comment per stack kept up to date. With `fail_on_changes`, reports drift. On a release PR, plans what the release will apply to prod | `infra-plan.yml`, `infra-nightly.yml`, `release.yml` |
| [`terraform-apply.yml`](.github/workflows/terraform-apply.yml) | After a merge to `main`, plans and applies each stack except prod's in dependency order; on a release tag, prod's stacks. Stops on any destroy or replace unless a person allows it | `infra-apply.yml`, `infra-nightly.yml` |
| [`container-build.yml`](.github/workflows/container-build.yml) | Builds a service image once, then tests and scans that exact image. Outputs its digest | `deploy-<service>.yml` |
| [`service-check.yml`](.github/workflows/service-check.yml) | Runs a service's tests and the repo's Git hooks in the repo's own dev container, with its database beside it: the same commands and image as on a laptop | `deploy-<service>.yml`, before the build |
| [`image-rescan.yml`](.github/workflows/image-rescan.yml) | Every day, checks the images `main` last built for vulnerabilities published since, and starts a fresh build of the ones a rebuild can fix | `image-rescan.yml` |
| [`ecs-deploy.yml`](.github/workflows/ecs-deploy.yml) | Pushes the built image into one environment's ECR with its digest unchanged, or for a release copies the image the source environment ran, then deploys it by digest and waits (fails on rollback) | `deploy-<service>.yml`, once per environment |
| [`release-resolve.yml`](.github/workflows/release-resolve.yml) | For a release tag, finds the run on `main` that built, tested and deployed the service (or applied the infra) at that commit, so the release deploys that image, and refuses if it failed | `deploy-<service>.yml` and `infra-apply.yml`, on release tags |
| [`release-tag.yml`](.github/workflows/release-tag.yml) | On a PR to `release.yaml`, checks the release can go. After the reviewed PR merges, checks every service and the infra apply passed on `main` at that commit, then tags it with the release app and publishes a GitHub release | `release.yml` |
| [`semver-release.yml`](.github/workflows/semver-release.yml) | On each commit to `main`, tags the next `vX.Y.Z` from the commit messages, publishes a GitHub release and moves the major tag (`v1`) with the release app | Jumpstart's `modules` and this repo's `release.yml` |
| [`terraform-module-test.yml`](.github/workflows/terraform-module-test.yml) | `fmt`, `validate`, `terraform test` and a Trivy scan across a repo of modules. No cloud credentials | `modules`' and Jumpstart's own `ci.yml` |
| [`access-approval.yml`](.github/workflows/access-approval.yml) | The `access / approval` check: each new grant in `jumpstart.yaml` needs approvals from the teams its `access_policy` rule names. Before apply, checks every active grant on `main` again and says whether the push changed only access | `infra-access.yml`, `infra-apply.yml`, `infra-nightly.yml` |
| [`access-cleanup.yml`](.github/workflows/access-cleanup.yml) | Opens a PR that deletes lapsed grant lines | `infra-access-cleanup.yml` |
| [`secret-scan.yml`](.github/workflows/secret-scan.yml) | Scans every commit in a pull request (or a push to `main`) for secrets with gitleaks, using the base branch's rules. The required check `secrets / scan` | `secrets.yml` |
| [`jumpstart-report.yml`](.github/workflows/jumpstart-report.yml) | Writes the nightly status report Jumpstart's console reads for Google (2-Step Verification, sign-ins, suspended users) and Cloudflare (zone TLS, HTTPS, HSTS, DNSSEC and Bot Fight Mode; tunnels, Pages projects and Access apps), with the client's own read credentials, and the SOC 2 grades of `jumpstart.yaml`, as the artifact `jumpstart-report`. Writes nothing when `jumpstart.mode` is `self-managed` | `infra-nightly.yml` |
| [`jumpstart-evidence.yml`](.github/workflows/jumpstart-evidence.yml) | Writes the SOC 2 evidence locker's nightly snapshot (access and the PR behind each grant, merged PRs with their reviews and checks, the SOC 2 grades, and the night's report) to the client's locked bucket, through an add-only role. Writes nothing when the locker is off | `infra-nightly.yml` |
| [`jumpstart-evidence-export.yml`](.github/workflows/jumpstart-evidence-export.yml) | The auditor export of the SOC 2 evidence locker: every snapshot from one day to another, with the date each stays locked until, an `index.csv` by Trust Services Criteria ID and a `pull_requests.csv`, as one artifact. Reads through the locker's read-only role | `infra-evidence-export.yml` |
| [`sandbox-cleanup.yml`](.github/workflows/sandbox-cleanup.yml) | Deletes old resources in people's sandbox accounts, after warning the owner in a GitHub issue, and writes what is in each as the artifact `jumpstart-sandbox`. Does nothing when the config has no cleanup | `sandbox-cleanup.yml` |
| [`access-review.yml`](.github/workflows/access-review.yml) | Opens the quarterly access review PR: everyone's AWS, GitHub, Cloudflare and Google admin access and grants from `jumpstart.yaml`, with what changed since the last review, for the `compliance.access_reviewers` teams to sign off by approving | `infra-access-review.yml` |
| [`runner-fallback.yml`](.github/workflows/runner-fallback.yml) | Runs a run's waiting jobs again on GitHub's runners when none of the client's own machines took them within 5 minutes. Jumpstart's monitoring API starts it | `runner-fallback.yml`, in every repo whose jobs can run on the client's machines |

The [`skills/`](skills/) folder holds agent skills that client workflows load
at run time, at the same tag: `jumpstart-access-request`, which the client's
`access-request.yml` uses to turn a portal request into a grants PR.

The caller templates are in [jumpstartsf/modules](https://github.com/jumpstartsf/modules)
under `starter/.github/workflows/`. Copy them into the client's repo with
`starter/infra/`.

## This repo must be public

GitHub lets a workflow in another org call a reusable workflow only when the
reusable workflow's repo is public. Sharing from a private repo works within
one org (or one enterprise) only. Clients each have their own org, so this
repo is public. Nothing in it is secret: every client value and credential
stays in the client's repo.

### Settings on this repo

It is public, and Jumpstart's github stack (`gh-org`, `auto_release: true`)
keeps these on:

- A tag ruleset on `v*`: only the `jumpstart-release` app may create,
  update or delete them.
- A branch ruleset on `main`: a pull request, passing `lint` and
  `secrets / scan`, no force pushes, no deletion.
- The `release` environment, deploying from `main` only, which holds the
  release app's key.

Also on, by hand: private vulnerability reporting (see
[SECURITY.md](SECURITY.md)). Check that
[Settings > Actions](https://github.com/jumpstartsf/reusable-workflows/settings/actions)
requires approval for outside contributors' pull requests, and that
[Settings > Code security](https://github.com/jumpstartsf/reusable-workflows/settings/security_analysis)
has secret scanning with push protection and Dependabot alerts on.

## Releases and `v1`

- Every commit on `main` that passes `lint` is released by
  [`release.yml`](.github/workflows/release.yml) with
  [`semver-release.yml`](.github/workflows/semver-release.yml): an immutable
  tag `vX.Y.Z`, a GitHub release with generated notes, and the major tag
  `v1` moved to it. No one tags by hand. A commit with `[skip release]` in
  its message waits for the next one.
- The bump comes from the commit messages (a squash merge's is the PR
  title): `feat:` is minor, a `!` after the type (`feat!:`) or a
  `BREAKING CHANGE:` line is major, anything else is a patch.
- Callers use `@v1` and get every 1.x release on their next run. `v1`
  never breaks a caller: inputs are only added, with defaults; no input or
  output is removed or renamed; no job asks callers for a new permission. A
  change that can't meet that is a major release (`v2`), and clients move to
  it by PR; `v1` stays where it was.
- A bad release is fixed forward by reverting on `main`, which releases the
  next patch. In a hurry, an org admin can move `v1` back to the previous
  tag.
- Only the release GitHub App may create `v*` tags or move `v1`: the tag
  rulesets let it bypass, and its key is a secret of the `release`
  environment, which deploys from `main` only. Whoever can move `v1`
  decides what runs with every client's AWS roles.
- A client that wants to review every change can pin a release tag or a
  commit SHA instead; they then take updates by PR.

## How CI signs in

No stored cloud keys anywhere. Each job that needs AWS gets a GitHub OIDC
token, writes it to a file, and renews it in the background every two
minutes (GitHub's tokens last minutes). Everything reads that file:

- `AWS_ROLE_ARN` and `AWS_WEB_IDENTITY_TOKEN_FILE` point the AWS CLI,
  Terraform's S3 backend and the default provider at the management account
  (`aws-mgmt-terraform-plan-role` or `-apply-role`).
- Each member account has its own pair, `aws-<scope>-terraform-plan-role`
  and `-apply-role`, put there by a StackSet from `aws-org`. A stack's
  provider for that account signs in directly with the same token file
  (`TF_VAR_ci_role`, `TF_VAR_oidc_token_file`), never through another
  account. See `starter/infra/foundation/logs/main.tf` in `modules`.
- Service deploys sign in as `aws-<env>-<service>-deploy-role` in that
  environment's account.

Sessions renew from the file, so a long apply never outlives its
credentials. Plan roles trust the repo's pull requests and `main`. Apply
roles trust only the `infra` environment, except in an environment that
deploys from release tags: prod's account's apply role trusts only
`infra-prod`, and the management account's trusts both, because it holds
every stack's state. Deploy roles trust only their own environment.

No workflow needs an account ID passed in. When `aws_account_id` or
`aws_region` is empty, a workflow reads the variables of the GitHub
environment its job runs in (`AWS_ACCOUNT_ID`, `AWS_REGION`, and for a
release environment `SOURCE_ENVIRONMENT` and `SOURCE_AWS_ACCOUNT_ID`), or for
jobs outside any environment the repository's `AWS_MGMT_ACCOUNT_ID` and
`AWS_REGION`. Jumpstart's github stack sets all of them from the aws-org
stack's state. An input still wins when set, which is how GitHub Free, with
no environments on private repos, passes deploy accounts.

## Build once, deploy that build

```
pull request:   service-check, then container-build (if the service changed) ─> "<service> ready" (required check)
push to main:   container-build: build ─┬─ test ─┐
                                        └─ scan ─┴─> ecs-deploy dev
release tag:    release-resolve (the main run at that commit) ─> ecs-deploy prod (copies dev's image by digest)
                release-resolve (infra-apply's main run)     ─> terraform-apply prod's stacks (infra-prod)
```

`main` is the working staging line: it deploys to the environments that
deploy from `main` and must stay deployable. Prod deploys and applies only
release tags (`vX.Y.Z`), which `release-tag` creates after a reviewed PR. Jumpstart's
`docs/releases.md` has the whole model.

- **Build once.** The image is built a single time into an OCI archive and
  kept as a workflow artifact. Its digest is the build's identity.
- **Test and scan that build.** The test job loads the archive and runs the
  caller's `test_command` against it; the scan job runs Trivy on it. Neither
  holds credentials.
- **Deploy that build.** Each `ecs-deploy` pushes the same archive into its
  environment's ECR with `skopeo --preserve-digests`, checks ECR holds
  exactly that digest, and registers the task definition by digest
  (`repo@sha256:...`).
- **Release that build.** A release never builds. `release-resolve` finds
  the run on `main` that built the service at the tagged commit (or the
  newest commit before it that touched the service) and refuses unless it
  succeeded. `ecs-deploy` then copies that run's image from the source
  environment's ECR into its own, digest unchanged. Prod runs the bytes dev
  ran.
- **Caches.** Docker layers go to GitHub's cache per service (`mode=max`,
  so dependency layers survive code changes). Terraform providers are cached
  by lock file, and Trivy's database by day.

Each environment keeps its own ECR repository, so prod never runs from
another account's registry; its deploy role may only pull from the source
environment's repository to copy a release. Tags are `<commit>-<run>-<attempt>` because ECR tags are
immutable and a rebuild produces a new digest.

## Cancelling a run

Any run can be cancelled, by hand, by a newer push or by its timeout. GitHub
signals only the running step's shell, kills it 10 seconds later, and ends the
job after 5 minutes
([workflow cancellation](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-cancellation)),
so each workflow is built for that:

- **Plans take no state lock** (`-lock=false`). They change nothing, so a
  plan can be cancelled at any point, and callers can set
  `cancel-in-progress: true`. A plan made while its stack is being applied can
  show changes that apply is about to make.
- **An apply stops cleanly.** Terraform runs out of the runner's reach. The
  step "Stop Terraform cleanly" interrupts it and gives it 4 minutes to save
  its state and release its lock. The summary says which stack it stopped in
  and which it never reached. To finish, run the apply workflow by hand.
- **Applies and releases wait their turn** (`queue: max`). Without it, GitHub
  keeps one waiting run per concurrency group and cancels the others.
- **A release that was cut off finishes when re-run.** Re-run the cancelled
  job; it does only what is missing.
- **A deploy carries on in ECS.** Cancelling during the rollout stops only the
  watching. The summary says so.

`tests/` cancels the plan and apply steps the way GitHub does, and cuts
releases off after each call; the `lint` workflow runs it on every PR.

### A stack stays locked

One case is left: an apply whose runner died, or that someone force-cancelled,
gets no chance to clean up. The next apply of that stack then fails after 5
minutes, and its summary shows who holds the lock, since when, and a link to
the lock file. Nothing clears it automatically, because the stack may have
changes its state doesn't know about.

1. Make sure the holder is done. `runner@...` is a CI run: look in the repo's
   Actions tab for an apply still going. Anything else is a person's machine.
2. Read the log of the run that left it, and check by hand what it was
   changing when it stopped.
3. Delete the lock file, `<key>.tflock` in the state bucket (both are in the
   stack's `backend.hcl`), or run
   `terraform -chdir=infra/<stack> force-unlock <ID>` signed in to the
   management account.
4. Run the apply workflow by hand. If it wants to create something that
   already exists, import it first.

## Scanning

Trivy runs from its container image pinned by digest
(`ghcr.io/aquasecurity/trivy:0.76.2@sha256:...`, the same digest Docker Hub
serves, pulled from GitHub's registry so Docker Hub's limits can't fail a
scan), never from `trivy-action` or a moving
tag: in March 2026 attackers force-pushed nearly every `trivy-action` and
`setup-trivy` tag and published a poisoned binary. Every scan job also runs
without cloud credentials or secrets, so even a compromised scanner gets
nothing. Bump the digest deliberately, a few weeks after a release.

| Where | What | Fails on (default) |
| --- | --- | --- |
| `terraform-plan` | The client's Terraform (Jumpstart's downloaded modules excluded) and secrets in `infra/` and `.github/` | `CRITICAL` (`scan_fail_on`) |
| `terraform-module-test` | Every module, and secrets anywhere in the repo | `CRITICAL` |
| `container-build` | On `main`, any fixable vulnerability in the image; on a pull request, only ones it adds (below). Secrets in the image always fail. Vulnerabilities with no fix yet aren't reported, and fixable ones below the threshold are warnings; Dockerfile advice (reported only); a CycloneDX SBOM kept as an artifact | `HIGH` |

### What a pull request adds

A vulnerability published overnight is in `main`'s image too, so it shouldn't
fail whoever opens the next pull request. On `main`, `container-build` keeps
the image's parts list (its SBOM) in GitHub's cache. On a pull request it
scans that list with the same day's database, and only a finding (a
vulnerability in a package) that `main` doesn't have fails the scan. The rest
are warnings, marked "already on main". With no list yet, or after GitHub
dropped it from the cache, every finding counts as added. A pull request can
read `main`'s list but not change it.

`main` still can't deploy until those are fixed. `image-rescan` looks every
day: a system package with a fix starts a fresh build of `main` (`fresh:
true`, no layer cache), and a vulnerable library fails the run, because it
needs a new version in the lock file.

Findings go to the job summary. Accept one with `#trivy:ignore:<check>` above
the resource and a comment saying why, or a `.trivyignore.yaml` at the repo
root.

## Inputs

### Inputs every workflow takes

| Input | Default | Notes |
| --- | --- | --- |
| `runner` | `ubuntu-24.04` | Runner label for the jobs (`scan_runner` for `container-build`'s scan). A self-hosted runner needs the tools of GitHub's image. A class in `JUMPSTART_RUNNERS` overrides it |
| `timeout_minutes` | per workflow | `terraform-plan` (60, per stack), `terraform-apply` (350), `terraform-module-test` (60). `ecs-deploy`'s is the rollout wait |

### Runner classes

Every job belongs to one class. When the caller's repository has a
`JUMPSTART_RUNNERS` variable, a job runs on the label its class names there,
and on the workflow's `runner` (or `scan_runner`) input otherwise. Jumpstart's
github stack sets the variable from `ci.runners` in `jumpstart.yaml`; with
the default `github` package it sets nothing, and every job runs where it
does today.

| Class | Jobs | Needs |
| --- | --- | --- |
| `light` | `access-approval`, `access-cleanup`, `access-review`, `jumpstart-evidence`, `jumpstart-evidence-export`, `jumpstart-report`, `release-resolve`, `release-tag`, `semver-release`, and `check`'s jobs when `check` has no label | No Docker, no root, under 15 minutes |
| `check` | `secret-scan`, `terraform-plan`'s stack list | As `light`. No credentials beyond a read-only `GITHUB_TOKEN` |
| `terraform` | `terraform-apply`, `sandbox-cleanup`, and `plan`'s jobs when `plan` has no label | Can run for an hour; holds state locks and write credentials |
| `plan` | `terraform-plan`'s plans, `terraform-module-test`'s tests | No Docker, no root. Read-only credentials, no state locks |
| `docker` | Trivy scans in `terraform-plan`, `terraform-module-test`, `container-build` and `image-rescan`, and `ecs-deploy` | Docker, and root for `ecs-deploy`'s skopeo install |
| `build` | `container-build`'s build and test, and `service-check` | Docker, native arm64 |

`check` and `plan` are the parts of `light` and `terraform` that change
nothing: no write credentials, no release key, and a run that is lost can
simply be run again. Give only these two a label to put them on a machine
that isn't always on, and applies, releases and the nightly reports stay on
GitHub-hosted runners. Without a label of their own they follow `light` and
`terraform`.

The variable is a JSON object from class to one runner label, for example
`{"light":"codebuild-aws-shared-ci-light-cb-{0}-{1}"}`. `{0}` and `{1}` become
the run ID and attempt, which a CodeBuild-hosted runner's label must carry.
A class that is missing uses the input.

`JUMPSTART_RUNNERS_FIRST_TRY` has the same form and wins on a run's first
attempt. Jumpstart's github stack puts the client's own machines only there,
so running a job again, by hand or through
[`runner-fallback.yml`](#runner-fallbackyml), never waits for a machine that
is off. A workflow of the client's own picks its runner the same way:

```yaml
runs-on: ${{ fromJSON(github.run_attempt == 1 && vars.JUMPSTART_RUNNERS_FIRST_TRY || vars.JUMPSTART_RUNNERS || '{}').check || 'ubuntu-24.04' }}
```

AWS regions in GovCloud (`us-gov-*`) work; role ARNs use the region's
partition. China regions are refused.

Secret `modules_ssh_key` (`terraform-plan`, `terraform-apply`,
`access-approval`): a read-only deploy key, only for module sources that are
`git::ssh` (a client's private mirror). Jumpstart's modules are public and
read over HTTPS, so most callers leave it out. It lives in `RUNNER_TEMP` and
ssh trusts only GitHub's published host keys.

### terraform-plan.yml

| Input | Default | Notes |
| --- | --- | --- |
| `aws_account_id` | `""` | Management account: holds the state bucket and `aws-mgmt-terraform-plan-role`. Empty reads the repository's `AWS_MGMT_ACCOUNT_ID` variable |
| `aws_region` | `""` | `client.regions.primary`. Empty reads the repository's `AWS_REGION`, else `us-west-2` |
| `infra_dir` | `infra` | |
| `stacks` | `""` | Space-separated stack folders. Empty plans every folder with a `backend.hcl` |
| `skip_envs` | `""` | Leave out these environments' stacks. A stack belongs to an environment when one of its path segments is the environment's name (`envs/prod`, `services/api/prod`) |
| `only_envs` | `""` | Plan only these environments' stacks; foundation stacks are left out. The release PR and nightly drift of prod use it |
| `ref` | `""` | Commit, branch or tag to plan. Empty plans the commit the run is on. Nightly drift passes the latest release tag for prod |
| `terraform_version` | `1.17.2` | |
| `fail_on_changes` | `false` | Nightly drift check |
| `comment_on_pr` | `true` | One comment per stack, edited in place |
| `scan_fail_on` | `CRITICAL` | `HIGH`, `MEDIUM`, or `""` to report only |
| `gcp_workload_identity_provider`, `gcp_service_account` | `""` | Google sign-in for stacks whose path contains `identity` |
| `role_name` | `""` | Management account role. Empty uses `aws-mgmt-terraform-plan-role` |

Secrets, all optional and all **read-only**: `cloudflare_api_token`,
`github_app_id`, `github_app_installation_id`, `github_app_private_key`. The
caller passes them from repository secrets named `*_READONLY`.

Caller permissions: `contents: read`, `id-token: write`, `pull-requests: write`.

### terraform-apply.yml

| Input | Default | Notes |
| --- | --- | --- |
| `aws_account_id` | `""` | Management account: `aws-mgmt-terraform-apply-role`. Empty reads the environment's `AWS_ACCOUNT_ID`, else the repository's `AWS_MGMT_ACCOUNT_ID` |
| `aws_region` | `""` | Empty reads the environment's (or repository's) `AWS_REGION`, else `us-west-2` |
| `environment` | `infra` | GitHub environment the job runs in: `infra` from `main`, `infra-<env>` for a release. The apply roles trust only these. `""` on GitHub Free |
| `skip_envs` | `""` | From `main`: leave out the stacks of environments that deploy from release tags (`prod`) |
| `only_envs` | `""` | For a release: apply only these environments' stacks. The run must be on a release tag. Foundation stacks are left out |
| `infra_dir` | `infra` | |
| `stacks` | `""` | Empty applies every stack |
| `skip_stacks` | `foundation/bootstrap` | Bootstrap changes the CI roles themselves, so an admin applies it locally |
| `allow_destroy` | `false` | Set only from a manual run, after reading the plan |
| `access_removal_types` | the access types | Resource types whose delete only takes access away, so it doesn't stop the apply: Identity Center users, memberships and account assignments, Google group members and admin role assignments, GitHub org and team memberships, Cloudflare account members |
| `terraform_version` | `1.17.2` | |
| `gcp_workload_identity_provider`, `gcp_service_account` | `""` | |
| `role_name` | `""` | Management account role. Empty uses `aws-mgmt-terraform-apply-role` |

Secrets: the **write** credentials. Store them as secrets of the `infra`
GitHub environment (and of `infra-prod`, just the ones prod's stacks need,
usually `CLOUDFLARE_API_TOKEN`), named `CLOUDFLARE_API_TOKEN`, `GITHUB_APP_ID`,
`GITHUB_APP_INSTALLATION_ID`, `GITHUB_APP_PRIVATE_KEY` and
`GOOGLE_IDP_CLIENT_SECRET` (the OAuth client Cloudflare Zero Trust signs in
with; only the apply that creates the sign-in needs it). The caller passes
nothing: a reusable job that declares an `environment` reads that
environment's secrets directly, and a caller can't pass environment secrets
anyway. Only `main` can deploy to `infra`, and only release tags to
`infra-prod`, so a pull request never sees them.

Apply order: bootstrap, identity, aws-org, aws-sso, logs, backup,
aws-network, unprotected envs, protected envs, prod, services, github,
cloudflare. One apply runs at a time per repo and kind (`main`, or a
release); a second waits, so a merge never replaces a release waiting to
apply.

Caller permissions: `contents: read`, `id-token: write`.

### release-resolve.yml

| Input | Default | Notes |
| --- | --- | --- |
| `tag` | `""` | Empty uses the tag the workflow runs on |
| `workflow` | `""` | The deploy workflow whose runs built the image. Empty uses the calling workflow |

Outputs: `release`, `commit` (tagged), `build_commit` (the commit whose run
built the image), `run_id`, `tag_prefix` (pass it to `ecs-deploy`). It
refuses when the tag isn't on `main`, the run failed, was cancelled or is
still running, or the workflow never ran on `main` before that commit. A
release tag goes to every deploy workflow, and path filters don't apply to
tags, so a service the release didn't touch gets the image it already runs.
`infra-apply.yml` calls it too, before applying prod's stacks, so prod gets
only infra that applied cleanly to dev. A hand run of chosen stacks names
itself `... (partial)` and isn't counted: it doesn't show the whole commit
applied.

Caller permissions: `contents: read`, `actions: read`.

### release-tag.yml

| Input | Default | Notes |
| --- | --- | --- |
| `release_file` | `release.yaml` | `version: vX.Y.Z` and, optionally, `commit:` (a commit of `main`; default the merge commit) |
| `app_client_id` | required | Client ID of the release GitHub App |
| `environment` | `release` | GitHub environment holding `RELEASE_APP_PRIVATE_KEY`; deploys from `main` only |
| `tag` | `true` | Tag and publish here. `false`: only check, and output `release` and `commit` for the caller to tag in its own job in the `release` environment. Callers in another org than this repo need `false`: GitHub gives a cross-org called workflow none of the environment's secrets, and `secrets: inherit` doesn't cross orgs |
| `wait_minutes` | `30` | How long to wait for deploy and infra apply runs still going on `main` |

The app's key is read from the `environment`'s secret
`RELEASE_APP_PRIVATE_KEY`, never a repository secret, because pull requests
can read repository secrets. A caller in the same org passes `secrets: inherit`:
without it GitHub hands a called workflow empty environment secrets. A caller
in another org (every client) sets `tag: false` and tags in its own job in
the `release` environment, as the starter's `release.yml` does. The app needs Contents write on the code repo
only, and Jumpstart's tag ruleset lets only it create release tags. It
refuses a version that isn't semver, already exists or isn't higher than
every release tag, a commit not on `main`, and any workflow that calls
`release-resolve.yml` (each service's deploy, and the infra apply) whose run
at that commit didn't succeed. A tag the app creates starts workflows; one
created with `GITHUB_TOKEN` wouldn't.

On a pull request it runs the same checks without the environment, the app
or a tag, so the approvers see whether the release can go before they
approve. The caller then plans prod's stacks at `plan_ref` with
`terraform-plan` (`only_envs: prod`) and comments the plan on the PR.

Outputs: `release` (empty when the file asks for none), `commit`, and
`plan_ref` (on a PR: the commit the file names, or empty for the PR's merge
commit). Caller permissions: `contents: read`, `actions: read`.

### semver-release.yml

Caller permissions: `contents: read`. Called on push to `main`, or from
`workflow_run` once CI passed (pass `commit`).

| Input | Default | |
| --- | --- | --- |
| `app_client_id` | (required) | Client ID of the release GitHub App, which the `v*` tag rulesets let bypass |
| `commit` | `""` | Commit of `main` to release. Empty: the commit the run is on |
| `environment` | `release` | GitHub environment holding `RELEASE_APP_PRIVATE_KEY`; deploys from `main` only |

Outputs: `version` (empty when nothing was released) and `major`. The caller
passes `secrets: inherit` so the job sees the environment's
`RELEASE_APP_PRIVATE_KEY`.

### container-build.yml

| Input | Default | Notes |
| --- | --- | --- |
| `service` | required | Name under `services` in `jumpstart.yaml` |
| `context`, `dockerfile` | `.`, `Dockerfile` | |
| `build_args` | `""` | `KEY=value` per line. Never secrets: build args end up in the image history |
| `runner`, `platform` | `ubuntu-24.04-arm`, `linux/arm64` | Native Graviton build |
| `test_command` | `""` | Runs against the built image; `$IMAGE` is its local name. Empty skips the test job |
| `scan_fail_on` | `HIGH` | Fixable vulnerabilities below it are warnings, and so are ones a pull request didn't add |
| `fresh` | `false` | Build without the layer cache, so packages get their latest patches |
| `retention_days` | `14` | How long the image archive stays, for re-running a deploy |

Outputs: `artifact`, `digest`, `tag`, passed straight to `ecs-deploy`.
Caller permissions: `contents: read`.

### service-check.yml

| Input | Default | Notes |
| --- | --- | --- |
| `compose_file` | `.devcontainer/compose.yaml` | Its service must be named `dev`. The other services in it start too |
| `command` | `dev test && dev hooks` | Runs in the `dev` container after `.devcontainer/setup.sh`, from the repo root |

Caller permissions: `contents: read`.

### image-rescan.yml

| Input | Default | Notes |
| --- | --- | --- |
| `services` | `""` | Space-separated. Empty scans every `services/<name>/Dockerfile` that has a `deploy-<name>.yml` |
| `fail_on` | `HIGH` | Keep it the same as `container-build`'s `scan_fail_on` |

`deploy-<service>.yml` must take a `fresh` input on `workflow_dispatch` and
pass it to `container-build`.

Caller permissions: `contents: read`, `actions: write` (to start the build).

### ecs-deploy.yml

| Input | Default | Notes |
| --- | --- | --- |
| `service` | required | |
| `environment` | required | Jumpstart env, and the GitHub environment of the same name |
| `aws_account_id` | `""` | That env's workload account. Empty reads the GitHub environment's `AWS_ACCOUNT_ID` |
| `aws_region` | `""` | Empty reads the environment's `AWS_REGION`, else `us-west-2` |
| `artifact`, `digest`, `tag` | `""` | From `container-build`'s outputs. For environments that deploy from `main` |
| `source_environment`, `source_account_id` | `""` | For a release environment: the environment its images come from (`releases.source_env`, dev by default) and that env's workload account. Empty reads the environment's `SOURCE_ENVIRONMENT` and `SOURCE_AWS_ACCOUNT_ID` |
| `source_tag_prefix` | `""` | `release-resolve`'s `tag_prefix`. The highest attempt with this prefix is the image the source environment ran |
| `release` | `""` | The release tag, shown in the job summary |
| `timeout_minutes` | `30` | Rollout wait, blue-green bake included. Capped at 45 |
| `url` | `""` | Shown on the GitHub deployment |

Give either the three `container-build` outputs or `source_tag_prefix`,
never both. A non-empty `source_tag_prefix` makes it a release deploy.

Name overrides, all empty by default: `role_name`, `ecr_repository`,
`source_ecr_repository`, `task_family`, `container_name`, `cluster`,
`ecs_service`. Use them for infrastructure that predates Jumpstart; the
deploy role must still be allowed on the resources they name. Each is
checked against AWS's naming rules.

Outputs: `image` (by digest), `task_definition`. By default every AWS name comes from
Jumpstart's naming rules: role `aws-<env>-<service>-deploy-role`, repository
`aws-<env>-<service>-ecr`, task family `aws-<env>-<service>-task` with a
container named `<service>`, service `aws-<env>-<service>-svc` in cluster
`aws-<env>-app-ecs`.

Caller permissions: `contents: read`, `id-token: write`.

### terraform-module-test.yml

| Input | Default | Notes |
| --- | --- | --- |
| `terraform_version` | `1.17.2` | |
| `exclude` | `starter` | Folders to skip in tests and scans |
| `check_command` | `""` | Extra check, for example a docs generator then `git diff --exit-code` |
| `scan_fail_on` | `CRITICAL` | |

### access-approval.yml

| Input | Default | Notes |
| --- | --- | --- |
| `mode` | `pr` | `pr` checks the PR's new and changed grants against its reviews. `main` checks every active grant on `main` before apply |
| `infra_dir` | `infra` | |
| `config_module` | `""` | Source of Jumpstart's `modules/config`. Empty reads it from the identity stack, so it follows the client's pinned tag |
| `terraform_version` | `1.17.2` | |

Outputs (`main` mode): `access_only` (`true` when the push changed only
`people` and `grants` in `jumpstart.yaml`) and `access_stacks` (the stacks
that hold access). The job is named `approval`, so in a caller job named
`access` the check is `access / approval`. No secrets, no cloud access: the
config module is planned in a scratch root with no providers.

Caller permissions: `contents: read`, `pull-requests: read`.

### access-cleanup.yml

| Input | Default | Notes |
| --- | --- | --- |
| `infra_dir` | `infra` | |
| `app_client_id` | required | Client ID of the GitHub App that opens the PR |

Secret: `app_private_key`, that app's key. The app needs Contents and Pull
requests write on the client's code repo only. GitHub runs no workflows on a
PR opened with `GITHUB_TOKEN`, so the cleanup PR uses the app.

Caller permissions: `contents: read`.

### runner-fallback.yml

| Input | Default | Notes |
| --- | --- | --- |
| `run_id` | required | The run to move, in the caller's repo |

GitHub keeps a job waiting up to a day for a runner with its label and has no
fallback. So Jumpstart's monitoring API looks every minute for jobs that have
waited 5 minutes for the client's own machines, and sends the repo a
`jumpstart-runner-fallback` event. This workflow then cancels the run and runs
the cancelled jobs again as attempt 2, on GitHub's runners. Jobs that passed
aren't repeated.

It leaves a run alone while any of its jobs is running or waits for an
approval, and it only moves a first attempt. The caller's job needs
`actions: write`. Each move takes under a minute on a GitHub-hosted runner.

### secret-scan.yml

| Input | Default | Notes |
| --- | --- | --- |
| `config_path` | `.gitleaks.toml` | gitleaks rules, read from the base branch. Missing means gitleaks' built-in rules |

Scans the commits the event brings: a pull request's (`base..head`), a
push's (`before..after`), or, run by hand, the whole history. Every commit,
not just the final diff, so a secret added and then deleted still fails.
The rules and `.gitleaksignore` come from the base branch, and the
checkout's own `.gitleaksignore` is removed first (gitleaks would load it
otherwise), so a pull request can't loosen its own scan; the summary says
when one changes them. Lines marked `gitleaks:allow` pass but are listed
for the reviewers. Findings show rule, file, line and commit, never the
value. gitleaks is the release binary pinned by checksum, because the
official action needs a paid license for organizations. The caller has no
path filter: a required check must report on every pull request.

Caller permissions: `contents: read`.

### jumpstart-report.yml

| Input | Default | Notes |
| --- | --- | --- |
| `infra_dir` | `infra` | |
| `gcp_workload_identity_provider` | `""` | The identity stack's provider. Empty leaves Google out |
| `environment` | `""` | Run in this GitHub environment, when the Google provider trusts only one (`infra` for the identity stack's). The job reads none of its secrets |
| `gcp_service_account` | `""` | The identity stack's service account. It reads users as `identity.terraform_admin`, with the `admin.directory.user` scope the client already granted. The account signs the delegation JWT as itself, as the identity stack's provider does, so no new grant is needed |
| `terraform_version` | `"1.17.2"` | For the SOC 2 grades. Bumped with `terraform-plan`'s |

Secret: `cloudflare_api_token`, the read-only token the nightly drift check
uses. Empty leaves Cloudflare out. The Cloudflare account comes from
`cloudflare.account_id` in `jumpstart.yaml`.

SOC 2 (modules' `docs/soc2.md`): the report plans a root holding only the
config module, from the source most of the client's stacks name (a GitHub
`git::` source only), and keeps its `compliance` output under `compliance`,
with that source as `module`. The plan has no providers, backend or state,
so it needs no credentials. It sets the module's `grade_only`, so an
enforced config with gaps is reported rather than failing, and plans
without it for a module from before `grade_only`.

Read-only: nothing is written to any cloud. The report stays in the
client's repo for 14 days; Jumpstart reads it only through its GitHub App,
while the client has the app installed. With `jumpstart.mode: self-managed`
it writes nothing. A part that fails is listed under `errors` and the job
still succeeds.

Caller permissions: `contents: read`, `id-token: write`.

### access-review.yml

| Input | Default | Notes |
| --- | --- | --- |
| `infra_dir` | `infra` | |
| `terraform_version` | `"1.17.2"` | For reading the config. Bumped with `terraform-plan`'s |
| `app_client_id` | required | The GitHub App that opens the PR, with Contents and Pull requests write (the access agent's, as `access-cleanup` uses) |

Secret: `app_private_key`, required.

SOC 2 CC6.2 and CC6.3 (modules' `docs/soc2.md`, "Access reviews"). On main,
it reads the config like `jumpstart-report` and writes
`<infra_dir>/access-reviews/<yyyy>-q<n>.md`: each person's teams, AWS groups,
GitHub org role, teams and repo grants, Cloudflare roles, Google admin roles
and grants in force, plus what changed since the last review (people added,
removed or suspended; access added or removed). A `.json` copy beside it is
what the next review diffs against. It opens a PR from
`jumpstart/access-review-<yyyy>-q<n>` and asks the `team-<team>` GitHub teams
of `compliance.access_reviewers` to review. Approving and merging it is the
sign-off. If that quarter's file is on main or its PR is open, it does
nothing.

Caller permissions: `contents: read`.

### jumpstart-evidence.yml

| Input | Default | Notes |
| --- | --- | --- |
| `infra_dir` | `infra` | |
| `terraform_version` | `"1.17.2"` | For reading the config. Bumped with `terraform-plan`'s |
| `report_artifact` | `jumpstart-report` | This run's report, included when the report job ran before this one (`needs: report`) |
| `app_client_id` | `""` | A GitHub App installed on the org with Pull requests and Checks read. Changes then cover every repo in `github.repos`; empty covers the calling repo only, with the job's own token |

Secret: `app_private_key`, that app's private key. If the app's token
fails, the snapshot covers the calling repo and says so under `errors`.

The SOC 2 evidence locker (modules' `docs/soc2.md`, "The evidence locker").
It reads the config the way `jumpstart-report` grades it: a root holding
only the config module, from the source most stacks name. With the locker
off (`compliance.evidence_locker`, or `soc2` not enforced), or off main, it
writes nothing and succeeds. On, it writes one JSON snapshot to
`aws-security-evidence-logs-<account>-s3` under
`snapshots/<yyyy>/<mm>/<dd>/`, signing in to `aws-security-evidence-role`
in the account the `AWS_EVIDENCE_ACCOUNT_ID` variable names (the github
stack sets it). That role can only add objects; Object Lock keeps each one
for `compliance.evidence_days`.

The snapshot: `access` (people with their teams, and each grant in force
with the merged PR that added it and who approved it), `changes` (PRs merged
into each default branch over the two UTC days before the run, with
`merged_by`, reviews, `approved_by` and the checks on the head commit, and
this repo's tags made then), `soc2` (the grades) and `report`. A part that
fails goes under `errors` and the snapshot is still written. If the
snapshot can't be written, the job fails: a missing night is a gap in the
record. It is also kept as the artifact `jumpstart-evidence` for 14 days.

Caller permissions: `contents: read`, `id-token: write`, `pull-requests:
read`, `checks: read`.

### jumpstart-evidence-export.yml

| Input | Default | Notes |
| --- | --- | --- |
| `from` | required | First day, `YYYY-MM-DD` (UTC) |
| `to` | required | Last day, `YYYY-MM-DD` (UTC), on or after `from` and at most 400 days later |
| `infra_dir` | `infra` | |
| `terraform_version` | `"1.17.2"` | For reading the config. Bumped with `terraform-plan`'s |

The auditor export (modules' `docs/soc2.md`, "Exporting for the auditor").
It finds the locker the way `jumpstart-evidence` does, then signs in to
`aws-security-evidence-reader-role`, which can list and read snapshots and
their locks and nothing else, so it runs from main only. It downloads each
snapshot dated `from` to `to` and keeps one artifact,
`evidence-<from>-<to>`, for 7 days:

- `snapshots/`: the snapshots as written. Each one's row in the index
  gives its Object Lock mode and the date it is locked until.
- `index.csv`: one row per piece of evidence (`criteria`, `date`, `kind`,
  `item`, `detail`, `file`): each snapshot (CC4.1), person (CC6.2), grant
  with the PR that added it (CC6.2, CC6.3), merged PR and tag (CC8.1),
  SOC 2 check under each of its criteria, and Google 2-Step Verification
  (CC6.1).
- `pull_requests.csv`: each PR merged in the range once, with who merged
  and approved it and its checks.
- `README.txt`.

Cells that start like a spreadsheet formula get a leading `'`. It fails
with a clear error when the locker is off or the config module is older
than the reader role.

Caller permissions: `contents: read`, `id-token: write`.

### sandbox-cleanup.yml

| Input | Default | Notes |
| --- | --- | --- |
| `infra_dir` | `infra` | |
| `environment` | `""` | The environment the cleanup roles trust: `infra`. Empty on GitHub Free, where they trust `main` |
| `mgmt_account_id` | `""` | Empty uses the `AWS_MGMT_ACCOUNT_ID` variable |
| `terraform_version` | `"1.17.2"` | For reading the config. Bumped with `terraform-plan`'s |
| `runner` | `ubuntu-24.04` | |

Each night it lists every resource in each sandbox account (modules'
`docs/sandbox.md`), tells the owner in a GitHub issue what is about to go,
and deletes what is past its days. How it stays safe:

- **Age** counts from the first night a resource was seen. The record is one
  JSON file per account under `sandbox-cleanup/` in the state bucket. Losing
  it only starts the count again.
- **No warning, no deletion.** A resource goes `warn_days` after it was in the
  issue, never sooner, also when `delete_after_days` was just cut or GitHub
  was down.
- **Only what is named.** [aws-nuke](https://github.com/ekristen/aws-nuke)
  (pinned by checksum) gets a filter that keeps everything but the resources
  due. A dry run with it comes first; if that names anything else, nothing is
  deleted.
- **Not knowing means keeping.** If a region, its tags or its stacks can't be
  read, nothing in that account is deleted that night and the job fails.
- **Never touched:** what Jumpstart, AWS and every account's defaults put
  there (`PROTECTED_NAME` and `EXCLUDED_TYPES` in the script).

Bump aws-nuke's version and both checksums together, and try the new version
against a mock first: the script reads its JSON log.

The artifact `jumpstart-sandbox` (14 days, not written when `jumpstart.mode`
is `self-managed`) holds, per account: owner, budget and spend, what is there
with the date each goes, what was deleted in the last 30 days, and what AWS
refused to delete.

It signs in to `aws-sandbox-cleanup-role` in each sandbox and
`aws-mgmt-sandbox-cleanup-role` in the management account (the aws-org stack
makes both), directly with GitHub OIDC and from `main` only.

Caller permissions: `contents: read`, `id-token: write`, `issues: write`.

## Calling a workflow

```yaml
# .github/workflows/infra-plan.yml in the client's repo
on:
  pull_request:
    paths: [infra/**, .github/workflows/infra-*.yml]
permissions:
  contents: read
  id-token: write
  pull-requests: write
jobs:
  plan:
    uses: JUMPSTART_OWNER/reusable-workflows/.github/workflows/terraform-plan.yml@v1
    # No account ID: it comes from the repository's AWS_MGMT_ACCOUNT_ID variable.
    secrets:
      cloudflare_api_token: ${{ secrets.CLOUDFLARE_API_TOKEN_READONLY }}
```

`secrets: inherit` doesn't cross orgs, so callers name each secret.

## Security

- **No stored cloud keys.** AWS and Google use GitHub OIDC, one role per
  account, each trusting one kind of subject (see "How CI signs in").
- **Read and write are separate.** Pull requests get read-only Cloudflare and
  GitHub App credentials. Write credentials live only in the `infra` and
  `infra-prod` environments. One exception: Google's delegation scopes are fixed in the
  identity stack, so the plan uses the same Google service account as apply.
- **Scanners and builds hold nothing.** Scan, build and test jobs have no
  cloud credentials and no secrets.
- **Secrets are scanned twice.** A pre-commit hook (gitleaks) in each repo,
  and `secrets / scan` on every pull request, with rules the pull request
  can't change.
- **Every action is pinned to a full commit SHA**, with its version in a
  comment, and Dependabot proposes updates. Tags can be moved; SHAs can't.
- **Fork pull requests are skipped.** They get no OIDC token and must never
  reach these roles.
- **No inputs inside scripts.** Every `run:` step reads inputs through `env:`,
  never `${{ inputs.x }}` in the script, so a crafted value can't inject
  shell.
- **No leftover credentials.** Checkout runs with `persist-credentials:
  false`; the GitHub App key and the OIDC token live in `$RUNNER_TEMP`, which
  is gone when the job ends. The JSON plan, which holds sensitive values in
  clear, is read and deleted, never uploaded.
- **Destroys need a person.** Apply stops on any delete or replace and lists
  them in the job summary. Re-run the caller by hand with `allow_destroy`.
  The one exception is removing access (`access_removal_types`), which the
  summary lists separately, so lapsed grants and leavers go without a
  person.
- **Prod needs a release.** Prod deploys and applies only from a release
  tag, which only the release app creates, after a reviewed PR and after
  every service and the infra apply passed on `main` at that commit. Prod's
  account trusts nothing from `main`. Tags can't be moved or deleted.
- **Access needs its approvers.** No grant reaches an apply unless the PR
  that added it was approved by the teams the client's `access_policy`
  names, checked on the PR and again from `main` before every apply.

## Developing

- Read [AGENTS.md](AGENTS.md) first.
- `actionlint` (which runs `shellcheck` on every script) must pass:
  `pip install actionlint-py shellcheck-py && actionlint`. The `lint`
  workflow runs it on every PR.
- The cancel tests must pass, with `terraform` on the path:
  `pip install pyyaml && python3 -m unittest discover -s tests -v`.
- Releases are recorded in [CHANGELOG.md](CHANGELOG.md).


## License

[Elastic License 2.0](LICENSE). Jumpstart clients, and anyone else, may use,
copy and modify this code, including to run their own infrastructure. You may
not offer it to others as a hosted or managed service, or remove or work
around its license notices.
