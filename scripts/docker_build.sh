#!/usr/bin/env bash
set -euo pipefail

if [[ "$#" -ne 3 ]]; then
  echo "usage: docker_build.sh <context-dir> <project-root> <smoke-tag>" >&2
  exit 2
fi

context_dir="$1"
project_root="$2"
smoke_tag="$3"

# build-args.env is generated from validated metadata; all values are shell-quoted.
set -a
# shellcheck source=/dev/null
source "${context_dir}/build-args.env"
set +a

docker buildx build \
  --platform linux/amd64 \
  --load \
  --file "${project_root}/Dockerfile" \
  --build-arg "ONECAT_CHANNEL=${ONECAT_CHANNEL}" \
  --build-arg "ONECAT_VERSION=${ONECAT_VERSION}" \
  --build-arg "ONECAT_LICENSE=${ONECAT_LICENSE}" \
  --build-arg "ONECAT_REVISION=${ONECAT_REVISION}" \
  --build-arg "ONECAT_UPSTREAM_REPOSITORY=${ONECAT_UPSTREAM_REPOSITORY}" \
  --build-arg "ONECAT_UPSTREAM_REF=${ONECAT_UPSTREAM_REF}" \
  --build-arg "ONECAT_TAG=${ONECAT_TAG}" \
  --build-arg "ONECAT_CREATED=${ONECAT_CREATED}" \
  --build-arg "ONECAT_ARTIFACT_NAME=${ONECAT_ARTIFACT_NAME}" \
  --build-arg "ONECAT_ARTIFACT_SHA256=${ONECAT_ARTIFACT_SHA256}" \
  --build-arg "ONECAT_ARTIFACT_SIZE=${ONECAT_ARTIFACT_SIZE}" \
  --build-arg "ONECAT_V100_HARDWARE_VALIDATED=${ONECAT_V100_HARDWARE_VALIDATED}" \
  --tag "${smoke_tag}" \
  "${context_dir}"
