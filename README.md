# Reusable workflows

GitHub Actions workflows that plan and apply Terraform, build and deploy
containers, cut releases, review access and collect audit evidence. They are
the CI/CD behind [Jumpstart](https://github.com/jumpstartsf), a secure AWS,
GitHub, Google Workspace and Cloudflare foundation for startups.

Your repo keeps a few short files that say when to run and with which values.
The steps live here, so fixes and security updates reach you on your next run.

## What you can use them for

- **Safe infrastructure changes.** See every Terraform plan on the pull
  request, apply on merge, and hear about drift overnight. Nothing is
  destroyed without a person saying so.
- **Build once, deploy everywhere.** Build an image one time, test and scan
  it, and run that exact image in every environment.
- **Reviewed production releases.** Production changes only through a version
  tag that comes from an approved pull request. An emergency fix takes a
  shorter path with the same approval.
- **Time-boxed access.** Check that the right people approved each access
  grant, and clean up the expired ones.
- **Security scanning.** Catch leaked secrets, vulnerable packages and unsafe
  Terraform before they merge.
- **SOC 2 evidence.** Keep a nightly, tamper-proof record of access and
  changes, and export it for your auditor.

## Quick start

Two workflows that work in any repo, with no cloud account:

```yaml
# .github/workflows/secrets.yml
name: secrets
on:
  pull_request:
  push:
    branches: [main]
permissions:
  contents: read
jobs:
  secrets:
    uses: jumpstartsf/reusable-workflows/.github/workflows/secret-scan.yml@v1
```

```yaml
# .github/workflows/build.yml
name: build
on: pull_request
permissions:
  contents: read
jobs:
  api:
    uses: jumpstartsf/reusable-workflows/.github/workflows/container-build.yml@v1
    with:
      service: api
      context: services/api
      dockerfile: services/api/Dockerfile
      test_command: docker run --rm "$IMAGE" npm test
```

`container-build` builds for arm64 by default; its `runner` and `platform`
inputs change that.

The Terraform, deploy and access workflows expect an AWS organization set up
with the [Jumpstart modules](https://github.com/jumpstartsf/modules). That
repo's [starter](https://github.com/jumpstartsf/modules/tree/main/starter/.github/workflows)
has a ready-made caller for each of them.

## The workflows

Every input, secret and permission is in [docs/workflows.md](docs/workflows.md).
What each one costs in GitHub minutes, and what it needs first, is in
[docs/costs.md](docs/costs.md).

**Infrastructure**

| Workflow | What it does |
| --- | --- |
| [`terraform-plan`](docs/workflows.md#terraform-planyml) | Plans each stack and comments on the pull request who gains or loses access and what is added, changed or deleted. Also scans the Terraform and finds drift |
| [`terraform-apply`](docs/workflows.md#terraform-applyyml) | Applies the stacks in order after a merge or a release, and stops before destroying anything |
| [`terraform-module-test`](docs/workflows.md#terraform-module-testyml) | Formats, validates, tests and scans a repo of Terraform modules |

**Services**

| Workflow | What it does |
| --- | --- |
| [`ci-scope`](docs/workflows.md#ci-scopeyml) | Leaves out CI on `main` that the pull request already ran, and checks its changes can't affect |
| [`service-check`](docs/workflows.md#service-checkyml) | Runs a service's tests in the same dev container engineers use |
| [`container-build`](docs/workflows.md#container-buildyml) | Builds an image once, then tests and scans it |
| [`ecs-deploy`](docs/workflows.md#ecs-deployyml) | Deploys that image to one environment on Amazon ECS and waits for it to be healthy |
| [`worker-build`](docs/workflows.md#worker-buildyml) | Tests a Cloudflare Workers app, scans its packages and bundles it once |
| [`worker-deploy`](docs/workflows.md#worker-deployyml) | Migrates the database, puts that bundle in one environment on Cloudflare, and goes back when it isn't healthy |
| [`pages-deploy`](docs/workflows.md#pages-deployyml) | Puts the site CI built on a pull request on Cloudflare Pages, without building it again |
| [`image-rescan`](docs/workflows.md#image-rescanyml) | Checks images that `main` hasn't built in the last 24 hours for new vulnerabilities, and rebuilds the ones a rebuild fixes |

**Releases**

| Workflow | What it does |
| --- | --- |
| [`release-tag`](docs/workflows.md#release-tagyml) | Cuts a release when a reviewed pull request to `release.yaml` merges |
| [`release-hotfix`](docs/workflows.md#release-hotfixyml) | Checks that an approved fix can go straight to production, on top of the latest release |
| [`release-resolve`](docs/workflows.md#release-resolveyml) | Finds the already-tested image a release should deploy |
| [`semver-release`](docs/workflows.md#semver-releaseyml) | Versions and releases a library repo on every merge |

**Access and security**

| Workflow | What it does |
| --- | --- |
| [`access-approval`](docs/workflows.md#access-approvalyml) | Requires approval from the right people for everything that gives someone access |
| [`access-request`](docs/workflows.md#access-requestyml) | Turns an access portal request into a pull request that adds one grant |
| [`access-cleanup`](docs/workflows.md#access-cleanupyml) | Opens a pull request that removes expired grants |
| [`access-review`](docs/workflows.md#access-reviewyml) | Opens the quarterly access review for sign-off |
| [`secret-scan`](docs/workflows.md#secret-scanyml) | Scans every commit of a pull request for secrets |
| [`security-fix`](docs/workflows.md#security-fixyml) | Works out the update for libraries with a High or Critical vulnerability, which Jumpstart opens as a pull request |
| [`security-label`](docs/workflows.md#security-labelyml) | Labels a pull request that fixes a High or Critical vulnerability |

**Reporting and upkeep**

| Workflow | What it does |
| --- | --- |
| [`jumpstart-report`](docs/workflows.md#jumpstart-reportyml) | Writes a nightly status report on Google, Cloudflare and SOC 2 |
| [`jumpstart-evidence`](docs/workflows.md#jumpstart-evidenceyml) | Saves a nightly SOC 2 evidence snapshot that nobody can change |
| [`jumpstart-evidence-export`](docs/workflows.md#jumpstart-evidence-exportyml) | Exports that evidence for an auditor, by date range |
| [`drift-report`](docs/workflows.md#drift-reportyml) | Opens a GitHub issue when something was changed outside Terraform or isn't managed by it |
| [`sandbox-cleanup`](docs/workflows.md#sandbox-cleanupyml) | Deletes old resources in people's AWS sandbox accounts, after a warning |
| [`runner-fallback`](docs/workflows.md#runner-fallbackyml) | Moves waiting jobs to GitHub's runners when your own machines are busy or off |

The [`skills/`](skills/) folder holds instructions for AI agents. Some of these
workflows run one, and you can run
[`dev-setup`](skills/README.md#give-your-app-a-dev-container) yourself to give
your app a dev container.

## Security

- **No stored cloud keys.** AWS and Google sign-in uses GitHub OIDC.
- **Pull requests only read.** Write credentials exist only in protected
  GitHub environments, and pull requests from forks are skipped.
- **Builds and scans hold no credentials.**
- **Destroying needs a person**, and so does releasing to production.
- **Pinned dependencies.** Actions are pinned to a commit, and scanners to a
  digest or checksum.

More in [the guide](docs/guide.md). To report a vulnerability, see
[SECURITY.md](SECURITY.md).

## Versions

Pin a [release](https://github.com/jumpstartsf/reusable-workflows/releases), such
as `@v1.34.0`: a release never changes. Jumpstart's
[managed upkeep](https://github.com/jumpstartsf/modules/blob/main/docs/updates.md)
opens a pull request each week that moves you to the newest one, and right away
for a security fix. `@v1` works too, and takes every 1.x release by itself.

Within v1, inputs are only added, never removed or renamed. A breaking change
ships as `v2`, and you move when you're ready. Don't pin a commit: the AWS roles
CI plans with accept only [release tags](docs/workflows.md#terraform-planyml).

## Documentation

- [Guide](docs/guide.md): how sign-in, releases, scanning and cancelling work,
  and what to do when a stack stays locked
- [Workflow reference](docs/workflows.md): inputs, outputs, secrets and
  permissions
- [Costs and what comes first](docs/costs.md): GitHub minutes, and what each
  workflow needs before it works
- [Changelog](CHANGELOG.md)
- [AGENTS.md](AGENTS.md): for changing the workflows in this repo

## License

[Elastic License 2.0](LICENSE). Jumpstart clients, and anyone else, may use,
copy and modify this code, including to run their own infrastructure. You may
not offer it to others as a hosted or managed service, or remove or work
around its license notices.
