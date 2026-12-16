# Skills

Agent skills that client workflows load at run time from this repo, at the
same `@latest` as the workflows, so a fix reaches every client on its next
run.

- `jumpstart-access-request/`: turns an access portal request issue into a
  one-line grant PR. Loaded by the client's `access-request.yml`.

The source of each skill is the Jumpstart agent-skills collection (its evals
live there). Copy the folder here without `evals/` when releasing; don't edit
it here.
