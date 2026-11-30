#!/usr/bin/env bash
# SPDX-License-Identifier: 0BSD
set -euo pipefail

archive=https://archive.archlinux.org/packages/n/nvidia-utils
index=$(curl -fsSL --retry 3 "$archive/")
package=$(printf '%s\n' "$index" |
    sed -nE 's/.*href="(nvidia-utils-[0-9]+\.[0-9]+\.[0-9]+-[0-9.]+-x86_64\.pkg\.tar\.zst)".*/\1/p' |
    sort -V | tail -n 1)
[[ -n $package ]]
version=${package#nvidia-utils-}
version=${version%%-*}
tag="v$version"

if gh release view "$tag" >/dev/null 2>&1; then
    echo "Firmware $version is already published"
    exit 0
fi

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
curl -fsSL --retry 3 "$archive/$package" -o "$work/$package"
curl -fsSL --retry 3 "$archive/$package.sig" -o "$work/$package.sig"
pacman-key --verify "$work/$package.sig" "$work/$package"

for name in gsp_ga10x.bin gsp_tu10x.bin; do
    bsdtar -xOf "$work/$package" "usr/lib/firmware/nvidia/$version/$name" > "$work/$name"
done
bsdtar -xOf "$work/$package" usr/share/licenses/nvidia-utils/LICENSE > "$work/NVIDIA-FIRMWARE-LICENSE"

# Do not publish future source packages if NVIDIA removes the redistribution grant.
grep -Fq 'Distribute the SOFTWARE provided for use with operating system kernels' "$work/NVIDIA-FIRMWARE-LICENSE"
bash "$(dirname "$0")/bundle.sh" "$version" "$work" "$work"
asset="nvdriver-gsp-$version.tar.zst"
gh release create "$tag" "$work/$asset" "$work/$asset.sha256" \
    --target "$GITHUB_SHA" --title "NVIDIA GSP $version" \
    --notes "Extracted unchanged from the signed [Arch Linux package]($archive/$package). Includes the NVIDIA Driver License Agreement."
