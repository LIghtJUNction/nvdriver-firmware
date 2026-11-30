#!/usr/bin/env bash
# SPDX-License-Identifier: 0BSD
set -euo pipefail

version=${1:?missing firmware version}
source_dir=${2:?missing directory containing the firmware and license}
output_dir=${3:?missing output directory}
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
mkdir -p "$output_dir"
output_dir=$(realpath "$output_dir")
asset="nvdriver-gsp-$version.tar.zst"

files=(gsp_ga10x.bin gsp_tu10x.bin NVIDIA-FIRMWARE-LICENSE)
for file in "${files[@]}"; do
    test -s "$source_dir/$file"
done

tar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner \
    -C "$source_dir" -cf - "${files[@]}" |
    zstd --quiet --force -19 -o "$output_dir/$asset"

(cd "$output_dir" && sha256sum "$asset" > "$asset.sha256")
