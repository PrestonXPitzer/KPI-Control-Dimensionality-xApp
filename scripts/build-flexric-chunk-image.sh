#!/usr/bin/env bash
# Rebuild only FlexRIC after changing xApp-side action lifecycle code.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
oai_revision="3ee895378d7d0f50120c6912d99ac0338d894161"
flexric_revision="18c3325091ad6890a706ebb2bba38d3c0fb741e5"
control_revision="ranlab-rc-mac-neural-v1"
image_revision="ranlab-rc-mac-dual-client-v1"
flexric_patch_digest="$(cat "$repo_root/vendor/e2/flexric-rc-control.patch" "$repo_root/vendor/e2/flexric-ack-outcome.patch" "$repo_root/vendor/e2/flexric-neural-control.patch" "$repo_root/vendor/e2/flexric-control-only.patch" "$repo_root/vendor/e2/flexric-m1-telemetry.patch" "$repo_root/vendor/e2/flexric-online-bridge.patch" | sha256sum | cut -c1-12)"
source_dir="$(mktemp -d "${TMPDIR:-/tmp}/ranlab-flexric.XXXXXX")"
trap 'rm -rf "$source_dir"' EXIT

git clone --filter=blob:none https://github.com/duranta-project/openairinterface5g.git "$source_dir/oai"
git -C "$source_dir/oai" checkout --detach "$oai_revision"
git -C "$source_dir/oai" submodule update --init --recursive
flexric_source="$source_dir/oai/openair2/E2AP/flexric"
actual_flexric="$(git -C "$flexric_source" rev-parse HEAD)"
if [[ "$actual_flexric" != "$flexric_revision" ]]; then
  printf 'Pinned OAI revision resolved FlexRIC %s, expected %s\n' "$actual_flexric" "$flexric_revision" >&2
  exit 2
fi

git -C "$flexric_source" apply --recount --exclude=src/ric/iApp/msg_handler_iapp.c \
  "$repo_root/vendor/e2/flexric-rc-control.patch"
git -C "$flexric_source" apply --unidiff-zero --recount \
  "$repo_root/vendor/e2/flexric-ack-outcome.patch"
git -C "$flexric_source" apply --unidiff-zero --recount \
  "$repo_root/vendor/e2/flexric-neural-control.patch"
git -C "$flexric_source" apply --recount \
  "$repo_root/vendor/e2/flexric-control-only.patch"
git -C "$flexric_source" apply --recount \
  "$repo_root/vendor/e2/flexric-m1-telemetry.patch"
git -C "$flexric_source" apply --recount \
  "$repo_root/vendor/e2/flexric-online-bridge.patch"

docker build --tag "ranlab-flexric:${flexric_revision}-${image_revision}" \
  --build-arg E2AP_VERSION=E2AP_V3 --build-arg KPM_VERSION=KPM_V3_00 \
  --label "org.ranlab.flexric.revision=${flexric_revision}" \
  --label "org.ranlab.e2.control.revision=${control_revision}" \
  --label "org.ranlab.e2.patch.digest=${flexric_patch_digest}" \
  --label "org.ranlab.xapp.control-isolation=separate-kpm-rc-clients" \
  --file "$flexric_source/docker/Dockerfile.flexric.ubuntu" "$flexric_source"

docker image inspect "ranlab-flexric:${flexric_revision}-${image_revision}" \
  --format '{{.RepoTags}} {{json .Config.Labels}}'
