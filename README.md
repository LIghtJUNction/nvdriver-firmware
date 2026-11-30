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
