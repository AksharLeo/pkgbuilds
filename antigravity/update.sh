#!/usr/bin/env bash
set -euo pipefail
build=$(curl -fsSL --compressed --retry 2 --max-time 30 https://antigravity.google/download |
    grep -oE 'antigravity-hub/[0-9.]+-[0-9]+' |
    awk -F '[/-]' -v version="$1" '$3 == version {print $4}' | sort -u)
[[ $build =~ ^[0-9]+$ ]] || { echo "Expected one build for $1" >&2; exit 1; }
sed -i "s/^_build=.*/_build=$build/" PKGBUILD
