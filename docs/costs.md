# What each workflow costs and needs first

The workflows are free. What you pay for is GitHub Actions minutes in private
repos, and only past what your plan includes. Public repos and
[your own machines](https://github.com/jumpstartsf/modules/blob/main/docs/runners.md)
cost nothing.

| GitHub plan | Included a month | Past that |
| --- | --- | --- |
| Free | $12, or 2,000 minutes | $0.006 a minute, or $0.005 on the arm64 runners that build images |
| Team | $18, or 3,000 minutes | The same |

GitHub rounds each job up to a whole minute. Prices are from
[GitHub's price list](https://docs.github.com/en/billing/reference/actions-runner-pricing),
checked 2026-12-28.

**A small company** on the starter's workflows uses about 540 minutes a month
for the nightly run (18 a night), and about 20 for each infrastructure change
(15 to plan it, 4 to apply it). With 30 infrastructure changes a month that is about 1,100
minutes, inside the Free plan. Each service adds its own builds and deploys.

## Each workflow

Minutes are for one run. Those marked * are estimates, because the workflow
hasn't run in a real repo yet. The rest were measured in Jumpstart's own, with
nine stacks. Names in **Needs first** such as `gh-org` are
[Jumpstart modules](https://github.com/jumpstartsf/modules/blob/main/modules/README.md),
which say what they cost and need themselves.

| Workflow | Minutes | Needs first |
| --- | --- | --- |
| [`terraform-plan`](workflows.md#terraform-planyml) | 15: one per stack, a few more for big ones, and 3 | `aws-bootstrap` for the state and the plan role, and read-only keys for GitHub and Cloudflare |
| [`terraform-apply`](workflows.md#terraform-applyyml) | 4 | `aws-bootstrap` for the state and the apply role, and the write keys in the `infra` environment |
| [`terraform-module-test`](workflows.md#terraform-module-testyml) | 3 | A repo of Terraform modules |
| [`ci-scope`](workflows.md#ci-scopeyml) | 1, and it saves a whole CI run on each merge | Pull requests that must be up to date before they merge |
| [`service-check`](workflows.md#service-checkyml) | 1 to 3 | A dev container, such as the [starter's](https://github.com/jumpstartsf/modules/blob/main/docs/dev-setup.md) |
| [`container-build`](workflows.md#container-buildyml) | 3 for a small app, on arm64. About twice that for the build of `main` that finds a new system vulnerability | A Dockerfile |
| [`ecs-deploy`](workflows.md#ecs-deployyml) | 5 to 15* | An image from `container-build`, and a running `aws-ecs-service`, which needs a network first |
| [`worker-build`](workflows.md#worker-buildyml) | 2* | An app with `wrangler.jsonc` and `package-lock.json`, such as the starter's `samples/cloudflare` |
| [`worker-deploy`](workflows.md#worker-deployyml) | 2* | A bundle from `worker-build`, the `cf-app` module, which needs `cf-account` first, and a Cloudflare key in each environment |
| [`pages-deploy`](workflows.md#pages-deployyml) | 1* | A bundle your CI built, and a Cloudflare key in the environment or behind a gate |
| [`image-rescan`](workflows.md#image-rescanyml) | 1 per service that `main` hasn't built in 24 hours* | An image that `container-build` made on `main` |
| [`release-tag`](workflows.md#release-tagyml) | 1, or up to 30 while a deploy finishes* | A release GitHub App, with its key in the `release` environment |
| [`release-hotfix`](workflows.md#release-hotfixyml) | 1* | An earlier release |
| [`release-resolve`](workflows.md#release-resolveyml) | 1* | A release tag, and an image that `main` deployed to dev |
| [`semver-release`](workflows.md#semver-releaseyml) | 1 | A release GitHub App, in the same organization as this repo |
| [`release-publish`](workflows.md#release-publishyml) | 1* | The [GitHub access service](https://github.com/jumpstartsf/github-access-app) |
| [`access-approval`](workflows.md#access-approvalyml) | 1* | An `infra/jumpstart.yaml` with the identity stack (`gws-identity`) |
| [`access-request`](workflows.md#access-requestyml) | 1 per request* | The access portal, and your GitHub access service, or a GitHub App that opens pull requests |
| [`access-cleanup`](workflows.md#access-cleanupyml) | 1* | Your GitHub access service, or a GitHub App that opens pull requests |
| [`access-review`](workflows.md#access-reviewyml) | 1 a quarter* | Your GitHub access service, or a GitHub App that opens pull requests |
| [`secret-scan`](workflows.md#secret-scanyml) | 1 | Nothing |
| [`security-fix`](workflows.md#security-fixyml) | 2 a run, so 8 a day when it runs every 6 hours. 2 more when a build of `main` finds a new one | The [Jumpstart-sf Write app](https://github.com/jumpstartsf/modules/blob/main/docs/monitoring.md#jumpstart-sf-write-optional), for pull requests that open by themselves |
| [`security-label`](workflows.md#security-labelyml) | 1 per pull request that changes a lock file | Nothing |
| [`jumpstart-report`](workflows.md#jumpstart-reportyml) | 1 a night | An `infra/jumpstart.yaml`. `gws-identity` and a Cloudflare read-only key for those parts |
| [`jumpstart-evidence`](workflows.md#jumpstart-evidenceyml) | 1 a night | `aws-log-archive` with the evidence locker on |
| [`jumpstart-evidence-export`](workflows.md#jumpstart-evidence-exportyml) | 1* | Snapshots that `jumpstart-evidence` saved |
| [`sandbox-cleanup`](workflows.md#sandbox-cleanupyml) | 5 a night* | `aws-organization` with sandbox accounts on |
| [`drift-report`](workflows.md#drift-reportyml) | 5 a night | `terraform-plan` in the same run, with `keep_changes: true` |
| [`runner-fallback`](workflows.md#runner-fallbackyml) | 1 | CI runners of your own, and the [Jumpstart-sf app](https://github.com/jumpstartsf/modules/blob/main/docs/runners.md#when-none-of-your-machines-is-free) to start it |

`terraform-plan` can also cost $0.01 in AWS: it asks Cost Explorer once when a
pull request puts an account you already had under Jumpstart's guardrails.
