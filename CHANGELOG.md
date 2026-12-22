# Changelog

Every merge to `main` is released, with its notes on the
[releases page](https://github.com/jumpstartsf/reusable-workflows/releases).
This file covers the releases before that.

## v1.2.0 to v1.4.0

- New `semver-release`: versions and releases a repo on every merge, and moves
  the major tag. Call the workflows with `@v1` instead of `@latest`.
- `release-tag` reads the release app's key from the `release` environment. New
  input `tag`: set it to `false` to create the tag in a job of your own.

## v1.1.0

- `container-build` fails on High as well as Critical vulnerabilities that have
  a fix, and warns about lower ones.
- Runner classes: choose where each kind of job runs with the
  `JUMPSTART_RUNNERS` variable.

## v1.0.0

The first release.

- **Infrastructure:** `terraform-plan`, `terraform-apply` and
  `terraform-module-test`, with drift checks, security scans and a stop before
  anything is destroyed.
- **Services:** `container-build` and `ecs-deploy` build an image once, test and
  scan it, and deploy that same image to every environment.
- **Releases:** `release-tag` and `release-resolve` release to production from a
  reviewed pull request, without rebuilding.
- **Access:** `access-approval` and `access-cleanup` check and clean up
  time-boxed access grants. The `jumpstart-access-request` skill turns a portal
  request into a pull request.
- **Security:** `secret-scan` checks every commit in a pull request. AWS and
  Google sign-in uses GitHub OIDC, with no stored keys.
- **Reporting:** `jumpstart-report` writes the nightly status report.
