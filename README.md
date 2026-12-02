# NVIDIA Linux firmware

Firmware archives for [nvdriver](https://github.com/LIghtJUNction/nvdriver).
The catalog is discovered from NVIDIA's official Linux driver indexes for
[x86_64](https://download.nvidia.com/XFree86/Linux-x86_64/),
[aarch64](https://download.nvidia.com/XFree86/Linux-aarch64/), and
[x86](https://download.nvidia.com/XFree86/Linux-x86/).

## Release format

Each driver version uses tag `linux-v<VERSION>`. The workflow builds all
architectures for a version before publishing its immutable release. Every
architecture follows the same naming scheme:

| Asset | Contents |
| --- | --- |
| `nvidia-linux-<arch>-<version>-firmware.tar.zst` | Firmware, license notices and `manifest.json` |
| `nvidia-linux-<arch>-<version>-firmware.tar.zst.sha256` | Archive checksum |
| `nvidia-linux-<arch>-<version>-firmware.json` | Source URL, verification checksum, file inventory and individual SHA-256 hashes |

The archive uses `files/` for standalone firmware, `embedded/` for named
firmware and bindata symbols from the driver objects, and `licenses/` for
license notices. Paths under `files/` follow the installer layout. Embedded
paths identify the source object, archive and label. Their bytes are stored
as found in the ELF symbol, including any original compression.
Recognizable legacy PGRAPH archives also include their extracted entries,
indexed by offset in the source object. The pinned envytools extractor adds
identified video microcode for its tested legacy versions.

## Workflow

Run **Publish NVIDIA Linux firmware** with `versions=all` to cover the full
official catalog, `latest` to process the newest indexed release across
its available architectures, or a space-separated list for specific versions.
The scheduled run uses `latest`. The workflow verifies the installers against
NVIDIA's published checksums or the self-extracting installer's embedded check.
Each job uploads a JSON
inventory that records missing installers, versions with no identifiable
firmware, extraction failures, and packages whose redistribution terms
could not be confirmed. Installer catalogs can contain legacy packages
with no standalone firmware and stripped driver objects whose embedded
firmware has no symbol to identify it.

The firmware is subject to the NVIDIA terms included in the archive.
The packaging scripts are available under 0BSD.

Existing [legacy releases](https://github.com/LIghtJUNction/nvdriver-firmware/releases)
retain their URLs, including the
[580.178.04 AUR bundle](https://github.com/LIghtJUNction/nvdriver-firmware/releases/tag/v580.178.04-aur).
