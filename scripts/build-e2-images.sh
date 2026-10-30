#!/usr/bin/env bash
# Build the separately pinned OAI E2 gNB and matching FlexRIC runtime images.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
oai_revision="3ee895378d7d0f50120c6912d99ac0338d894161"
flexric_revision="18c3325091ad6890a706ebb2bba38d3c0fb741e5"
control_revision="ranlab-rc-mac-neural-v1"
flexric_image_revision="ranlab-rc-mac-dual-client-v1"
oai_control_patch_digest="$(cat "$repo_root/vendor/e2/oai-rc-control.patch" "$repo_root/vendor/e2/oai-m1-telemetry.patch" "$repo_root/vendor/e2/oai-m1-rlc-timing.patch" "$repo_root/vendor/e2/oai-m1-rlc-lifecycle.patch" | sha256sum | cut -c1-12)"
flexric_patch_digest="$(cat "$repo_root/vendor/e2/flexric-rc-control.patch" "$repo_root/vendor/e2/flexric-ack-outcome.patch" "$repo_root/vendor/e2/flexric-neural-control.patch" "$repo_root/vendor/e2/flexric-control-only.patch" "$repo_root/vendor/e2/flexric-m1-telemetry.patch" "$repo_root/vendor/e2/flexric-online-bridge.patch" | sha256sum | cut -c1-12)"
e2ap_version="E2AP_V3"
kpm_version="KPM_V3_00"
source_dir="$(mktemp -d "${TMPDIR:-/tmp}/ranlab-e2-oai.XXXXXX")"
trap 'rm -rf "$source_dir"' EXIT

git clone --filter=blob:none https://github.com/duranta-project/openairinterface5g.git "$source_dir/oai"
git -C "$source_dir/oai" checkout --detach "$oai_revision"
git -C "$source_dir/oai" submodule update --init --recursive
actual_flexric="$(git -C "$source_dir/oai/openair2/E2AP/flexric" rev-parse HEAD)"
if [[ "$actual_flexric" != "$flexric_revision" ]]; then
  printf 'Pinned OAI revision resolved FlexRIC %s, expected %s\n' "$actual_flexric" "$flexric_revision" >&2
  exit 2
fi
git -C "$source_dir/oai" apply "$repo_root/vendor/e2/oai-rc-control.patch"
git -C "$source_dir/oai" apply --recount "$repo_root/vendor/e2/oai-m1-telemetry.patch"
git -C "$source_dir/oai" apply "$repo_root/vendor/e2/oai-m1-rlc-timing.patch"
git -C "$source_dir/oai" apply "$repo_root/vendor/e2/oai-m1-rlc-lifecycle.patch"
git -C "$source_dir/oai/openair2/E2AP/flexric" apply --recount --exclude=src/ric/iApp/msg_handler_iapp.c \
  "$repo_root/vendor/e2/flexric-rc-control.patch"
git -C "$source_dir/oai/openair2/E2AP/flexric" apply --unidiff-zero --recount \
  "$repo_root/vendor/e2/flexric-ack-outcome.patch"
git -C "$source_dir/oai/openair2/E2AP/flexric" apply --unidiff-zero --recount \
  "$repo_root/vendor/e2/flexric-neural-control.patch"
git -C "$source_dir/oai/openair2/E2AP/flexric" apply --recount \
  "$repo_root/vendor/e2/flexric-control-only.patch"
git -C "$source_dir/oai/openair2/E2AP/flexric" apply --recount \
  "$repo_root/vendor/e2/flexric-m1-telemetry.patch"
git -C "$source_dir/oai/openair2/E2AP/flexric" apply --recount \
  "$repo_root/vendor/e2/flexric-online-bridge.patch"

base_image="ranlab-oai-e2-base:${oai_revision}"
# The OAI build stage also compiles the pinned FlexRIC submodule, so include
# both patch stacks in its cache key. Otherwise an xApp/E2 encoder patch can
# silently reuse an image built with stale FlexRIC sources.
build_image="ranlab-oai-e2-build:${oai_revision}-${control_revision}-${oai_control_patch_digest}-${flexric_patch_digest}"
gnb_image="ranlab-oai-gnb-e2:${oai_revision}-${control_revision}"
flexric_image="ranlab-flexric:${flexric_revision}-${flexric_image_revision}"
docker build --build-arg TARGETARCH=amd64 --target ran-base --tag "$base_image" \
  --file "$source_dir/oai/docker/Dockerfile.base.ubuntu" "$source_dir/oai"

# Keep these build stages namespaced so E2 builds cannot replace Ranlab's
# existing baseline ran-base:latest / ran-build:latest images.
sed -i "s|FROM ran-base:latest AS ran-build|FROM ${base_image} AS ran-build|" \
  "$source_dir/oai/docker/Dockerfile.build.ubuntu"
# Preserve the upstream compiler/dependency caches when Buildx is available.
# Older hosts without it can still use the original cache-free fallback.
if ! docker buildx version >/dev/null 2>&1; then
  sed -i '/--mount=type=cache/d' "$source_dir/oai/docker/Dockerfile.build.ubuntu"
fi
if docker image inspect "$build_image" >/dev/null 2>&1; then
  printf 'Reusing pinned E2 build stage %s\n' "$build_image"
else
  docker build --target ran-build --tag "$build_image" \
    --build-arg "E2AP_VERSION=${e2ap_version}" --build-arg "KPM_VERSION=${kpm_version}" \
    --file "$source_dir/oai/docker/Dockerfile.build.ubuntu" "$source_dir/oai" \
    2>&1 | tee "$repo_root/artifacts/e2-image-build.log"
fi
sed -i "s|FROM ran-base:latest AS gnb-base|FROM ${base_image} AS gnb-base|; s|FROM ran-build:latest AS gnb-build|FROM ${build_image} AS gnb-build|" \
  "$source_dir/oai/docker/Dockerfile.gNB.ubuntu"
docker build --tag "$gnb_image" \
  --label "org.ranlab.oai.revision=${oai_revision}" \
  --label "org.ranlab.e2.control.revision=${control_revision}" \
  --label "org.ranlab.e2.patch.digest=${oai_control_patch_digest}" \
  --label "org.ranlab.e2ap.version=${e2ap_version}" \
  --label "org.ranlab.kpm.version=${kpm_version}" \
  --file "$source_dir/oai/docker/Dockerfile.gNB.ubuntu" "$source_dir/oai"

docker build --tag "$flexric_image" \
  --build-arg "E2AP_VERSION=${e2ap_version}" --build-arg "KPM_VERSION=${kpm_version}" \
  --label "org.ranlab.flexric.revision=${flexric_revision}" \
  --label "org.ranlab.e2.control.revision=${control_revision}" \
  --label "org.ranlab.e2.patch.digest=${flexric_patch_digest}" \
  --label "org.ranlab.xapp.control-isolation=separate-kpm-rc-clients" \
  --file "$source_dir/oai/openair2/E2AP/flexric/docker/Dockerfile.flexric.ubuntu" \
  "$source_dir/oai/openair2/E2AP/flexric" \
  2>&1 | tee -a "$repo_root/artifacts/e2-image-build.log"

docker build --tag ranlab-neural-sidecar:torch-cpu-v1 \
  --label "org.ranlab.neural.model-runtime=torch-2.14.1-cpu" \
  --file "$repo_root/neural/Dockerfile" "$repo_root/neural" \
  2>&1 | tee -a "$repo_root/artifacts/e2-image-build.log"

docker image inspect "$gnb_image" "$flexric_image" --format \
  '{{.RepoTags}} {{json .Config.Labels}}'
