#!/usr/bin/env bash
# SPDX-License-Identifier: 0BSD
set -euo pipefail

version=580.178.04
driver_commit=85f84d31e2140209f88925a06c21f54fca672978
nvidia_repo=https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2404/x86_64
stock_source="nvidia-kernel-source-580-open_${version}-1ubuntu1_amd64.deb"
stock_firmware="nvidia-firmware-580_${version}-1ubuntu1_amd64.deb"
downloads=${1:?usage: bundle-r580.sh DOWNLOAD_DIR OUTPUT_DIR}
output=${2:?usage: bundle-r580.sh DOWNLOAD_DIR OUTPUT_DIR}
asset="nvdriver-r580-firmware-$version.tar.zst"
mkdir -p "$downloads" "$output"

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
curl_opts=(--fail --silent --show-error --location --retry 2 --connect-timeout 15 --max-time 240)
for file in "$stock_source" "$stock_firmware"; do
    if [[ ! -f "$downloads/$file" ]]; then
        curl "${curl_opts[@]}" "$nvidia_repo/$file" -o "$work/$file"
        mv -- "$work/$file" "$downloads/$file"
    fi
done
(
    cd "$downloads"
    sha256sum --check <<EOF
c9ee5284527b3e9bcdbfaa3c71e6c5e31c7be12df50ca5ab010527db4b8601a6  $stock_source
b8f0a99f6f1e9f4ff91e1b30f6109509cb72fc2b6ac6cec76e9d050ef98e24b3  $stock_firmware
EOF
)

stage="$work/stage"
mkdir -p "$stage/nvidia/$version"
ar p "$downloads/$stock_source" data.tar.xz |
    bsdtar -xOf - "./usr/src/nvidia-$version/nvidia/nv-kernel.o_binary" > "$work/nv-kernel.o_binary"
ar p "$downloads/$stock_source" data.tar.xz |
    bsdtar -xOf - ./usr/share/doc/nvidia-kernel-source-580-open/copyright > "$stage/BOOT-UCODE-LICENSE"

fw_archive="./lib/firmware/nvidia/$version"
ar p "$downloads/$stock_firmware" data.tar.xz |
    bsdtar -xOf - ./usr/share/doc/nvidia-firmware-580/copyright > "$stage/NVIDIA-FIRMWARE-LICENSE"
ar p "$downloads/$stock_firmware" data.tar.xz |
    bsdtar -xf - -C "$work" "$fw_archive/gsp_ga10x.bin" "$fw_archive/gsp_tu10x.bin"
install -m644 -t "$stage/nvidia/$version" "$work/$fw_archive"/gsp_*.bin

for license in "$stage/BOOT-UCODE-LICENSE" "$stage/NVIDIA-FIRMWARE-LICENSE"; do
    grep -Fq 'Distribute the SOFTWARE provided for use with operating system kernels' "$license"
done
extractor=extract_gsp_boot_ucode.py
curl "${curl_opts[@]}" \
    "https://raw.githubusercontent.com/LIghtJUNction/nvdriver/$driver_commit/tools/$extractor" \
    -o "$work/$extractor"
(
    cd "$work"
    printf '%s  %s\n' 9e7d7b260187a7814ac4c5158ebc1c5304715a9c7901ca83ec6e28851f077760 "$extractor" |
        sha256sum --check
)
python3 "$work/$extractor" --rm-object "$work/nv-kernel.o_binary" --chip all --out-dir "$stage/nvidia"

tar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner --mode=u=rwX,go=rX \
    -C "$stage" -cf - BOOT-UCODE-LICENSE NVIDIA-FIRMWARE-LICENSE nvidia |
    zstd --quiet -10 -o "$work/$asset"
mv -- "$work/$asset" "$output/$asset"
(cd "$output" && sha256sum "$asset" > "$asset.sha256")
