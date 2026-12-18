#!/usr/bin/env bash
set -euo pipefail
# Use the published filename, including its variable-length commit hash.
asset=${2##*/}
build=${asset#"Hydra-Neo-$1-"}
build=${build%-amd64.deb}
[[ $build =~ ^[0-9a-f]+$ ]] || { echo "Unexpected Hydra asset $asset" >&2; exit 1; }
sed -i "s/^_build=.*/_build=$build/" PKGBUILD
