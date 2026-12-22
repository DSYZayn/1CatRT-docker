#!/usr/bin/env bash
set -euo pipefail

if [[ "$#" -ne 6 ]]; then
  echo "usage: smoke_image.sh <image> <version> <channel> <source-sha> <tag> <artifact-sha256>" >&2
  exit 2
fi

image="$1"
version="$2"
channel="$3"
source_sha="$4"
tag="$5"
artifact_sha256="$6"

test "$(docker run --rm --platform linux/amd64 --entrypoint onecat "${image}" --version)" = "onecat ${version}"
docker run --rm --platform linux/amd64 --entrypoint onecat "${image}" --help >/dev/null
docker run --rm --platform linux/amd64 --entrypoint onecat "${image}" serve --help >/dev/null

uid="$(docker run --rm --platform linux/amd64 --entrypoint id "${image}" -u)"
if [[ -z "${uid}" || "${uid}" == "0" ]]; then
  echo "ERROR: image does not run as a non-root user (uid=${uid})" >&2
  exit 1
fi

docker run --rm --platform linux/amd64 --entrypoint sh "${image}" -c '
  set -eu
  test -w "${ONECAT_CACHE_DIR}"
  test -d "${ONECAT_BACKEND_LIB_DIR}"
  test -f /usr/local/lib/lib1cat_sm70.so
  test -f /usr/local/share/1catrt/provenance.json
  test -f /usr/local/share/licenses/1catrt/LICENSE
  test -f /usr/local/share/licenses/1catrt/NOTICE
  probe="${ONECAT_CACHE_DIR}/.write-probe"
  : > "${probe}"
  rm -f "${probe}"
  ! ldd /usr/local/bin/onecat | grep -q "not found"
  ! ldd /usr/local/lib/lib1cat_sm70.so | grep -q "not found"
'

test "$(docker image inspect "${image}" --format '{{.Os}}/{{.Architecture}}')" = "linux/amd64"
test "$(docker image inspect "${image}" --format '{{ index .Config.Labels "io.github.1catrt.channel" }}')" = "${channel}"
test "$(docker image inspect "${image}" --format '{{ index .Config.Labels "io.github.1catrt.version" }}')" = "${version}"
test "$(docker image inspect "${image}" --format '{{ index .Config.Labels "io.github.1catrt.source.sha" }}')" = "${source_sha}"
test "$(docker image inspect "${image}" --format '{{ index .Config.Labels "io.github.1catrt.tag" }}')" = "${tag}"
test "$(docker image inspect "${image}" --format '{{ index .Config.Labels "io.github.1catrt.artifact.sha256" }}')" = "${artifact_sha256}"
test "$(docker image inspect "${image}" --format '{{ index .Config.Labels "io.github.1catrt.v100-hardware-validated" }}')" = "false"
test -n "$(docker image inspect "${image}" --format '{{json .Config.Healthcheck.Test}}')"

echo "image smoke passed: ${image} version=${version} channel=${channel} uid=${uid}"
