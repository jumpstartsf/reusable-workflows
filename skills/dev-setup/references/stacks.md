# What usually goes wrong, by stack

Read the parts for this app. Each line is something that broke a real dev
container, or nearly did.

## Any app

- **Same database flavor as CI, not only the same version.** Alpine images sort
  text differently from Debian ones, so tests that check order can fail in one
  and pass in the other.
- **CI machines come with tools nobody wrote down**: `python3`, `jq`, `zip`,
  `psql`, `gh` and many more. A slim image has none of them, and a test that
  calls one fails without naming it. When a test passes in CI and fails here,
  look at the commands it runs first.
- **The scripts or tests say `localhost` for a database or other service.**
  Don't edit them. Give the dev container that service's network:
  `network_mode: service:db`, with the app's port published on `db` instead of
  `dev`. The repo's commands then work as written. Don't do it the other way
  round: a service on `dev`'s network loses it when `dev` restarts.
- **The app listens on 127.0.0.1**, so nothing reaches it from outside the
  container. Set its bind address to 0.0.0.0. The compose file still publishes
  the port on this machine only.
- **The app needs a random key to start.** Have `dev setup` write one to
  `.devcontainer/local.env` when that file isn't there. Don't commit a key, even
  a fake one: secret scanners will flag it.
- **An env var set for the whole container can change tests.** When CI sets a
  value only for tests, set it only in `dev test`. When the app needs one only to
  start, set it only in `dev up`.
- **Setup must leave Git clean.** If a generated file is tracked, use the
  command that writes it the same way CI does.
- **Image pulls fail with "too many requests".** Registries limit pulls without
  a sign-in, by network address, so a shared office or CI address reaches the
  limit sooner. It passes on a later try.
- **An editor stops at "additional privileges requested"** when it opens the
  container, though `docker compose build` works. That's an old Docker Compose
  (2.38 does it, 5.8 doesn't), not your files. Update it, or set
  `COMPOSE_BAKE=false`.
- **Hooks.** If the repo has Git hooks (`.pre-commit-config.yaml`, Husky,
  Lefthook), install them in `dev setup` with the repo's own tool. Don't add any.
- **Docker inside tests** (Testcontainers, a compose file for end-to-end tests):
  leave these out of `dev test` and say so. Giving the container the host's
  Docker socket gives it the host.
- **Tests that need a server on the internet** pass or fail with that server.
  Leave them in, and name them and the server in the report.
- **The app makes its tables on a first-run setup page.** Have `dev setup` start
  the app and send that page once, with a made-up account that `dev up` prints.
- **A service's image is only for Intel and AMD.** Set `platform: linux/amd64`
  so Apple laptops run it emulated, and say so in the report.
- **A version past its end of life**: use it, because it's what the app runs on,
  and say so in the report.
- **Browser tests** need Chrome and are slow: leave them out and say so, unless
  they are the app's only tests.
- **A second language** (Node for a Rails or PHP app's assets): copy it from its
  own slim image into `/opt/<language>`. Use one Debian release for everything: the
  newest that has images for all the versions you need. Old versions may only
  have `bookworm` or `bullseye`.

## Node

- The image already has a user with id 1000, so rename it:
  `usermod --login dev --home /home/dev --move-home node && groupmod --new-name dev node`
- pnpm puts its store in the repo when the home folder is on another disk, as it
  is here. Set `pnpm_config_store_dir=/home/dev/.pnpm-store`. pnpm before 11
  reads `npm_config_store_dir` instead.
- Install the package manager at the version in `package.json` (`packageManager`
  or `engines`).
- **`npm ci` refuses a lock file** that doesn't match `package.json`. Report it,
  and use `npm install --no-save`. That still rewrites a tracked `yarn.lock` next
  to it, so put the original back afterwards.
- Two lock files for one project: use the one CI or the Dockerfile uses, and
  report the other.
- Prisma needs `openssl`, and its client generated before the app or tests run.

## Python

- Keep the virtual environment in the home folder (`~/venv`) with its `bin` on
  the `PATH`, so it doesn't clash with one made outside the container.
- Slim images have no compiler. If a package has no wheel for this version, add
  `build-essential` and the `-dev` packages CI installs.
- `psycopg` without `[binary]` loads the system's `libpq5`.

## Ruby

- Gems go in the home folder: `GEM_HOME` and `BUNDLE_APP_CONFIG` set to
  `/home/dev/gems`, and its `bin` on the `PATH`.
- Building gems takes `build-essential libyaml-dev pkg-config`, and `libpq-dev`
  for Postgres.
- `bin/rails db:prepare` is safe to repeat. Run it for `RAILS_ENV=test` too.
- A server started by `bin/dev` needs `BINDING=0.0.0.0`.

## Go

- There is no slim image. Copy `/usr/local/go` from the official one into
  a slim Debian of the same release.
- `//go:embed` of a folder that Git ignores: nothing compiles, tests included,
  until the front end is built. Do that in `dev setup`.
- `go test` also runs `go vet`, so a package with no tests can still fail.
- `go test` counts packages, not tests. For the number, run it once with `-v`
  and count the lines that start with `--- `.
- `go test -race` needs `gcc` and `libc6-dev`.

## PHP

- Build extensions with `docker-php-ext-install`, from the list in
  `composer.json` and CI. Copy Composer from its own image.
- The default memory limit, 128 MB, is too low for most test suites. Use CI's.
- **Laravel's `artisan serve` hides env vars from the app.** Add `--no-reload`.
  Code changes still show, because PHP reads its files on each request.
- `APP_ENV` is `production` when nothing sets it, and then migrations ask for
  confirmation. Set `local`.

## Postgres and MySQL

- Postgres 18 and later keep their data in `/var/lib/postgresql`; earlier
  versions in `/var/lib/postgresql/data`. A volume on the wrong one stops the
  container or loses the data.
- MySQL starts twice the first time. Check its health over TCP, which it opens
  only the second time.
- Tests get a database of their own. If the app doesn't create it, mount a
  script that does, or use the one the repo has.
