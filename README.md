# nvdriver firmware

Versioned GSP firmware archives for [nvdriver](https://github.com/LIghtJUNction/nvdriver).
Each version has separate archives for the original NVIDIA GSP image and its
companion microcodes for GA10x and TU10x. Each archive includes the NVIDIA
license and a separate SHA-256 checksum.

The daily workflow checks the Arch Linux Archive for a new `nvidia-utils`
firmware version. It verifies the Arch package signature before extracting files
and publishes missing assets under the matching version tag. A driver package
should pin the same release version for both archives and verify their checksums.

The firmware remains subject to the NVIDIA Driver License Agreement included in
each archive. The packaging scripts are available under 0BSD.

The separate AD10x SEC2 scrubber release is produced by
`tools/bundle-ada-scrubber.py VERSION GENERATED_SOURCE OUTPUT`. Use
`g_bindata_ksec2GetBinArchiveSecurescrubUcode_AD10X.c` from the matching tag
of NVIDIA's open kernel modules. The archive includes the original production
firmware, signing records, source checksum, and NVIDIA MIT license.
