# nvdriver firmware

Versioned GSP firmware archives for [nvdriver](https://github.com/LIghtJUNction/nvdriver).
Each release contains the original NVIDIA GSP binaries for GA10x and TU10x,
the accompanying NVIDIA license, and a SHA-256 checksum for the archive.

The daily workflow checks the Arch Linux Archive for a new `nvidia-utils`
firmware version. It verifies the Arch package signature before extracting files
and publishes each firmware version once. A driver package should pin a release
version and checksum that match its GSP ABI.

The firmware remains subject to the NVIDIA Driver License Agreement included in
each archive. The packaging scripts are available under 0BSD.

The separate AD10x SEC2 scrubber release is produced by
`tools/bundle-ada-scrubber.py VERSION GENERATED_SOURCE OUTPUT`. Use
`g_bindata_ksec2GetBinArchiveSecurescrubUcode_AD10X.c` from the matching tag
of NVIDIA's open kernel modules. The archive includes the original production
firmware, signing records, source checksum, and NVIDIA MIT license.
