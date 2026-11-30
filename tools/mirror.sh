#!/usr/bin/env bash
# SPDX-License-Identifier: 0BSD
set -euo pipefail

repository=${GITHUB_REPOSITORY:?missing repository}
archive=https://archive.archlinux.org/packages/n/nvidia-utils
mirror=https://geo.mirror.pkgbuild.com/extra/os/x86_64
curl_opts=(--fail --silent --show-error --location --retry 2 --connect-timeout 15 --max-time 240)
index=$(curl "${curl_opts[@]}" "$archive/")
package=$(printf '%s\n' "$index" |
    sed -nE 's/.*href="(nvidia-utils-[0-9]+\.[0-9]+\.[0-9]+-[0-9.]+-x86_64\.pkg\.tar\.zst)".*/\1/p' |
    sort -V | tail -n 1)
[[ -n $package ]]
version=${package#nvidia-utils-}
version=${version%%-*}
tag="v$version"

kinds=(gsp ucodes)
existing=
release_exists=false
if existing=$(gh release view "$tag" --repo "$repository" --json assets --jq '.assets[].name' 2>/dev/null); then
    release_exists=true
fi

missing=()
for kind in "${kinds[@]}"; do
    asset="nvdriver-$kind-$version.tar.zst"
    for name in "$asset" "$asset.sha256"; do
        if ! grep -Fxq "$name" <<<"$existing"; then
            missing+=("$name")
        fi
    done
done
if (( ${#missing[@]} == 0 )); then
    echo "Firmware $version is already published"
    exit 0
fi

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
echo "Fetching $package"
if ! curl "${curl_opts[@]}" "$mirror/$package" -o "$work/$package"; then
    curl "${curl_opts[@]}" "$archive/$package" -o "$work/$package"
fi
curl "${curl_opts[@]}" "$archive/$package.sig" -o "$work/$package.sig"
pacman-key --verify "$work/$package.sig" "$work/$package"

bsdtar -xOf "$work/$package" usr/share/licenses/nvidia-utils/LICENSE > "$work/NVIDIA-FIRMWARE-LICENSE"

# Do not publish future source packages if NVIDIA removes the redistribution grant.
grep -Fq 'Distribute the SOFTWARE provided for use with operating system kernels' "$work/NVIDIA-FIRMWARE-LICENSE"
for kind in "${kinds[@]}"; do
    asset="nvdriver-$kind-$version.tar.zst"
    if grep -Fxq "$asset" <<<"$existing" && grep -Fxq "$asset.sha256" <<<"$existing"; then
        continue
    fi
    if grep -Fxq "$asset" <<<"$existing"; then
        gh release download "$tag" --repo "$repository" --pattern "$asset" --dir "$work"
        (cd "$work" && sha256sum "$asset" > "$asset.sha256")
        continue
    fi
    for group in ga10x tu10x; do
        name="${kind}_$group.bin"
        bsdtar -xOf "$work/$package" "usr/lib/firmware/nvidia/$version/$name" > "$work/$name"
    done
    bash "$(dirname "$0")/bundle.sh" "$version" "$work" "$work" "$kind"
    if grep -Fxq "$asset.sha256" <<<"$existing"; then
        gh release download "$tag" --repo "$repository" --pattern "$asset.sha256" \
            --output "$work/$asset.published.sha256"
        cmp "$work/$asset.published.sha256" "$work/$asset.sha256"
    fi
done

uploads=()
for name in "${missing[@]}"; do
    uploads+=("$work/$name")
done
if "$release_exists"; then
    gh release upload "$tag" "${uploads[@]}" --repo "$repository"
else
    gh release create "$tag" "${uploads[@]}" \
        --repo "$repository" --target "$GITHUB_SHA" --title "NVIDIA GSP $version" \
        --notes "Extracted unchanged from the signed [Arch Linux package]($archive/$package). Includes the NVIDIA Driver License Agreement."
fi
