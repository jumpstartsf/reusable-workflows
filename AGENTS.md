# Agent guide: reusable-workflows

For agents and people changing the workflows in this repo. They run in other
organizations' repos with cloud credentials, and callers on `@v1` get every
merge on their next run. To use the workflows, start with the
[README](README.md).

## Rules

**Compatibility**

- `v1` never breaks a caller. Add inputs only with defaults; never remove or
  rename an input or output, or need a permission callers don't already grant.
  A change that can't meet that goes in a new file (`<name>-v2.yml`).
- Never rename the GitHub variables the workflows read: `AWS_ACCOUNT_ID`,
  `AWS_REGION`, `SOURCE_ENVIRONMENT`, `SOURCE_AWS_ACCOUNT_ID`,
  `AWS_MGMT_ACCOUNT_ID`, `AWS_EVIDENCE_ACCOUNT_ID`, `CLOUDFLARE_ACCOUNT_ID`,
  `JUMPSTART_RUNNERS` and `JUMPSTART_RUNNERS_FIRST_TRY`.
- AWS names follow Jumpstart's naming by default. An override is an optional
  input that defaults to empty. Check it against AWS's naming rules.

**Security**

- Never put `${{ inputs.* }}`, `${{ github.event.* }}` or any other value from
  a caller or user directly in a `run:` script. Pass it through `env:` and
  quote it (`"$NAME"`).
- Pin every action to a full commit SHA with its version in a comment, and
  every container image by digest. Never use `trivy-action`, `setup-trivy` or a
  scanner from a moving tag.
- Grant each job the least permission it needs. Scan, build and test jobs get
  `contents: read` and no secrets.
- Sign in to AWS with the OIDC token file, straight to the account a job works
  in. Never add stored keys or chain roles through another account.
- Pull request jobs use read-only credentials. Write credentials come only from
  a GitHub environment that deploys from `main`, or from release tags for
  production. Callers pass each one by name, and one that isn't passed arrives
  empty, so give a secret here the name it has in GitHub.
- Checkout uses `persist-credentials: false`.
- A job that can write, or sign in as more than a reader, takes its machine only from
  `inputs.runner`. Anyone who can push can edit the `JUMPSTART_RUNNERS` variables.
- Validate account IDs and regions before using them.
- Never upload a JSON plan, and never print a secret scan's finding. The report
  on a pull request takes every value through `seen`, which hides sensitive
  ones, and prints names with `code`, so they can't add Markdown.

**Behavior**

- Any run can be cancelled at any moment: GitHub kills the step 10 seconds
  later. Plans take no lock, applies run Terraform through `tf`, and a step
  that makes several changes can be re-run after any of them. Where every
  waiting run matters, set `queue: max`. Add a test to `tests/` for a new step
  that changes something.
- `terraform-apply` runs only stacks it finds under `infra_dir`, and never puts an older
  `infra/` back: a re-run or an old release stops when it changed since. Only an admin
  can go back to an earlier release, by hand.
- `access-approval`, `secret-scan`, `release-resolve`, `release-tag` and
  `release-hotfix` fail closed: on an error, or anything they can't read, they fail. They take their
  rules from the base branch, never from the pull request.
- `ci-scope` leaves a check out only when it is sure, and nothing on any error. A job
  that uses it keeps `!cancelled()`, and `scope / What to check` is a required check,
  because GitHub counts a skipped check as passed.
- A person's own approval never counts toward access they get. In `jumpstart.yaml`, only
  the keys in `ORDINARY` need no admin, so a new key is safe until someone adds it there.
- Images are built only in `container-build` and deployed by digest, and Workers
  are bundled only in `worker-build`. A release never builds, except what a
  hotfix changed.
- `worker-deploy` and `pages-deploy` hold a key, so they never check out the repo or
  run the app's scripts or its own copy of wrangler. When you bump wrangler there,
  bump its integrity too, in both.
- `pages-deploy` uploads only a bundle whose `tree` is the commit's own.
- A hotfix skips waiting, never approval. It ships the latest release plus the
  pull request's commits and nothing else, and no release goes out until `main`
  has it. Its tag's message (`Hotfix-Of:`, `Pull-Request:`) is a contract with
  the starter's `release.yml`.
- A pull request's image scan fails only on what it adds, compared with `main`'s
  parts list. With no list, everything counts as added.
- `main` fails on what a change added. One published later fails after 2 days
  (Critical) or 7 days (the rest) from when it was first seen (`since.json`; 0 means
  a change added it). `container-build`, `worker-build` and `image-rescan` hold the
  same numbers.
- An image is what its Dockerfile says. `container-build` patches one only on
  `main`, and only when a system package would otherwise stop the deploy. What it
  patched stays in `since.json`, or a pull request's unpatched image would seem to
  add it.
- A build of `main` works out the fix for every vulnerability it finds, right away, but
  not twice in 24 hours for the same ones (`image-fix-<service>` in the cache). A change
  to the Dockerfile comes only after a build without the cache still needed it.
- The fixes for a pull request are artifacts that Jumpstart's API reads by name:
  `security-fix` (`fixes.json`) and `security-fix-image-<service>`, both with
  `version: 1`. The API takes them only from runs of the default branch.
- No step runs `terraform destroy`, `import` or `state`.
- `terraform-apply` never applies a plan after which its own role wouldn't
  trust the run.
- `access_removal_types` holds only types whose deletion takes access away.
  Never a user, account, repo, zone or anything that holds data.
- `skip_envs` and `only_envs` work the same in `terraform-plan` and
  `terraform-apply`. In `terraform-apply`, `only_envs` runs only on a tag.
- `release-resolve`, `release-tag` and `release-hotfix` embed the same release
  script. Keep the copies identical; a test checks it.
- `release-publish` sends the service only what its `tag_release` function takes. The
  service decides what may be tagged, so no check for that belongs here.
- Bump a pinned tool's version and checksum together.

## Comments and docs

- Say what a thing is and how to use it, briefly. Leave out history and design
  reasoning. Keep a comment that stops someone from breaking something.
- A new input goes in [docs/workflows.md](docs/workflows.md), and a new
  workflow also in the [README](README.md) and, with its minutes and what it
  needs first, in [docs/costs.md](docs/costs.md). A test checks that.

## Before you open a pull request

1. Install the hook once per clone with `pre-commit install`, and run
   `pre-commit run --all-files`.
2. Lint: `pip install actionlint-py shellcheck-py && actionlint`.
3. Test, with `terraform` on the path:
   `pip install pyyaml && python3 -m unittest discover -s tests -v`.
4. Check the callers: copy the
   [starter's workflows](https://github.com/jumpstartsf/modules/tree/main/starter/.github/workflows)
   next to these, point `uses:` at `./.github/workflows/<file>.yml`, and run
   `actionlint` on the copy.
5. `end-to-end.yml` runs `container-build`, `worker-build` and `service-check`
   for real. A pull request runs only the parts whose files it changes (`areas`
   there), and `build`. Add a file there when one of them starts to use it. Try
   any other changed workflow from your branch's commit SHA before merging.
6. Title it so the version is right: `feat:` minor, `feat!:` major, anything
   else patch. Merging releases it; never tag by hand.

Change the [starter's callers](https://github.com/jumpstartsf/modules/tree/main/starter/.github/workflows)
in the same piece of work when an input changes. Edit `skills/` in Jumpstart's
skill collection, not here.
