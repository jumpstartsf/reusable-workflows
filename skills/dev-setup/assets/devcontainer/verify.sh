#!/usr/bin/env bash
# Proves a repo's dev container the way a new engineer meets it: a fresh clone,
# with nothing left over from this machine. Prints a table of what worked.
#
#   .devcontainer/verify.sh [repo]
#
# DEV_PORT picks another port. KEEP=1 leaves the containers and the clone, to
# look around in. Exits with 1 when the container is at fault, and with 2 when
# it works and only `dev check` or `dev test` failed.
set -uo pipefail

repo="$(cd "${1:-.}" && git rev-parse --show-toplevel)" || exit 1
[ -z "$(git -C "$repo" status --porcelain)" ] ||
  { echo "Commit your changes first: this tests a clone, which has only what is committed." >&2; exit 1; }

work="$(mktemp -d)"
logs="$work/logs" clone="$work/repo"
mkdir "$logs"
git clone --quiet --recurse-submodules "$repo" "$clone" || exit 1

dc() { docker compose -p "dev-setup-verify-$$" -f "$clone/.devcontainer/compose.yaml" "$@"; }
in_dev() { dc exec -T dev "$@"; }
# The clone belongs to whoever runs this, and the container's user has id 1000.
# Docker Desktop hides that difference; Linux does not.
as_root() { dc run --rm -T --user root --entrypoint "" dev "$@"; }

cleanup() {
  [ -z "${KEEP:-}" ] || { echo "Kept: $clone, logs in $logs"; return; }
  as_root chown -R "$(id -u)" /workspace >/dev/null 2>&1
  dc down --volumes --rmi local >/dev/null 2>&1
  rm -rf "$clone"
  [ "$failed" = 0 ] && rm -rf "$work" || echo "Full logs: $logs"
}
failed=0
trap cleanup EXIT

table="| Check | Result | Time |
| --- | --- | --- |"
plain() { sed $'s/\e\\[[0-9;]*m//g' "$1"; }   # without colors
# A long test run prints its failures far from the end, so look for them too.
show_failure() {
  echo "-- failed. Lines that look like the cause:"
  plain "$1" | grep -nE -A3 '^ *(--- FAIL|FAIL|FAILED|ERROR|Error|error|Failure|not ok|[0-9]+\) |✕|×|✗)' | head -n 80
  echo "-- The end of its output:"
  plain "$1" | tail -n 60
}
step() {   # step <name> <command...>
  local name="$1" began=$SECONDS result=pass log; shift
  log="$logs/${name// /-}.log"
  echo "== $name"
  "$@" >"$log" 2>&1 || { result="**fail**"; failed=$((failed == 1 ? 1 : ${on_failure:-1})); show_failure "$log"; }
  table+="
| $name | $result | $((SECONDS - began))s |"
  [ "$result" = pass ]
}
finish() { printf '\n%s\n' "$table"; [ -z "${GITHUB_STEP_SUMMARY:-}" ] || printf '%s\n\n' "$table" >>"$GITHUB_STEP_SUMMARY"; exit "$failed"; }

# Public registries limit how often you may pull, so try more than once.
build() {
  local try
  for try in 1 2 3 4 5 6; do dc build && dc pull --ignore-buildable && return; sleep $((try * 15)); done
  return 1
}
start() { as_root chown -R 1000 /workspace && dc up --detach --wait; }
app_answers() {
  local url try
  url="$(in_dev dev url)" || return 1
  dc exec -d dev bash -c 'dev up >/tmp/up.log 2>&1' || return 1
  for try in $(seq 150); do
    if curl --fail --silent --location --max-time 60 --output /dev/null "$url"; then echo "$url answered"; return; fi
    sleep 2
  done
  in_dev cat /tmp/up.log
  curl --silent --show-error --max-time 60 "$url" | head -c 2000
  return 1
}
clean() {
  local changed
  changed="$(in_dev git status --porcelain)" || return 1
  [ -z "$changed" ] || { echo "Setup changed or added files that Git tracks:"; echo "$changed"; in_dev git diff --stat; return 1; }
}

step "build the container" build || finish
step "start it and its services" start || finish
step "dev setup" in_dev dev setup || finish
step "repo unchanged by setup" clean
step "dev up answers from outside" app_answers
dc restart dev >/dev/null 2>&1   # stops the app
on_failure=2
step "dev check" in_dev dev check
# A test command that finds no tests passes too, so show what it ran.
step "dev test" in_dev dev test
plain "$logs/dev-test.log" |
  grep -iE '^([a-z0-9_./-]+ [a-z:]+: )?[^a-z]*([0-9]+ (tests?|runs?|examples?|passed)|tests?:? +[0-9]|test files|ran [0-9]|ok[ ,])' | tail -n 15
on_failure=1
step "dev setup again" in_dev dev setup
step "repo unchanged by all of it" clean
finish
