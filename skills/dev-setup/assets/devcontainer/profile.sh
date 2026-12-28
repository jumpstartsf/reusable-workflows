# Loaded by every terminal in the dev container, and by `dev`.
# To add an alias or a setting for everyone, add it here.
set -a
[ ! -f /workspace/.devcontainer/local.env ] || . /workspace/.devcontainer/local.env
set +a
