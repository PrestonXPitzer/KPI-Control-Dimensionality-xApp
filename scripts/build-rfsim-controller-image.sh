#!/usr/bin/env bash
# Build the local, pinned OAI UE image that contains the RFsim telnet patch.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
revision="1c2f4d3c2e68181cdef9f426d161163147ad4b77"
build_root="${1:-${TMPDIR:-/tmp}/ranlab-oai-${revision}}"
arch="${TARGETARCH:-amd64}"
image="ranlab-oai-nr-ue-rfsim:${revision}"

if [[ -e "$build_root" ]]; then
  printf 'Refusing to reuse existing build directory: %s\n' "$build_root" >&2
  exit 2
fi

git clone --filter=blob:none https://github.com/OPENAIRINTERFACE/openairinterface5g.git "$build_root"
git -C "$build_root" checkout --detach "$revision"
git -C "$build_root" submodule update --init --recursive
patch -d "$build_root" -p1 < "$repo_root/vendor/oai/patches/rfsim-setimpairment.patch"

docker build --build-arg "TARGETARCH=$arch" --target ran-base \
  --tag "ranlab-oai-base:${revision}" --file "$build_root/docker/Dockerfile.base.ubuntu" "$build_root"
docker tag "ranlab-oai-base:${revision}" ran-base:latest
docker build --target ran-build --tag "ranlab-oai-build:${revision}" \
  --file "$build_root/docker/Dockerfile.build.ubuntu" "$build_root"
stage="$(mktemp -d)"
container="$(docker create "ranlab-oai-build:${revision}")"
trap 'docker rm -f "$container" >/dev/null 2>&1 || true; rm -rf "$stage"' EXIT
docker cp "$container:/oai-ran/cmake_targets/ran_build/build/librfsimulator.so" "$stage/librfsimulator.so"
docker cp "$container:/oai-ran/cmake_targets/ran_build/build/libtelnetsrv.so" "$stage/libtelnetsrv.so"
cp "$repo_root/vendor/oai/Dockerfile.nrUE.rfsim-controller" "$stage/Dockerfile"
docker build --tag "$image" "$stage"
docker image inspect "$image" --format '{{.Id}} {{index .Config.Labels "org.opencontainers.image.revision"}}'
