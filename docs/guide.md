# Guide

How the workflows fit together, and what to do when a run needs your help.
Inputs and permissions are in the [workflow reference](workflows.md).

## Signing in to the cloud

There are no cloud keys to store. Each job signs in with GitHub OIDC, straight
to the AWS account it works in, using a role that allows one kind of work:

| Role | Used for | Can be used from |
| --- | --- | --- |
| `aws-mgmt-terraform-plan-role`, `aws-<scope>-terraform-plan-role` | Read-only plans | Pull requests and `main`, only in the plan and drift workflows |
| `aws-mgmt-terraform-apply-role`, `aws-<scope>-terraform-apply-role` | Applying changes | The `infra` environment, or for production a release's own (`infra-prod`), only in the apply workflow |
| `aws-mgmt-terraform-release-role` | Reading and writing production's own state in a release | `infra-prod`, only in the apply workflow |
| `aws-<env>-<service>-deploy-role` | Deploying one service | That GitHub environment |

Workflows find the account and region in GitHub variables (`AWS_ACCOUNT_ID`,
`AWS_REGION`, `AWS_MGMT_ACCOUNT_ID`), which the Jumpstart modules set. You can
pass them as inputs instead.

## Write keys

Applies also need keys for GitHub, Cloudflare and Google sign-in. In your infra
repo, save them as secrets of the `infra` environment, which only `main` can
use: `CLOUDFLARE_API_TOKEN`, `TF_GITHUB_APP_ID`,
`TF_GITHUB_APP_INSTALLATION_ID`, `TF_GITHUB_APP_PRIVATE_KEY` and
`GOOGLE_IDP_CLIENT_SECRET`. Production applies from `infra-prod`. The apply on
`main` copies the Cloudflare token there when it has none.

