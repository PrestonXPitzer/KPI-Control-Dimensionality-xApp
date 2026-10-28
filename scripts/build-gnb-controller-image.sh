#!/usr/bin/env bash
# Build the local, pinned gNB image containing the experiment-only MAC
# controller. The target rebuild starts from the matching full OAI build image.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
revision="1c2f4d3c2e68181cdef9f426d161163147ad4b77"
image="ranlab-oai-gnb-controller:${revision}"

if ! docker image inspect "ranlab-oai-build:${revision}" >/dev/null; then
  printf 'Missing pinned build image: ranlab-oai-build:%s\n' "$revision" >&2
  printf 'Build it with the repository OAI build workflow before running this targeted rebuild.\n' >&2
  exit 2
fi
docker build --tag "ranlab-oai-gnb-controller-build:${revision}" \
  --file "$repo_root/vendor/oai/Dockerfile.gnb-controller-rebuild" "$repo_root/vendor/oai"
stage="$(mktemp -d)"
container="$(docker create "ranlab-oai-gnb-controller-build:${revision}")"
trap 'docker rm -f "$container" >/dev/null 2>&1 || true; rm -rf "$stage"' EXIT
docker cp "$container:/oai-ran/cmake_targets/ran_build/build/libtelnetsrv.so" "$stage/libtelnetsrv.so"
docker cp "$container:/oai-ran/cmake_targets/ran_build/build/libtelnetsrv_ranlab.so" "$stage/libtelnetsrv_ranlab.so"
docker cp "$container:/oai-ran/cmake_targets/ran_build/build/nr-softmodem" "$stage/nr-softmodem"
patch_sha="$(sha256sum "$repo_root/vendor/oai/patches/gnb-mac-control.patch" | awk '{print $1}')"
sed "s/org.ranlab.gnb_mac_control_patch_sha256=\"unbuilt\"/org.ranlab.gnb_mac_control_patch_sha256=\"${patch_sha}\"/" \
  "$repo_root/vendor/oai/Dockerfile.nrGNb.controller" > "$stage/Dockerfile"
docker build --no-cache --tag "$image" "$stage"
docker image inspect "$image" --format '{{.Id}} {{index .Config.Labels "org.opencontainers.image.revision"}} {{index .Config.Labels "org.ranlab.gnb_mac_control_patch_sha256"}}'
