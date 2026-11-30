#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
"""Package the production AD10x SEC2 scrubber from NVIDIA's generated bindata."""

import argparse
import hashlib
import io
from pathlib import Path
import re
import struct
import subprocess
import tarfile
import tempfile
import zlib


def read_record(source, label):
    name = f"ksec2BinArchiveSecurescrubUcode_AD10X_BINDATA_LABEL_{label}"
    records = re.findall(
        rf'// FUNCTION: ksec2GetBinArchiveSecurescrubUcode_AD10X\("BINDATA_LABEL_{label}"\)\n'
        r'(?:^// [^\n]*\n)*?'
        r'^// DATA SIZE \(bytes\): (\d+)\n'
        r'^// COMPRESSED SIZE \(bytes\): (N/A|\d+)\n'
        r'(?:^//[^\n]*\n)*'
        rf'^static [^\n]* {name}_data\[\]\s*=\s*\{{([^}}]+)\}};',
        source,
        re.MULTILINE,
    )
    if len(records) != 1:
        raise ValueError(f"expected exactly one {label} record")
    plain_size, compressed_size, words = records[0]
    plain_size = int(plain_size)
    stored_size = plain_size if compressed_size == "N/A" else int(compressed_size)
    words = [word.strip() for word in words.strip().rstrip(",").split(",")]
    if not all(re.fullmatch(r"0x[0-9a-fA-F]{1,16}ULL", word) for word in words):
        raise ValueError(f"invalid 64-bit word in {label}")
    storage = b"".join(struct.pack("<Q", int(word[2:-3], 16)) for word in words)
    if not 0 < stored_size <= len(storage) or any(storage[stored_size:]):
        raise ValueError(f"invalid storage size or padding in {label}")
    data = storage[:stored_size]
    if compressed_size != "N/A":
        decoder = zlib.decompressobj(-zlib.MAX_WBITS)
        data = decoder.decompress(data, plain_size + 1)
        # Bindata omits the gzip header and retains the CRC32 and size trailer.
        trailer = struct.pack("<II", zlib.crc32(data), len(data))
        if not decoder.eof or decoder.unused_data != trailer or decoder.unconsumed_tail:
            raise ValueError(f"invalid DEFLATE stream in {label}")
    if len(data) != plain_size:
        raise ValueError(f"invalid decoded size in {label}")
    return data


def bundle(version, source_path, output):
    raw_source = source_path.read_bytes()
    source = raw_source.decode("ascii")
    license_comment = source.split("*/", 1)[0] + "*/\n"
    if "SPDX-License-Identifier: MIT" not in license_comment:
        raise ValueError("expected the NVIDIA MIT license in the generated source")
    image = read_record(source, "IMAGE_PROD")
    signatures = read_record(source, "SIG_PROD")
    metadata = b"".join(
        read_record(source, label)
        for label in ("HEADER_PROD", "PATCH_LOC", "PATCH_SIG", "PATCH_META", "NUM_SIGS")
    )
    fields = struct.unpack("<15I", metadata)
    data_offset, data_size = fields[2:4]
    code_offset, code_size = fields[5:7]
    patch_offset, signature_count = fields[9], fields[14]
    if (
        fields[4] != 1
        or fields[10] != 0
        or signature_count == 0
        or len(signatures) != 384 * signature_count
        or not code_size
        or not data_size
        or any(size % 256 for size in (code_offset, code_size, data_offset, data_size))
        or not code_offset + code_size <= data_offset
        or not data_offset <= patch_offset < patch_offset + 384 <= data_offset + data_size <= len(image)
    ):
        raise ValueError("unsupported AD10x SEC2 scrubber layout")
    files = {
        "gsp_ad102_sec2_scrub.bin": image,
        "gsp_ad102_sec2_scrub.desc": metadata,
        "gsp_ad102_sec2_scrub.sig": signatures,
        "NVIDIA-ADA-SCRUBBER-LICENSE": license_comment.encode("ascii"),
        "SOURCE.txt": (
            "https://github.com/NVIDIA/open-gpu-kernel-modules/blob/"
            f"{version}/src/nvidia/generated/{source_path.name}\n"
            f"SHA-256 {hashlib.sha256(raw_source).hexdigest()}\n"
        ).encode("ascii"),
    }
    output.mkdir(parents=True, exist_ok=True)
    archive = output / f"nvdriver-ada-scrubber-{version}.tar.zst"
    with tempfile.TemporaryDirectory(dir=output) as scratch:
        tar = Path(scratch) / "scrubber.tar"
        with tarfile.open(tar, "w", format=tarfile.USTAR_FORMAT) as bundle_file:
            for name, data in sorted(files.items()):
                info = tarfile.TarInfo(name)
                info.size = len(data)
                bundle_file.addfile(info, io.BytesIO(data))
        compressed = Path(scratch) / archive.name
        subprocess.run(["zstd", "-q", "-19", "-o", compressed, tar], check=True)
        checksum = hashlib.sha256(compressed.read_bytes()).hexdigest()
        compressed.replace(archive)
    archive.with_suffix(".zst.sha256").write_text(f"{checksum}  {archive.name}\n", encoding="ascii")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version")
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", args.version):
        parser.error("expected a three-component NVIDIA version")
    if args.source.name != "g_bindata_ksec2GetBinArchiveSecurescrubUcode_AD10X.c":
        parser.error("expected the AD10x SEC2 scrubber bindata source")
    bundle(args.version, args.source, args.output)


if __name__ == "__main__":
    main()
