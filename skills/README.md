# Skills

Instructions for AI agents.

- [`jumpstart-access-request`](jumpstart-access-request/SKILL.md): turns a
  request from Jumpstart's access portal into a pull request that adds one
  access grant. The agent only prepares the change; people approve it. The
  [`access-request`](../docs/workflows.md#access-requestyml) workflow now does
  this with no AI model or key, so use that instead.
- [`dev-setup`](dev-setup/SKILL.md): reads an app's repo and gives it a dev
  container of its own, then proves that a fresh clone builds, starts and runs
  its tests. You run it yourself.

## Give your app a dev container

Open your app's repo in [Claude Code](https://claude.ai/code), or another coding
agent, and paste:

```text
Set up a dev container for the app in this repo with Jumpstart's dev-setup skill.
Clone https://github.com/jumpstartsf/reusable-workflows (branch v1) to a temporary folder outside this repo, read skills/dev-setup/SKILL.md in it, and follow it from start to finish on a new branch.
Then open a pull request with your report as its description. Don't merge it.
Never ask me to paste a password, key or token. List what's missing by name in the report.
```

It opens a pull request for you to review. The files in it are yours and need
nothing from Jumpstart. On GitHub it also adds a check that tests the container
again when a pull request changes it, which uses Actions minutes in a private
repo.

**Tried on** six public apps in Node, Python, Go, Ruby and PHP. **Not tried** on
private packages: expect to add access to those yourself.

Skills are released together with the workflows. Their source is Jumpstart's
own skill collection, so changes made here are overwritten.
