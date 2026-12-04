#!/usr/bin/env bash
# Clone the pinned upstream PaperAgent checkout used by the external service.
#
# Upstream has NO LICENSE file. The project owner authorized using it as a separately
# deployed service only. This script downloads source to PAPERAGENT_SRC_DIR (gitignored by
# default); it never vendors upstream files into this repository.
#
# Usage:
#   scripts/fetch-paperagent.sh
#   PAPERAGENT_SRC_DIR=/srv/paperagent scripts/fetch-paperagent.sh
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UPSTREAM_URL="${PAPERAGENT_UPSTREAM_URL:-https://github.com/songhahaha66/PaperAgent.git}"
PINNED_COMMIT="275ef880dcd9da68d0e10afca629cadbed3219c8"
DEST="${PAPERAGENT_SRC_DIR:-${REPO_ROOT}/data/paperagent-src}"

if ! command -v git >/dev/null 2>&1; then
  echo "git is required" >&2
  exit 1
fi

if [ -e "${DEST}" ] && [ ! -d "${DEST}/.git" ]; then
  echo "refusing to use ${DEST}: it exists but is not a git checkout" >&2
  exit 1
fi

if [ ! -d "${DEST}/.git" ]; then
  echo "cloning ${UPSTREAM_URL} into ${DEST}" >&2
  mkdir -p "${DEST}"
  git -C "${DEST}" init -q
  git -C "${DEST}" remote add origin "${UPSTREAM_URL}"
fi

git -C "${DEST}" remote set-url origin "${UPSTREAM_URL}"

# Prefer a one-commit fetch. Some hosts disallow fetching arbitrary SHAs; fall back to a
# normal fetch before checking out the pinned commit.
if ! git -C "${DEST}" fetch --depth 1 origin "${PINNED_COMMIT}"; then
  echo "shallow pinned fetch failed; fetching the full repository" >&2
  git -C "${DEST}" fetch origin
fi
git -C "${DEST}" checkout --detach --force "${PINNED_COMMIT}"

ACTUAL="$(git -C "${DEST}" rev-parse HEAD)"
if [ "${ACTUAL}" != "${PINNED_COMMIT}" ]; then
  echo "expected ${PINNED_COMMIT}, got ${ACTUAL}" >&2
  exit 1
fi

echo "PaperAgent checkout: ${DEST}"
echo "Pinned commit:       ${ACTUAL}"
echo "License:             unspecified upstream (no LICENSE file); external service use only."
echo "Next: copy deploy/paperagent/.env.example to deploy/paperagent/.env, create .sandbox.env,"
echo "      provide OpenSandbox 1.1.1 plus the paperagent-research:workspace-v2 image, then run"
echo "      docker compose -f deploy/paperagent/docker-compose.yml up -d --build"