Your workflow still passes each one by name, as the starter does. GitHub gives
the apply the environment's value, and an empty one, with no error, for a key
that [isn't passed](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows).

On GitHub Free, private repos have no environments, so save the keys as
repository secrets. A workflow on any branch can use those. Once you move to a
paid plan and apply from `infra`, the first green apply copies them there, and
its summary links to the page where you delete the old copies.

To replace a key, change it in the environment, in `infra-prod` too for the
Cloudflare token.

## GitHub without a stored key

Instead of an app key in your secrets, plans and applies can ask your own
[GitHub access service](https://github.com/jumpstartsf/github-access-app) for a
token that works for an hour. The app's key stays in AWS KMS in your management
account, where nothing can copy it, and AWS decides who gets which token:

| Function | Gives | To |
| --- | --- | --- |
| `<name>-read-settings-fn` | A token that only reads | `aws-mgmt-terraform-plan-role`: pull requests and the nightly check |
| `<name>-change-settings-fn` | A token that changes settings | `aws-mgmt-terraform-apply-role`: applies from the `infra` environment |

To use it, pass `github_access: aws-mgmt-github-access` to `terraform-plan`,
`terraform-apply` and `drift-report`, and leave the `app_auth` block out of the
`provider "github"` of your stacks. A stack that uses the GitHub provider then
gets a token of its own each time it runs. Other stacks get none.

Releases need no key either. [`release-publish`](workflows.md#release-publishyml)
asks the service's `<name>-tag-release-fn` to create the tag, which it does only
for a commit of `main` or an approved hotfix.

When there is no token, the run says why, and only the GitHub stacks are left
out of an apply. The function's log group in the management account,
`/aws/lambda/<name>-change-settings-fn`, has the rest.

## From pull request to production

```
pull request:   service-check and container-build ─> "<service> ready" (required check)
push to main:   build ─> test and scan ─> deploy to dev
release tag:    the image dev ran ─> deploy to prod
                the infra code dev ran ─> apply to prod
hotfix tag:     build ─> test and scan ─> deploy to prod
```

- An image is built once and identified by its digest. Each environment gets
  that same image in its own registry.
- `main` always stays deployable. Production runs only release tags
  (`vX.Y.Z`), created after a reviewed pull request.
- An app on Cloudflare Workers goes the same way with `worker-build` and
  `worker-deploy`. What moves from dev to prod is its bundle.
- A release never builds. It uses what already ran in dev, and stops if that
  run failed.
- A hotfix is the exception, for emergencies. It is the latest release plus one
  approved fix, built and tested once on its tag, and it skips dev. The next
  release is refused until `main` has the fix.

Cutting releases, hotfixes and rollbacks:
[Releases](https://github.com/jumpstartsf/modules/blob/main/docs/releases.md).

## Scanning

[Trivy](https://trivy.dev) scans Terraform and images, and
[gitleaks](https://github.com/gitleaks/gitleaks) scans commits for secrets.

| Where | What it checks | What fails it by default |
| --- | --- | --- |
| `terraform-plan` | Your Terraform, and secrets in `infra/` and `.github/` | Critical |
| `terraform-module-test` | Every module, and secrets in the repo | Critical |
| `container-build` | Vulnerabilities and secrets in the image, and the Dockerfile (advice only) | High and Critical with a fix available, and any secret |
| `worker-build` | Vulnerabilities in the packages the app ships | High and Critical with a fix available |
| `secret-scan` | Every commit in a pull request | Any secret |

- **A pull request fails only on vulnerabilities it adds.** Ones already
  on `main` show as warnings. So does a hotfix.
- **`main` gets time for new ones.** One published since its last build is a
  warning for 2 days (Critical) or 7 days (High), then fails. One that a change
  added fails at once.
- **Every build of `main` works out the fix for what it finds.** For a system package,
  that is a build without the cache or a change to your Dockerfile. Jumpstart opens the
  change as a pull request within 5 minutes.
- **A system package can't stop `main`.** If the fix isn't merged when the days run out,
  `container-build` installs the fixed package on top of the image and warns.
- **`security-fix` works out the update for a library.** Run it every few hours. A build
  of `main` also runs it when its scan finds a new one. It updates the lock file, checks that the vulnerability is gone, and leaves the result
  for Jumpstart, which opens the pull request. It holds no key that can write.
- **`security-label` marks the pull requests to merge first.** One that fixes a
  High or Critical vulnerability gets the labels `High Priority` and `Security`,
  whoever opened it.
- **Vulnerabilities with no fix yet aren't reported.**
- **`image-rescan` watches between builds.** Every day it checks each image that `main`
  hasn't built in the last 24 hours. It rebuilds an image when an
  updated system package fixes the problem, and tells you when a library needs
  a new version, and by when.
- **To accept a finding**, put `#trivy:ignore:<check>` above the resource with
  the reason, or add a `.trivyignore.yaml` at the repo root.

## Cancelling a run

You can cancel any run, at any time:

- **Plans** change nothing and take no state lock.
- **Applies** stop cleanly: Terraform finishes the change in hand, saves its
  state and releases its lock. The summary says which stacks it didn't reach.
  Run the apply again to finish.
- **Deploys** carry on in ECS. Cancelling only stops the watching. On
  Cloudflare, the summary says which version is live. Run the deploy again to
  finish.
- **Releases** finish when you re-run them.

Running an apply again uses the code it had at first. When `infra/` has changed
since, the apply refuses, and you start a new run on `main` instead. Only an admin
of the repo can apply a release by hand, for example to go back to an earlier one.

To save minutes, let a new push to a pull request cancel the run of the old one:

```yaml
concurrency:
  group: ci-${{ github.event.pull_request.number || github.run_id }}
  cancel-in-progress: true
```

Every run on `main` gets a group of its own, so none is cancelled. A release
needs them.

### A stack stays locked

If a runner died or a run was force-cancelled, the next apply of that stack
fails and its summary shows who holds the lock and since when.

1. Make sure the holder is done. `runner@...` is a CI run: look in the Actions
   tab for an apply still going. Anything else is a person's machine.
2. Read the log of the run that left the lock, and check what it was changing.
3. Delete the lock file, `<key>.tflock` in the state bucket (both are in the
   stack's `backend.hcl`), or run
   `terraform -chdir=infra/<stack> force-unlock <ID>` signed in to the
   management account.
4. Run the apply again. If it wants to create something that already exists,
   import it first.

## Bringing an existing setup

For a client that already uses AWS, Google, GitHub or Cloudflare, set
`existing_setup: true` in `jumpstart.yaml`. The first pull request then says what
would change in what they have, and the apply stops before it removes any of it.
To let something go, run the apply by hand with `allow_destroy`. More in the
modules' [existing setup guide](https://github.com/jumpstartsf/modules/blob/main/docs/existing-setup.md).

## Security

- **Read and write are separate.** Pull requests get read-only credentials.
  [Write keys](#write-keys) are secrets of the `infra` and `infra-prod`
  environments. Google has no read-only sign-in for its stack, so pull requests get
  none: they compare your config with what the last apply saw. Only `main` signs in.
- **Production trusts only releases.** Its roles refuse anything that runs from
  `main` or a pull request.
- **Access needs its approvers.** Every grant is checked on the pull request,
  and again before each apply.
- **Rules come from the base branch.** A pull request can't loosen the secret
  scan or the approval policy that checks it.
- **Forks are skipped.** They never get credentials.
- **A plan runs only known code.** [Modules and providers](workflows.md#terraform-planyml)
  come from a short list, and Terraform code that an app changed waits for a person.
- **Plans hide sensitive values.** Comments and summaries show Terraform's
  redacted output. The plan file itself is never uploaded.
