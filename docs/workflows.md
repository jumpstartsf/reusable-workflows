# Workflow reference

Inputs, outputs, secrets and permissions of every workflow. For what each one
is for, see the [README](../README.md#the-workflows). For what each one costs
and needs first, see [Costs](costs.md).

```yaml
# .github/workflows/infra-plan.yml in your repo
on:
  pull_request:
    paths: [infra/**, "!infra/**/*.md", .github/workflows/infra-*.yml]
permissions:
  contents: read
  id-token: write
  pull-requests: write
jobs:
  plan:
    uses: jumpstartsf/reusable-workflows/.github/workflows/terraform-plan.yml@v1
    secrets:
      cloudflare_api_token: ${{ secrets.CLOUDFLARE_API_TOKEN_READONLY }}
```

- Pass each secret by name. GitHub doesn't pass `secrets: inherit` between
  organizations.
- The caller must grant the permissions listed under each workflow.
- `jumpstart.yaml` is the config file the
  [Jumpstart modules](https://github.com/jumpstartsf/modules) read.

- **Infrastructure:** [terraform-plan](#terraform-planyml) ·
  [terraform-apply](#terraform-applyyml) ·
  [terraform-module-test](#terraform-module-testyml)
- **Services:** [ci-scope](#ci-scopeyml) · [service-check](#service-checkyml) ·
  [container-build](#container-buildyml) · [ecs-deploy](#ecs-deployyml) ·
  [worker-build](#worker-buildyml) · [worker-deploy](#worker-deployyml) ·
  [pages-deploy](#pages-deployyml) · [image-rescan](#image-rescanyml)
- **Releases:** [release-tag](#release-tagyml) ·
  [release-hotfix](#release-hotfixyml) ·
  [release-resolve](#release-resolveyml) · [semver-release](#semver-releaseyml) · [release-publish](#release-publishyml)
- **Access and security:** [access-approval](#access-approvalyml) ·
  [access-request](#access-requestyml) ·
  [access-cleanup](#access-cleanupyml) · [access-review](#access-reviewyml) ·
  [secret-scan](#secret-scanyml) · [security-fix](#security-fixyml) ·
  [security-label](#security-labelyml)
- **Reporting and upkeep:** [jumpstart-report](#jumpstart-reportyml) ·
  [jumpstart-evidence](#jumpstart-evidenceyml) ·
  [jumpstart-evidence-export](#jumpstart-evidence-exportyml) ·
  [sandbox-cleanup](#sandbox-cleanupyml) ·
  [drift-report](#drift-reportyml) ·
  [runner-fallback](#runner-fallbackyml)

## Inputs most workflows take

| Input | Default | Notes |
| --- | --- | --- |
| `runner` | `ubuntu-24.04` | Runner label for the jobs. A self-hosted runner needs the tools of GitHub's image. For most jobs, a label in [`JUMPSTART_RUNNERS`](#runner-classes) overrides it |
| `timeout_minutes` | per workflow | `terraform-plan` (60, per stack), `terraform-apply` (350), `terraform-module-test` (60). For `ecs-deploy`, how long to wait for the rollout |

AWS GovCloud regions work. China regions don't.

## Runner classes

To run jobs on your own machines or on CodeBuild, set the repository variable
`JUMPSTART_RUNNERS` to a JSON object from job class to runner label. The
Jumpstart modules set it from `ci.runners` in `jumpstart.yaml`. A class you
leave out runs on the workflow's `runner` input.

```json
{ "check": "my-linux-label", "docker": "my-docker-label" }
```

| Class | Jobs | Needs |
| --- | --- | --- |
| `light` | `access-approval`, `jumpstart-evidence`, `jumpstart-evidence-export`, `jumpstart-report` without Google or an environment, `release-hotfix`, `release-resolve`, `release-tag` on a pull request, `terraform-plan`'s report, and `check`'s jobs when `check` has no label | No Docker, no root, under 15 minutes |
| `check` | `ci-scope`, `secret-scan`, `terraform-plan`'s stack list | As `light`. No credentials beyond a read-only `GITHUB_TOKEN` |
| `terraform` | `drift-report` and `terraform-plan`'s plans outside a pull request, both only without Google sign-in, and `plan`'s jobs when `plan` has no label | Can run for an hour. Read-only credentials |
| `plan` | `terraform-plan`'s plans on a pull request, `terraform-module-test`'s tests | No Docker, no root. Read-only credentials, no state locks |
| `docker` | Trivy scans in `terraform-plan`, `terraform-module-test`, `container-build`, `image-rescan` and `security-label`, `security-fix` (which also needs Node, Go and Rust for those lock files), `ecs-deploy`, `worker-build`, `worker-deploy` and `pages-deploy` | Docker, and root for `ecs-deploy`'s skopeo install |
| `build` | `container-build`'s build and test, and `service-check` | Docker, native arm64 |

`check` and `plan` change nothing, so they suit a machine that isn't always
on. Without a label of their own they use `light`'s and `terraform`'s.

Anyone who can push to a repo can edit its variables, so a job that can write,
or sign in as more than a reader, never takes its machine from these. That is
`terraform-apply`, `sandbox-cleanup`, `semver-release`, `release-publish`, `release-tag` after a
merge, `access-request`, `access-cleanup`, `access-review`, and on `main` every
job that signs in to Google, which has no read-only sign-in. To run one of them
on your own machine, name it in the workflow's `runner` input, which only a
reviewed pull request can change.

A runner that keeps Terraform's providers on its machine names their folder in
`JUMPSTART_PROVIDERS`, laid out as Terraform's
[`filesystem_mirror`](https://developer.hashicorp.com/terraform/cli/config/config-file#filesystem_mirror).
In the same way, `JUMPSTART_TERRAFORM` names a folder with a folder per
Terraform version, such as `1.17.2/terraform`. Jumpstart's own runners set
both. Plans on pull requests and module tests take Terraform and its providers
from there, and download only what is missing.

`{0}` and `{1}` in a label become the run ID and attempt, which CodeBuild
runners need. `JUMPSTART_RUNNERS_FIRST_TRY` takes the same form and applies
only to a run's first attempt, so a re-run never waits for a machine that is
off. `release-hotfix` ignores it for the same reason. To pick a runner the same way in a workflow of your own:

```yaml
runs-on: ${{ fromJSON(github.run_attempt == 1 && vars.JUMPSTART_RUNNERS_FIRST_TRY || vars.JUMPSTART_RUNNERS || '{}').check || 'ubuntu-24.04' }}
```

## Infrastructure

### terraform-plan.yml

Plans every stack under `infra/` and comments on the pull request what it
changes. Also used nightly to find drift, and on a release pull request to show
what production will get.

The first comment is one report for every stack, in plain words:

- **Access:** each person, group, role, workflow and app that gains or loses
  something in AWS, Google Workspace, GitHub or Cloudflare. GitHub logins read
  as the emails in `jumpstart.yaml`, and a temporary grant says until when.
- **Protections:** rules that come or go, such as what a branch requires, a
  role's boundary policy, or a bucket that can't be made public.
- **Infrastructure:** what is deleted, added or changed, deletions first.

⚠️ marks admin rights, public access, lost protections, deletions and what would
stop working. Each stack that changes is also planned on the base branch, unless the pull request
only touches `.github/` and Markdown. So work that was merged earlier and isn't applied
yet is folded at the end instead of counted. Values Terraform
marks as sensitive are never shown: the report says that one changes, and names
the variable when it is one of a site's or function's. GitHub doesn't show a
read-only app who may bypass a ruleset, so those come from the last apply. The report is there to help a review, not to
replace it: some policies are only known after the apply, and it says which.

With `existing_setup: true` in `jumpstart.yaml`, the report starts with **Your
existing setup**: what the client already had that would be removed (⚠️), changed,
only managed from now on, or not touched at all. On a pull request, a stack that
reads the state of one that isn't applied yet is listed as planned after the
first apply, instead of failing.

When a pull request puts one of the client's own AWS accounts under Jumpstart's
guardrails, the report also says what the account did in the last 90 days that
they would block: regions, calls, the root user and sign-in roles. It names the
policies and StackSets that stop applying when the account changes units. The
plan job reads this with its read-only role in that account, from CloudTrail, IAM
and Cost Explorer (one request, $0.01 a run).

The full plan of each changed stack follows in a comment of its own. One too
long for a comment is cut, and says so; the run has all of it.

**Only the stacks a pull request can change.** A plan follows from the stack's folder and
from what it takes from `jumpstart.yaml`. With `changed_only: true`, a stack is left out
when both are the same as on the base branch, and the report names it. CI works out the
config module's values for both versions of `jumpstart.yaml`, and compares the ones each
stack uses (`module.config.github`). Nothing has to be listed by hand. A stack is planned
whenever CI can't tell: it reads files outside its folder, has `.tf.json` files, or the
settings can't be worked out. One stack is always planned, so a change to the workflow itself
is tried. An apply still plans every stack, and so should the nightly drift check.

**What a plan may run.** A plan runs a pull request's code before anyone has approved
it, with read access to your accounts. So before it signs in to anything:

- Terraform code changed by an app isn't planned until a person has read it and pressed
  **Re-run jobs**. An app's key can leak. Apps may change `infra/jumpstart.yaml` freely,
  and which release of Jumpstart's modules a file uses.
- Modules come only from the repo itself, your GitHub organization, or a release of
  Jumpstart's modules. `extra_module_sources` allows more.
- Providers come only from Terraform's registry and a list of usual ones: AWS, Google,
  Google Workspace, Cloudflare, GitHub, and HashiCorp's `archive`, `cloudinit`, `local`,
  `null`, `random`, `time` and `tls`. `external` and `http` aren't on it, because they run
  commands and call any address. `extra_providers` allows more.
- A repo that holds Terraform's own folders (`.terraform`, `terraform.d`) or an AWS
  config file with `credential_process` isn't planned.

The AWS roles also check where the plan runs: they accept only Jumpstart's plan and drift
workflows, called at a release tag such as `@v1`. A workflow someone adds in a pull
request can't use them, and neither can a call pinned to a commit, because GitHub also
finds the commits of anyone's fork there. `ci.plan_workflows` in `jumpstart.yaml` lists
other workflows, for a client that runs copies.

This doesn't stop a person who can push to the repo from reading what the plan's roles
can read. Give write access only to people you trust with that.

| Input | Default | Notes |
| --- | --- | --- |
| `aws_account_id` | `""` | Management account ID. Empty reads the repository's `AWS_MGMT_ACCOUNT_ID` variable |
| `aws_region` | `""` | `client.regions.primary`. Empty reads the repository's `AWS_REGION`, else `us-west-2` |
| `infra_dir` | `infra` | |
| `stacks` | `""` | Space-separated stack folders. Empty plans every folder with a `backend.hcl` |
| `changed_only` | `false` | On a pull request, plan [only the stacks it can change](#terraform-planyml). For a repo that applies when it merges to `main` |
| `skip_envs` | `""` | Leave out these environments' stacks. A stack belongs to an environment when one of its path segments is the environment's name (`envs/prod`, `services/api/prod`) |
| `only_envs` | `""` | Plan only these environments' stacks; foundation stacks are left out. For a release |
| `ref` | `""` | Commit, branch or tag to plan. Empty plans the commit the run is on. For drift in production, pass the latest release tag |
| `terraform_version` | `1.17.2` | |
| `fail_on_changes` | `false` | Fail when a plan has changes |
| `keep_changes` | `false` | Nightly drift check: keep what each plan would change for [drift-report](#drift-reportyml), as an artifact with names and no values |
| `comment_on_pr` | `true` | The report, and each changed stack's full plan. Both are edited in place |
| `scan_fail_on` | `CRITICAL` | `HIGH`, `MEDIUM`, or `""` to report only |
| `gcp_workload_identity_provider`, `gcp_service_account` | `""` | Google sign-in for stacks whose path contains `identity`, for the nightly check on `main`. Leave them out on pull requests: the Google stack is then [planned without signing in](guide.md#security) |
| `role_name` | `""` | Management account role. Empty uses `aws-mgmt-terraform-plan-role` |
| `github_access` | `""` | Name of your [GitHub access service](guide.md#github-without-a-stored-key), such as `aws-mgmt-github-access`. Replaces the three `github_app_*` secrets |
| `extra_providers` | `""` | More [providers a plan may run](#terraform-planyml), space-separated: `datadog/datadog` |
| `extra_module_sources` | `""` | More places modules may come from, space-separated, by how the source starts: `registry.terraform.io/terraform-aws-modules` |

Secrets, all optional and **read-only**: `cloudflare_api_token`,
`github_app_id`, `github_app_installation_id`, `github_app_private_key`, and
`modules_ssh_key` (a deploy key, only for module sources that use `git::ssh`).

Permissions: `contents: read`, `id-token: write`, `pull-requests: write`.

### terraform-apply.yml

Applies the stacks in dependency order: from `main` after a merge, or from a
release tag for production. Stops on any plan that destroys or replaces
something until a person allows it. With `existing_setup: true` in
`jumpstart.yaml`, it also stops when taking over something the client already
had would remove part of it: a setting cleared or switched off, an entry dropped
from a list, or a lower role. A plan that would lock CI out of its own AWS role
always stops, and so does one it can't read to check.

AWS, GitHub, Cloudflare and Google don't wait for each other. When a stack fails
or stops, the run goes on with the others, then fails at the end. The job summary
lists what was left out and why. These are left out:

- Everything, when `foundation/bootstrap` fails. It holds the CI roles.
- The AWS stacks that come after an AWS stack that failed, so production never
  goes ahead of a broken dev.
- A stack that reads the state of one that failed. `foundation/github` reads
  `foundation/aws-org` for its account IDs.
- `foundation/aws-sso`, when `foundation/identity` fails. It needs Google's groups.

A stack of your own in another folder counts as AWS.

A run started again from the Actions tab uses the code it had at first, so it
could give back access that was removed since. The apply refuses that:

- On `main`, a re-run stops when `main` has changed `infra/` since.
- A release stops when a newer one has a different `infra/`.
- Only an admin of the repo can apply a release by hand or run one again, for
  example to go back to an earlier one.

| Input | Default | Notes |
| --- | --- | --- |
| `aws_account_id` | `""` | Management account ID. Empty reads the environment's `AWS_ACCOUNT_ID`, else the repository's `AWS_MGMT_ACCOUNT_ID` |
| `aws_region` | `""` | Empty reads the environment's (or repository's) `AWS_REGION`, else `us-west-2` |
| `environment` | `infra` | GitHub environment the job runs in: `infra` from `main`, `infra-<env>` for a release. `""` on GitHub Free |
| `skip_envs` | `""` | From `main`: leave out the stacks of environments that deploy from release tags (`prod`) |
| `only_envs` | `""` | For a release: apply only these environments' stacks. The run must be on a release tag. Foundation stacks are left out |
| `infra_dir` | `infra` | |
| `stacks` | `""` | Folders under `infra_dir` with a `backend.hcl`. Empty applies every stack |
| `skip_stacks` | `foundation/bootstrap` | Stacks CI never applies. Pass `""` to apply bootstrap too, as the starter does |
| `allow_destroy` | `false` | Set only from a manual run, after reading the plan |
| `access_removal_types` | the access types | Resource types that may be deleted without `allow_destroy`, because deleting one only removes someone's access |
| `terraform_version` | `1.17.2` | |
| `gcp_workload_identity_provider`, `gcp_service_account` | `""` | |
| `github_access` | `""` | Name of your [GitHub access service](guide.md#github-without-a-stored-key), such as `aws-mgmt-github-access`. Replaces the three `tf_github_app_*` secrets |
| `role_name` | `""` | Management account role. Empty uses `aws-mgmt-terraform-apply-role`. A release uses `aws-mgmt-terraform-release-role`, which reaches only its environments' state |
| `runner` | `ubuntu-24.04` | `JUMPSTART_RUNNERS` doesn't change it |

Secrets are the **write** keys: `cloudflare_api_token`, `tf_github_app_id`,
`tf_github_app_installation_id`, `tf_github_app_private_key` and
`google_idp_client_secret`. Store them in the GitHub environment the job runs
in, under the same names in capitals, and pass each one by name:
[Write keys](guide.md#write-keys). `modules_ssh_key`, a read-only deploy key, is only
for module sources that use `git::ssh`.

One apply runs at a time per repo, and the next one waits.

Permissions: `contents: read`, `id-token: write`.

### terraform-module-test.yml

Runs `fmt`, `validate`, `terraform test` and a Trivy scan across a repo of
modules. Works in any repo, with no cloud credentials.

| Input | Default | Notes |
| --- | --- | --- |
| `terraform_version` | `1.17.2` | |
| `exclude` | `starter` | Folders to skip in tests and scans |
| `check_command` | `""` | Extra check, for example a docs generator then `git diff --exit-code` |
| `scan_fail_on` | `CRITICAL` | |
| `run` | `true` | `false` skips the jobs, and their required checks pass as skipped. For [ci-scope](#ci-scopeyml) |

Permissions: `contents: read`.

## Services

### ci-scope.yml

Tells your CI workflow what it can leave out, so nothing is tested twice:

- **On `main`:** everything, when the pull request already tested the same files.
  The merged commit must hold exactly the files of the pull request's last commit,
  and the same workflow must have passed there. That is always so when pull requests
  must be up to date before they merge.
- **On a pull request:** the `areas` that none of its changed files matter to.

When it can't tell, and on every other event, it leaves nothing out.

```yaml
on:
  pull_request:
  push: { branches: [main] }
  schedule: [{ cron: "40 6 * * *" }]   # finds what was published since the last merge
jobs:
  scope:
    permissions: { contents: read, pull-requests: read, actions: read }
    uses: jumpstartsf/reusable-workflows/.github/workflows/ci-scope.yml@v1
    with:
      areas: |
        deps: *package-lock.json *package.json .github/workflows/ci.yml
        dev: * !*.md !docs/*
  scan:
    needs: scope
    if: ${{ !cancelled() && !contains(fromJSON(needs.scope.outputs.skip || '[]'), 'deps') }}
    ...
  dev:
    needs: scope
    if: ${{ !cancelled() }}
    uses: jumpstartsf/reusable-workflows/.github/workflows/service-check.yml@v1
    with:
      run: ${{ !contains(fromJSON(needs.scope.outputs.skip || '[]'), 'dev') }}
```

- Make `scope / What to check` a required check, and keep `!cancelled()`. GitHub counts a
  skipped required check as passed. When a run is cancelled while `scope` still runs, the
  jobs that wait for it are skipped, and only `scope` itself stops the merge.
- For a job that calls a workflow, pass `run` instead of using `if`. GitHub reports a
  skipped call without its inner jobs' names, so their required checks would wait
  forever.
- Don't use it for `container-build`, `worker-build` or a deploy: their runs on `main`
  make what later runs need. Leave `secret-scan` in every run too.

| Input | Default | Notes |
| --- | --- | --- |
| `areas` | `""` | One check per line: a name, a colon and patterns for the files that matter to it. `*` also matches slashes, `!` takes files out again, and the last match wins |

| Output | Notes |
| --- | --- |
| `tested` | `"true"` on a push whose files a pull request already tested |
| `skip` | The areas to leave out, as a JSON list. Every area when `tested` is `"true"` |
| `run` | The ID of the pull request's run that tested them, to use what it built ([pages-deploy](#pages-deployyml)). Empty when `tested` is `"false"` |

Permissions: `contents: read`, `pull-requests: read`, `actions: read`.

### service-check.yml

Runs a service's tests and the repo's Git hooks in the repo's own dev
container, with its database beside it.

| Input | Default | Notes |
| --- | --- | --- |
| `compose_file` | `.devcontainer/compose.yaml` | Its service must be named `dev`. The other services in it start too |
| `command` | `dev test && dev hooks` | Runs in the `dev` container after `.devcontainer/setup.sh`, from the repo root |
| `run` | `true` | `false` skips the jobs, and their required checks pass as skipped. For [ci-scope](#ci-scopeyml) |

Permissions: `contents: read`.

### container-build.yml

Builds an image once, then tests and scans it. The image stays as a workflow
artifact, with a CycloneDX SBOM. Works in any repo, with no cloud credentials.

| Input | Default | Notes |
| --- | --- | --- |
| `service` | required | Name under `services` in `jumpstart.yaml` |
| `context`, `dockerfile` | `.`, `Dockerfile` | |
| `build_args` | `""` | `KEY=value` per line. Never secrets: build args end up in the image history |
| `runner`, `platform` | `ubuntu-24.04-arm`, `linux/arm64` | Builds arm64 (AWS Graviton) images |
| `test_command` | `""` | Runs against the built image; `$IMAGE` is its local name. Empty skips the test job |
| `scan_fail_on` | `HIGH` | Fail at this severity or above, when a fix is available. The rest are warnings, and so are ones a pull request didn't add. `main` gets [some days](#what-a-scan-fails-on) for newly published ones |
| `scan_only_added` | `false` | Fail only on vulnerabilities `main`'s image doesn't have, as on a pull request. For a hotfix |
| `fresh` | `false` | Build without the layer cache, so packages get their latest patches |
| `patch_system_packages` | `overdue` | When to install [fixed system packages](#patches-in-the-build) on top of the image. `overdue`: on `main`, for ones that would stop the deploy. `never`: leave it as the Dockerfile made it. `always`: in every build, for testing |
| `retention_days` | `14` | How long the image archive stays, for re-running a deploy |
| `scan_runner` | `ubuntu-24.04` | Where the scan job runs: x64 Linux with Docker. The `docker` runner class overrides it |

Outputs: `artifact`, `digest` and `tag`, for `ecs-deploy`.

#### Patches in the build

An image is what its Dockerfile says, with one exception. When a system package
would [stop `main`](#what-a-scan-fails-on), because the
[pull request with the fix](#fixes-as-pull-requests) isn't merged in time,
[Copacetic](https://project-copacetic.github.io/copacetic/website/) installs the
fixed package on top, from the distribution's own servers. That also works for
distroless images, which have no package manager.

- The run warns, and its summary lists the packages. The image has the label
  `jumpstart.patched` with their names.
- The tests, the scan and the deploy use the patched image.
- The first build after the Dockerfile or the base image has the fix is no longer patched.
- If patching fails, the image stays as it was built and the scan decides.
- Pull requests, hotfixes and other branches are never patched.

#### Fixes as pull requests

A build of `main` works out the fix for each vulnerability it finds at `scan_fail_on` or
above, in the same run. It doesn't wait for the days to run out.

For a system package, it first builds again without the layer cache, which can hold an
older copy. If the new image has the fix, that is the image, and your code needs no
change. If not, it works out a change to the Dockerfile. It moves a base image pinned by
digest to its newest one, or else installs the
fixed packages at the end of the last stage. It tries the change on the image and scans
again. This makes that one build longer, by about one more build. For the next 24
hours, builds with the same Dockerfile and no newer vulnerability skip it.

The run's summary shows the result, and the artifact
`security-fix-image-<service>` keeps it for 7 days. For a repo that Jumpstart looks
after, [managed upkeep](https://github.com/jumpstartsf/modules/blob/main/docs/updates.md#managed-upkeep)
opens it as a pull request within 5 minutes, unless an open one already fixes the same
vulnerabilities in that file. With `patch_system_packages: never` you still get it.

A library needs a new version in the service's lock file. When a build of `main` finds
one with a new vulnerability, it runs [`security-fix`](#security-fixyml) after the scan.
That can't stop the deploy, which waits about 2 minutes for it. Tools a base image
ships, such as npm or pip, wait for its maker, so leave those out of the final image.

#### What a scan fails on

For `container-build` and `worker-build`, at `scan_fail_on` or above and only when a
fix is available:

| | A vulnerability the change adds | One published since `main`'s last build |
| --- | --- | --- |
| Pull request, hotfix | Fails | Warns |
| `main` | Fails | Warns for 2 days (Critical) or 7 days (the rest), then fails |

The days count from when a build of `main` or `image-rescan` first saw it. They are
kept in the Actions cache. If the cache is lost, everything counts as added.

Permissions: `contents: read`.

### ecs-deploy.yml

Deploys one image to one environment on Amazon ECS and waits for the rollout.
Fails if ECS rolls it back.

| Input | Default | Notes |
| --- | --- | --- |
| `service` | required | |
| `environment` | required | Environment name, in `jumpstart.yaml` and on GitHub |
| `aws_account_id` | `""` | That env's workload account. Empty reads the GitHub environment's `AWS_ACCOUNT_ID` |
| `aws_region` | `""` | Empty reads the environment's `AWS_REGION`, else `us-west-2` |
| `artifact`, `digest`, `tag` | `""` | From `container-build`'s outputs. For environments that deploy from `main` |
| `source_environment`, `source_account_id` | `""` | For a release environment: the environment its images come from (`releases.source_env`, dev by default) and that env's workload account. Empty reads the environment's `SOURCE_ENVIRONMENT` and `SOURCE_AWS_ACCOUNT_ID` |
| `source_tag_prefix` | `""` | `release-resolve`'s `tag_prefix`. The highest attempt with this prefix is the image the source environment ran. When that registry has none, the environment's own is searched, which is where a hotfix's image is |
| `release` | `""` | The release tag, shown in the job summary |
| `timeout_minutes` | `30` | Rollout wait, blue-green bake included. Capped at 45 |
| `url` | `""` | Shown on the GitHub deployment |

Pass either `container-build`'s three outputs or `source_tag_prefix`, never
both. `source_tag_prefix` makes it a release deploy. A hotfix's first deploy
uses the three outputs, because the image is built in that run.

AWS names follow Jumpstart's naming by default. To deploy to infrastructure
with other names, set any of these:

| Input | Default |
| --- | --- |
| `role_name` | `aws-<env>-<service>-deploy-role` |
| `ecr_repository` | `aws-<env>-<service>-ecr` |
| `source_ecr_repository` | `aws-<source env>-<service>-ecr` |
| `task_family` | `aws-<env>-<service>-task` |
| `container_name` | `<service>` |
| `cluster` | `aws-<env>-app-ecs` |
| `ecs_service` | `aws-<env>-<service>-svc` |

Outputs: `image` (by digest), `task_definition`.

Permissions: `contents: read`, `id-token: write`.

### worker-build.yml

Tests a Cloudflare Workers app, scans its packages, and bundles it once. The
bundle, with its static files and migrations, stays as a workflow artifact. No
Cloudflare key.

The app is a folder with `package.json`, `package-lock.json` and
`wrangler.jsonc`. The workflow runs `npm ci`, then its `check` script if there
is one, `npm test`, its `build` script if there is one, and the app's own
`wrangler` to bundle it.

| Input | Default | Notes |
| --- | --- | --- |
| `service` | required | Name under `services` in `jumpstart.yaml` |
| `path` | `services/<service>` | The app's folder |
| `node_version` | `26` | What installs, tests and bundles it. The app runs on Cloudflare's runtime, not on Node |
| `scan_fail_on` | `HIGH` | Fail at this severity or above, when a fix is available. The rest are warnings, and so are ones a pull request didn't add. `main` gets [some days](#what-a-scan-fails-on) for newly published ones |
| `scan_only_added` | `false` | Fail only on vulnerabilities `main` doesn't have, as on a pull request. For a hotfix |
| `retention_days` | `90` | How long the bundle stays. A release deploys the bundle `main` made, so an older commit can't be released |

The scan covers `dependencies`, not `devDependencies`, so list there what the
app imports. In `wrangler.jsonc`:

- What is under `env.dev` or `env.prod` goes over the rest in that environment,
  key by key.
- The database without a real `database_id` is the one Jumpstart makes.
- `routes` and `containers` are refused. The address comes from `host` in
  `jumpstart.yaml`.

Output: `artifact`, for `worker-deploy`.

Permissions: `contents: read`.

### worker-deploy.yml

Puts a bundle from `worker-build` on Cloudflare Workers in one environment. It
applies the database's new migrations, deploys, and waits until the health
check passes. When it doesn't pass, it puts the version before back and the run
fails. The database keeps the new migrations, so write each one to work with
the old code too.

| Input | Default | Notes |
| --- | --- | --- |
| `service` | required | |
| `environment` | required | Environment name, in `jumpstart.yaml` and on GitHub |
| `artifact` | `worker-<service>` | `worker-build`'s output |
| `run_id` | `""` | `release-resolve`'s `run_id`, for a release: the bundle comes from that run. Empty uses this run's |
| `release` | `""` | The release tag, shown in the job summary |
| `account_id` | `""` | Empty reads the GitHub environment's `CLOUDFLARE_ACCOUNT_ID` |
| `health_check` | `/healthz` | Must answer 200. Keep it the same as in `jumpstart.yaml` |
| `worker` | `cf-<env>-<service>-worker` | To deploy to one with another name |
| `database` | `cf-<env>-<service>-d1` | The same for the D1 database |

| Secret | Notes |
| --- | --- |
| `CLOUDFLARE_API_TOKEN` | Workers Scripts Edit and D1 Edit on the account. Keep it in the `dev` and `prod` environments. Cloudflare can't limit it to one Worker or database |

Outputs: `url`, `version`.

Permissions: `contents: read`, `actions: read` (to fetch the bundle).

### pages-deploy.yml

Puts a site your CI already built on a Cloudflare Pages project, unchanged, so a merge
doesn't build it again. It takes only a bundle made from exactly this commit's files,
uploads it, and checks that the upload answers. When the branch has moved on, it leaves
the upload to the newer commit's run.

Your build job uploads an artifact with one file, `site.tar.gz`, that holds:

- `bundle.json`: `tree` (`git rev-parse 'HEAD^{tree}'`), and the `compatibility_date` and
  `compatibility_flags` its functions were built for. They must be the project's own.
- `dist/`: the finished site, with its functions in `dist/_worker.js`
  (`wrangler pages functions build --outdir dist/_worker.js`).

```yaml
  dev:
    needs: [scope, test, bundle]
    if: ${{ !cancelled() && github.event_name == 'push' && needs.scope.result == 'success' && !contains(needs.*.result, 'failure') }}
    permissions: { contents: read, actions: read }
    uses: jumpstartsf/reusable-workflows/.github/workflows/pages-deploy.yml@v1
    with:
      project: acme-web-dev
      account_id: 0123456789abcdef0123456789abcdef
      run_id: ${{ needs.scope.outputs.run }}
    secrets:
      CLOUDFLARE_PAGES_TOKEN: ${{ secrets.CLOUDFLARE_PAGES_TOKEN }}
```

| Input | Default | Notes |
| --- | --- | --- |
| `project` | required | The Pages project |
| `account_id` | required | |
| `environment` | `dev` | The GitHub environment with the key. Let only the default branch use it |
| `run_id` | `""` | [ci-scope](#ci-scopeyml)'s `run`: the pull request's run that built the bundle. Empty uses this run's |
| `artifact` | `site` | |
| `gate` | `""` | Address of a service that [keeps the key](#keeping-the-key-out-of-the-repo), such as `https://gate.acme.workers.dev` |
| `health_check` | `/` | Must answer 200 on the new upload |

| Secret | Notes |
| --- | --- |
| `CLOUDFLARE_PAGES_TOKEN` | Cloudflare Pages Edit on the account, and nothing else. Cloudflare can't limit it to one project. Not used with `gate` |

Output: `url`, the address of this upload.

Permissions: `contents: read`, `actions: read` (to fetch the bundle), and `id-token: write`
with `gate`. The job gets what you give the calling job, so give it no more. Turn off
Cloudflare's own builds of the project's production branch, or every merge is built there again.

#### Keeping the key out of the repo

A Pages key works on every Pages project in the account. When a repo should change only
one of them, a small Worker can keep the key and pass on only the calls that repo may make.
Give its address as `gate`, and no secret.

The job then signs in with GitHub's OIDC token, made for that address (its `aud`), and
wrangler calls `<gate>/client/v4` instead of Cloudflare's API. The Worker checks the
token's signature, `repository`, `ref`, `environment` and `job_workflow_ref` (a release of
this workflow), and passes on:

- `GET /accounts/<id>/pages/projects/<project>`, and under it `GET /upload-token`,
  `POST /deployments`, `GET /deployments/<id>` and `GET /deployments/<id>/history/logs`,
  with the key;
- `POST /pages/assets/check-missing`, `/upload` and `/upsert-hashes`, as they are: they
  carry the pass from `upload-token`.

### image-rescan.yml

Checks the images `main` last built for vulnerabilities published since. On a schedule
it leaves out an image that `main` built in the last 24 hours, because that build scanned
it and worked out the [fixes](#fixes-as-pull-requests). When
a system package needs a fix, it starts `deploy-<service>.yml`, to build on the newest
base image. When a library does,
the run fails, names it, and says when `main`
[stops deploying](#what-a-scan-fails-on).

| Input | Default | Notes |
| --- | --- | --- |
| `services` | `""` | Space-separated. Empty scans every `services/<name>/Dockerfile` that has a `deploy-<name>.yml` |
| `fail_on` | `HIGH` | Keep it the same as `container-build`'s `scan_fail_on` |

`deploy-<service>.yml` must take a `fresh` input on `workflow_dispatch` and
pass it to `container-build`.

Permissions: `contents: read`, `actions: write`.

## Releases

### release-tag.yml

Cuts a release when a reviewed pull request to `release.yaml` merges. On the
pull request it runs the same checks without tagging anything, so reviewers
know the release can go.

| Input | Default | Notes |
| --- | --- | --- |
| `release_file` | `release.yaml` | `version: vX.Y.Z` and, optionally, `commit:` (a commit of `main`; default the merge commit) |
| `app_client_id` | `""` | Client ID of the release GitHub App. Needed unless `tag` is `false` |
| `environment` | `release` | GitHub environment that holds `RELEASE_APP_PRIVATE_KEY` and deploys from `main` only |
| `tag` | `true` | Create the tag and GitHub release. `false` only checks, and outputs what to tag |
| `wait_minutes` | `30` | How long to wait for deploy and infra apply runs still going on `main` |

It refuses a version that isn't semver, already exists or isn't higher than
every release so far; a commit that isn't on `main`; a commit where a deploy
or the infra apply didn't succeed; and a commit without a
[hotfix](#release-hotfixyml) that production already runs. It finds the hotfix
by its pull request's number at the end of a commit title, or by a line
`Hotfix: vX.Y.Z` in a commit message when `main` got the fix some other way.

You need a GitHub App with Contents write on the repo, and its key as the
secret `RELEASE_APP_PRIVATE_KEY` of the `release` environment. If your repo
isn't in the same organization as this one, set `tag: false` and create the
tag with [`release-publish`](#release-publishyml), or in a job of your own as the
[starter's `release.yml`](https://github.com/jumpstartsf/modules/blob/main/starter/.github/workflows/release.yml)
does.

Outputs: `release` (empty when the file asks for none), `commit`, and
`plan_ref` (on a pull request: what to plan the release at).

Permissions: `contents: read`, `actions: read`.

### release-hotfix.yml

Checks that a pull request can go straight to production, for an emergency that
can't wait for `main` and dev. Changes nothing itself: the caller tags the
commit, as the
[starter's `release.yml`](https://github.com/jumpstartsf/modules/blob/main/starter/.github/workflows/release.yml)
does, and the tag starts the deploys.

| Input | Default | Notes |
| --- | --- | --- |
| `pull_request` | required | Number of the pull request with the fix |
| `reason` | required | Why it can't wait. Kept in the tag |
| `ignore_failed_checks` | `false` | Ship although a check failed. The tag names the failed checks |

Start it on `main`. It refuses the pull request unless:

- it goes to `main`, from a branch of this repo that holds the latest release and
  the fix, and nothing else from `main`
- its latest commit has as many approvals as `main` requires, one of them from an
  admin of the repo who didn't write it. Where `main` requires none, an admin
  must start the run
- no check on it has failed. Checks still running aren't waited for
- the release's own deploy workflows can deploy a hotfix, which means they pass
  `paths` to `release-resolve`

Outputs: `release` (the latest release's next patch version), `commit`, and
`message`. Create an **annotated** tag with exactly that message: it is how
`release-resolve` and `release-tag` know a hotfix. Create it with a GitHub App's
token, as for any release.

Permissions: `contents: read`, `pull-requests: read`, `checks: read`.

### release-resolve.yml

Finds the image a release tag should deploy: the one `main` built, tested and
ran at that commit. A service the release didn't change gets the image it
already runs. On a hotfix's tag, it says whether the hotfix changed this
service, and whether to build it.

| Input | Default | Notes |
| --- | --- | --- |
| `tag` | `""` | Empty uses the tag the workflow runs on |
| `workflow` | `""` | The deploy workflow whose runs built the image. Empty uses the calling workflow |
| `paths` | `""` | The files and folders the calling workflow deploys, such as `services/api`, space or newline separated. Needed for hotfixes |

Outputs: `release`, `commit` (the tagged commit), `build_commit` (the commit
that built the image), `run_id` (pass it to `worker-deploy`), and `tag_prefix`
(pass it to `ecs-deploy`).
For hotfixes:

| Output | Meaning |
| --- | --- |
| `hotfix` | `true` on a hotfix's tag |
| `changed` | `false` when the hotfix didn't change `paths`: skip the deploy |
| `build` | `true` when this run has to build the image with `container-build` or `worker-build`. `run_id` and `tag_prefix` are then empty. Later runs on the tag reuse that image |

Refuses when the run on `main` failed, was cancelled or is still going.

Permissions: `contents: read`, `actions: read`.

### semver-release.yml

Releases every merge to `main`: a `vX.Y.Z` tag, a GitHub release with
generated notes, and the major tag (`v1`) moved to it. `feat:` in a commit
message makes a minor release, `feat!:` or `BREAKING CHANGE:` a major one, and
anything else a patch. `[skip release]` holds a commit for the next release.

| Input | Default | Notes |
| --- | --- | --- |
| `app_client_id` | `""` | Client ID of the release GitHub App. Needed unless `tag` is `false` |
| `tag` | `true` | Create the release. `false` only works out the version, for [`release-publish`](#release-publishyml) to create |
| `commit` | `""` | Commit of `main` to release. Empty: the commit the run is on |
| `environment` | `release` | GitHub environment that holds `RELEASE_APP_PRIVATE_KEY` and deploys from `main` only |

Outputs: `version` (empty when nothing was released), `commit` and `major`. The caller
passes `secrets: inherit`, so it must be in the same organization as this
repo. With `tag: false` it needs no secrets, and any repo can call it.

Permissions: `contents: read`.

### release-publish.yml

Creates the tag and the GitHub release with no GitHub key, through your own
[GitHub access service](https://github.com/jumpstartsf/github-access-app). Its
`tag_release` function does it, and refuses a commit that isn't on `main` or in
an approved hotfix, a tag older than the newest, and to move a release.

| Input | Default | Notes |
| --- | --- | --- |
| `version` | required | The tag, such as `v1.2.3` |
| `commit` | required | The commit to tag, as a full SHA |
| `hotfix` | `""` | Number of the hotfix's pull request |
| `message` | `""` | Message for an annotated tag. For a hotfix, pass on `release-hotfix`'s `message` |
| `move_major` | `false` | Also move `v1` to this release |
| `github_access` | `aws-mgmt-github-access` | Name of the service |
| `aws_account_id` | `""` | The account the service is in. Empty uses the `AWS_MGMT_ACCOUNT_ID` variable. A public repo in the same organization as this one can keep that as a secret of the environment and pass `secrets: inherit`, so its logs hide it |
| `aws_region` | `""` | Its region. Empty uses the `AWS_REGION` variable |
| `environment` | `release` | The GitHub environment AWS trusts. Have it deploy from `main` only |

Call it after `semver-release` or `release-tag` with `tag: false`, or after
`release-hotfix`:

```yaml
version:
  uses: jumpstartsf/reusable-workflows/.github/workflows/semver-release.yml@v1
  with:
    tag: false
publish:
  needs: version
  if: needs.version.outputs.version != ''
  permissions:
    contents: read
    id-token: write
  uses: jumpstartsf/reusable-workflows/.github/workflows/release-publish.yml@v1
  with:
    version: ${{ needs.version.outputs.version }}
    commit: ${{ needs.version.outputs.commit }}
    move_major: true
```

In the service, let the repo's environment in with
`tag_release = { jobs = ["repo:acme/web:environment:release"] }`. The job also sends the
service a token that GitHub signed for it, so it can release only the repo it runs in.

Output: `url`, the release's page.

Permissions: `contents: read`, `id-token: write`.

## Access and security

### access-approval.yml

Checks that everything that gives someone access was approved by the right
people. How access works:
[Access requests](https://github.com/jumpstartsf/modules/blob/main/docs/access-requests.md).

| A pull request that | Needs |
| --- | --- |
| Adds or changes a grant | The teams its policy names |
| Adds or reactivates a person, adds them to a team or changes their GitHub account | An admin |
| Changes any other setting of `jumpstart.yaml` that can give access, such as `access`, `aws` or `github` | An admin |
| Changes another file in `infra/` (docs aside), or anything in `.github/` | An admin |
| Only takes access away, or changes `services`, `databases`, `caches`, `sites`, `tunnels`, `golden_paths`, `network` or `tags` | Nobody here. Your branch rules still apply |

An admin is an active person in one of the `github.owners` teams on the base
branch. Approvals count on the latest commit only, and never from someone who
gets access by the change. If the author is the only admin, they submit a review
of the latest commit that says `approve access`, because GitHub lets nobody
approve their own pull request. A grant works the same way: the person getting it
counts only when nobody else is in the teams its policy names.

| Input | Default | Notes |
| --- | --- | --- |
| `mode` | `pr` | `pr` checks what the PR changes against its reviews. `main` checks every active grant on `main` before apply |
| `infra_dir` | `infra` | |
| `config_module` | `""` | Source of Jumpstart's `modules/config`. Empty reads it from the identity stack |
| `terraform_version` | `1.17.2` | |

Outputs in `main` mode: `access_only` (`true` when the push changed only
access) and `access_stacks` (the stacks that hold access). Name the caller's
job `access` and require the check `access / approval`.

Secret: `modules_ssh_key`, only for a config module that uses `git::ssh`.

Permissions: `contents: read`, `pull-requests: read`.

### access-request.yml

Turns a request from the
[access portal](https://github.com/jumpstartsf/modules/blob/main/docs/access-requests.md)
into a pull request that adds one grant to `jumpstart.yaml`. A script does it,
with no AI model. It reads only the request's own fields, quotes the reason as
text, and comments on the issue with the link or why it opened nothing.

| Input | Default | Notes |
| --- | --- | --- |
| `infra_dir` | `infra` | |
| `github_access` | `""` | Name of your [github-access-app](https://github.com/jumpstartsf/github-access-app) service, such as `aws-mgmt-github-access`. It opens the pull request, so no app key is stored here |
| `aws_account_id`, `aws_region` | `""` | With `github_access`, where the service is. Empty reads the `AWS_MGMT_ACCOUNT_ID` and `AWS_REGION` variables |
| `app_client_id` | `""` | Without `github_access`: client ID of the GitHub App that opens the PR |
| `portal_bot` | required | Login of the GitHub App that the portal files requests through, such as `acme-jumpstart[bot]`. Anyone else's issue is refused |
| `environment` | `""` | GitHub environment that the service lets in, or that holds `ACCESS_AGENT_APP_KEY`. It deploys from `main` only: `access`. Empty uses the repository secret |
| `runner` | `ubuntu-24.04` | `JUMPSTART_RUNNERS` doesn't change it |

Secret, without `github_access`: `access_agent_app_key`, the app's key. The app needs Contents, Pull
requests and Issues write on this repo only.

Call it when an issue is opened (`on: issues: types: [opened]`).

Permissions: `contents: read`. With `github_access`, also `id-token: write`, `pull-requests: read` and `issues: write`.
The service (v1.1.0 or later) lets in the job `repo:<owner>/<repo>:environment:access` for `open_pull_request`.

### access-cleanup.yml

Opens a pull request that deletes expired grants.

| Input | Default | Notes |
| --- | --- | --- |
| `infra_dir` | `infra` | |
| `github_access` | `""` | Name of your [github-access-app](https://github.com/jumpstartsf/github-access-app) service, such as `aws-mgmt-github-access`. It opens the pull request, so no app key is stored here |
| `aws_account_id`, `aws_region` | `""` | With `github_access`, where the service is. Empty reads the `AWS_MGMT_ACCOUNT_ID` and `AWS_REGION` variables |
| `app_client_id` | `""` | Without `github_access`: client ID of the GitHub App that opens the PR |
| `environment` | `""` | GitHub environment that the service lets in, or that holds `ACCESS_AGENT_APP_KEY`. It deploys from `main` only: `access`. Empty uses the repository secret |

Secret, without `github_access`: `access_agent_app_key`, the app's key (`app_private_key` is its older
name, for a repository secret). The app needs Contents and Pull
requests write on this repo only.

Permissions: `contents: read`. With `github_access`, also `id-token: write` and `pull-requests: read`.
The service (v1.1.0 or later) lets in the job `repo:<owner>/<repo>:environment:access` for `open_pull_request`.

### access-review.yml

Opens the quarterly access review as a pull request: each person's access in
AWS, GitHub, Cloudflare and Google, and what changed since the last review.
Approving and merging it is the sign-off for SOC 2 CC6.2 and CC6.3. Reviews are
kept in `<infra_dir>/access-reviews/`.

| Input | Default | Notes |
| --- | --- | --- |
| `infra_dir` | `infra` | |
| `terraform_version` | `"1.17.2"` | For reading the config |
| `github_access` | `""` | Name of your [github-access-app](https://github.com/jumpstartsf/github-access-app) service, such as `aws-mgmt-github-access`. It opens the pull request, so no app key is stored here |
| `aws_account_id`, `aws_region` | `""` | With `github_access`, where the service is. Empty reads the `AWS_MGMT_ACCOUNT_ID` and `AWS_REGION` variables |
| `app_client_id` | `""` | Without `github_access`: client ID of the GitHub App that opens the PR, with Contents and Pull requests write |
| `environment` | `""` | GitHub environment that the service lets in, or that holds `ACCESS_AGENT_APP_KEY`. It deploys from `main` only: `access`. Empty uses the repository secret |

Secrets: without `github_access`, `access_agent_app_key` (`app_private_key` is its older name, for a
repository secret), and `modules_ssh_key`, only for a config
module that uses `git::ssh`.

The teams in `compliance.access_reviewers` are asked to review. If the
quarter's review already exists, it does nothing.

Permissions: `contents: read`. With `github_access`, also `id-token: write` and `pull-requests: read`.
The service (v1.1.0 or later) lets in the job `repo:<owner>/<repo>:environment:access` for `open_pull_request`.

### secret-scan.yml

Scans every commit of a pull request or push for secrets, or the whole history
when run by hand. Works in any repo.

| Input | Default | Notes |
| --- | --- | --- |
| `config_path` | `.gitleaks.toml` | gitleaks rules, read from the base branch. Without the file, gitleaks' built-in rules apply |

A secret that was added and then deleted still fails: it is on GitHub, so
rotate it. Lines marked `gitleaks:allow` pass and are listed for the reviewers.
Findings show the rule, file, line and commit, never the value.

Make `secrets / scan` a required check, and don't give the caller a path
filter, so it reports on every pull request.

Permissions: `contents: read`.

### security-fix.yml

Works out the fix for each lock file on `main` that has a High or Critical
vulnerability, without waiting for Dependabot. It updates only the vulnerable
libraries, or the ones that bring them in, scans again, and lists what that fixed. It
reads the lock files of npm, pnpm, uv, Go and Cargo. Before version 12, pnpm can only
update the libraries that `package.json` names.

The result is the artifact `security-fix`, kept for 7 days. For a repo that Jumpstart
looks after, [managed upkeep](https://github.com/jumpstartsf/modules/blob/main/docs/updates.md#managed-upkeep)
reads it within 5 minutes and opens one pull request per lock file, labeled
`High Priority` and `Security`, unless an open one already fixes the same
vulnerabilities in that file. What needs a person, such as a new major version of
another library, is an alert in the app. Without Jumpstart, the run's summary lists the
updates.

Call it on `schedule`, such as every 6 hours, and on `workflow_dispatch`.
`container-build` also runs it when `main` has a newly found one. It needs no
secrets. Its one input of its own is `fail_run` (`true`): turn it off inside a build,
which must not stop because this couldn't finish.

Permissions: `contents: read`.

### security-label.yml

Labels a pull request `High Priority` and `Security` when it fixes a High or
Critical vulnerability in a library, whoever opened it. It
scans the lock files before and after, and compares. The first run in a repo makes
the labels. Jumpstart's app shows each open pull request with both labels as an
alert.

Call it on `pull_request`, with a path filter for your lock files. Don't make it a
required check. It skips pull requests from forks.

Permissions: `contents: read`, `pull-requests: write`.

## Reporting and upkeep

### jumpstart-report.yml

Writes a nightly status report: Google users and 2-Step Verification,
Cloudflare zones, tunnels, sites (with the latest production deploy, failed or
not) and apps, and the SOC 2 grades of `jumpstart.yaml`. Kept as the artifact `jumpstart-report` for 14 days, which
Jumpstart's app and console show.

| Input | Default | Notes |
| --- | --- | --- |
| `infra_dir` | `infra` | |
| `gcp_workload_identity_provider` | `""` | The identity stack's provider. Empty leaves Google out |
| `environment` | `""` | GitHub environment the job runs in, when Google sign-in trusts only one (`infra`) |
| `gcp_service_account` | `""` | The identity stack's service account, which reads the users |
| `terraform_version` | `"1.17.2"` | For the SOC 2 grades |

Secrets: `cloudflare_api_token`, read-only (empty leaves Cloudflare out), and
`modules_ssh_key`, only for a config module that uses `git::ssh`.

It only reads, and writes nothing with `jumpstart.mode: self-managed`. A part
that fails is listed under `errors`, and the job still succeeds.

Permissions: `contents: read`, `id-token: write`.

### jumpstart-evidence.yml

Saves a nightly SOC 2 snapshot to your evidence locker, where nobody can
change or delete it: who has access and who approved it, what was merged and
how it was reviewed, the SOC 2 grades, and the night's report. How the locker
works: [SOC 2](https://github.com/jumpstartsf/modules/blob/main/docs/soc2.md#the-evidence-locker).

| Input | Default | Notes |
| --- | --- | --- |
| `infra_dir` | `infra` | |
| `terraform_version` | `"1.17.2"` | For reading the config |
| `report_artifact` | `jumpstart-report` | The report to include, when its job ran first (`needs: report`) |
| `app_client_id` | `""` | A GitHub App installed on the org with Pull requests and Checks read. Covers every repo in `github.repos`; empty covers only this one |

Secrets: `app_private_key`, that app's key, and `modules_ssh_key`, only for a
config module that uses `git::ssh`.

Does nothing while the locker is off. If a snapshot can't be written, the job
fails, so you know about the gap. Each snapshot is also kept as the artifact
`jumpstart-evidence` for 14 days.

Permissions: `contents: read`, `id-token: write`, `pull-requests: read`,
`checks: read`.

### jumpstart-evidence-export.yml

Exports the evidence between two dates for an auditor. Run it from `main`.

| Input | Default | Notes |
| --- | --- | --- |
| `from` | required | First day, `YYYY-MM-DD` (UTC) |
| `to` | required | Last day, `YYYY-MM-DD` (UTC), on or after `from` and at most 400 days later |
| `infra_dir` | `infra` | |
| `terraform_version` | `"1.17.2"` | For reading the config |

Secret: `modules_ssh_key`, only for a config module that uses `git::ssh`.

You get one artifact, `evidence-<from>-<to>`, kept for 7 days:

- `index.csv`: one row per piece of evidence, by Trust Services Criteria ID.
- `pull_requests.csv`: each merged pull request, with who merged and approved
  it and its checks.
- `snapshots/`: the snapshots as written.
- `README.txt`: what each file is.

Permissions: `contents: read`, `id-token: write`.

### sandbox-cleanup.yml

Deletes old resources in people's
[sandbox accounts](https://github.com/jumpstartsf/modules/blob/main/docs/sandbox.md).
A GitHub issue warns the owner first, and a tag keeps anything they still need.

| Input | Default | Notes |
| --- | --- | --- |
| `infra_dir` | `infra` | |
| `environment` | `""` | GitHub environment the job runs in: `infra`. Empty on GitHub Free |
| `mgmt_account_id` | `""` | Empty uses the `AWS_MGMT_ACCOUNT_ID` variable |
| `terraform_version` | `"1.17.2"` | For reading the config |
| `runner` | `ubuntu-24.04` | |

Secret: `modules_ssh_key`, only for a config module that uses `git::ssh`.

Nothing is deleted without a warning, or on a night when part of an account
can't be read. The artifact `jumpstart-sandbox` (14 days) lists what is in each
account, what goes next and what went; it isn't written with
`jumpstart.mode: self-managed`.

Permissions: `contents: read`, `id-token: write`, `issues: write`.

### drift-report.yml

Tells people when live infrastructure and the code no longer match
([how it works, and what to do about a finding](https://github.com/jumpstartsf/modules/blob/main/docs/drift.md)).
It runs after the night's plans and looks for two things:

- **Changed outside Terraform**, from the plans that `terraform-plan` kept
  with `keep_changes: true`.
- **Not managed by Terraform**: what exists in the organization's AWS
  accounts, GitHub organization, Cloudflare account and Google directory but
  is in no Terraform state. That includes AWS sign-in access given by hand, such
  as a person added to an admin group.

Both go in one GitHub issue, labelled `infra-drift` and assigned to
`drift.notify`, with who did it where CloudTrail knows. New findings add a
comment, once: the workflow remembers what it told, also from a night that
failed. The issue closes by itself when nothing is left.

```yaml
jobs:
  drift:
    uses: jumpstartsf/reusable-workflows/.github/workflows/terraform-plan.yml@v1
    permissions: { contents: read, id-token: write, pull-requests: write }
    with: { keep_changes: true, comment_on_pr: false }

  drift-report:
    needs: drift
    if: ${{ !cancelled() }}
    uses: jumpstartsf/reusable-workflows/.github/workflows/drift-report.yml@v1
    permissions: { contents: read, id-token: write, issues: write }
```

| Input | Default | Notes |
| --- | --- | --- |
| `infra_dir` | `infra` | |
| `aws_account_id` | `""` | Management account ID. Empty uses the `AWS_MGMT_ACCOUNT_ID` variable |
| `gcp_workload_identity_provider`, `gcp_service_account` | `""` | As for the identity stack's plan. Empty leaves Google out |
| `github_access` | `""` | Name of your [GitHub access service](guide.md#github-without-a-stored-key), such as `aws-mgmt-github-access`. Replaces the three `github_app_*` secrets |
| `terraform_version` | `"1.17.2"` | For reading the config |
| `runner` | `ubuntu-24.04` | |

Secrets, all optional and **read-only**, the ones the plans get:
`cloudflare_api_token`, `github_app_id`, `github_app_installation_id` and
`github_app_private_key`. Without one, that system isn't scanned. Also
`modules_ssh_key`, only for a config module that uses `git::ssh`.

The job fails when something was changed outside Terraform or a plan failed.
Unmanaged resources, and merged code that has waited a week to be applied,
only open the issue. The artifact `jumpstart-drift` (14 days) holds the same
list for Jumpstart's app; it isn't written with `jumpstart.mode: self-managed`.

Permissions: `contents: read`, `id-token: write`, `issues: write`.

### runner-fallback.yml

Moves a run to GitHub's runners when none of your own machines has taken its
jobs. Jumpstart's monitoring starts it after 5 minutes, or 1 when none is online. Jobs that finished keep
their result, and running jobs are never interrupted.

| Input | Default | Notes |
| --- | --- | --- |
| `run_id` | required | The run to move, in your repo |

Permissions: `actions: write`.
