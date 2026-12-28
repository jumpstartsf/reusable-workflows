# The dev container for this app. Yours to change: add what your team needs.
#
# TODO: the app's language at the version CI uses, in its slim image. Go has no
# slim image: see references/stacks.md.
FROM public.ecr.aws/docker/library/TODO

# A second language, such as Node for the front end, comes from its own image of
# the same Debian release. Add a stage above the FROM line and copy from it:
#   FROM public.ecr.aws/docker/library/node:TODO-slim AS node
#   COPY --from=node /usr/local /opt/node   # and /opt/node/bin on the PATH below

# TODO: add the app's own packages, each with why it is here.
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl git less procps \
    && rm -rf /var/lib/apt/lists/*

# Everything runs as this user, never as root. Node's image already has a user
# with id 1000: rename it instead (references/stacks.md).
RUN useradd --create-home --uid 1000 --shell /bin/bash dev \
 && echo '. /workspace/.devcontainer/profile.sh' >> /etc/bash.bashrc
ENV PATH="/workspace/.devcontainer/bin:$PATH"
USER dev
WORKDIR /workspace
