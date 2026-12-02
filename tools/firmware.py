#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
"""Inventory and archive firmware from NVIDIA's official Linux display drivers."""

import argparse
import hashlib
import json
import mmap
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import zlib
from html.parser import HTMLParser
from urllib.parse import urljoin

from elftools.elf.elffile import ELFFile

ORIGIN = 'https://download.nvidia.com/XFree86/'
ARCHES = ('x86_64', 'aarch64', 'x86')
VERSION = re.compile(r'[0-9]+(?:[.-][0-9]+)+')
BINDATA = re.compile(r'(?P<archive>[A-Za-z0-9_]+)_BINDATA_LABEL_(?P<label>[A-Za-z0-9_]+)_data')
LEGACY_UCODE = re.compile(r'(?:^|_)(?:ucode|firmware)(?:_|$)', re.I)
FIRMWARE_EXTENSIONS = {'.fw', '.ucode', '.rom'}
FIRMWARE_BINARY = re.compile(
    r'(?:gsp|ucodes?|bootloader|booter|falcon|pmu|sec2|fecs|gpccs|acr|fmc|scrubber)(?:[_.0-9-].*)?\.bin',
    re.I,
)
PGRAPH_LABELS = ('fuc409d', 'fuc409c', 'fuc41ad', 'fuc41ac')
LEGACY_VP_VERSIONS = {'319.17', '319.23', '319.32', '325.08', '325.15', '340.32', '340.108'}
LEGACY_VP_SOURCE = (
    'https://raw.githubusercontent.com/envytools/firmware/'
    'a0b9f9be0efad90cc84b8b2eaf587c3d7d350ea9/extract_firmware.py'
)
LEGACY_VP_SHA256 = 'b684b37b69a78f58fb3a6cf73684698a65927e701adedbae736ddbb0d1768ea7'
LICENSE_NAMES = {'license', 'license.txt', 'copying', 'copyright'}
REDISTRIBUTION = (
    'distribute the software provided for use with operating system kernels',
    'distribute the software provided for use with operating systems distributed under the terms of an osi-approved open source license',
)
CURL = ['curl', '--fail', '--silent', '--show-error', '--location', '--retry', '2',
        '--connect-timeout', '15', '--proto', '=https', '--proto-redir', '=https']


class Links(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.names = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            href = dict(attrs).get('href', '')
            if re.fullmatch(r'[\w.+-]+/?', href):
                self.names.append(href)


def links(url):
    return Links(subprocess.check_output([*CURL, '--max-time', '35', url], text=True)).names


def version_key(version):
    return tuple(int(part) for part in re.split(r'[.-]', version))


def catalog(selection, shards):
    versions = {}
    for arch in ARCHES:
        available = [
            name.rstrip('/') for name in links(urljoin(ORIGIN, f'Linux-{arch}/'))
            if name.endswith('/') and VERSION.fullmatch(name[:-1])
        ]
        if not available:
            raise ValueError(f'Empty NVIDIA version index for {arch}')
        for version in available:
            versions.setdefault(version, []).append(arch)
    newest = max(versions, key=version_key)
    requested = versions.keys() if selection == 'all' else {newest} if selection == 'latest' else set(selection.split())
    if unknown := requested - versions.keys():
        raise ValueError(f'Unknown NVIDIA versions: {", ".join(sorted(unknown))}')
    entries = [{'version': v, 'arches': versions[v]} for v in sorted(requested, key=version_key, reverse=True)]
    buckets = [entries[i::shards] for i in range(shards)]
    return entries, [i for i, bucket in enumerate(buckets) if bucket], newest


def installer(arch, version):
    directory = urljoin(ORIGIN, f'Linux-{arch}/{version}/')
    names = links(directory)
    prefix = f'NVIDIA-Linux-{arch}-{version}'
    runs = [name for name in names if name.startswith(prefix) and name.endswith('.run')]
    if runs:
        # The compatibility variants carry extra userspace libraries.
        order = lambda name: (name != f'{prefix}-no-compat32.run', name != f'{prefix}.run', name)
        package = min(runs, key=order)
    else:
        kern = [name for name in names if name.startswith('NVIDIA_kernel-') and '.tar.' in name
                and name.endswith(('.gz', '.bz2', '.xz'))]
        if not kern:
            return None
        package = sorted(kern)[-1]
    for suffix, algo in (('.sha256sum', 'sha256'), ('.sha256', 'sha256'),
                         ('.md5sum', 'md5'), ('.md5', 'md5')):
        if package + suffix in names:
            return {'url': urljoin(directory, package), 'checksum_url': urljoin(directory, package + suffix),
                    'checksum_algorithm': algo}
    if package.endswith('.run'):
        return {'url': urljoin(directory, package), 'checksum_algorithm': 'makeself'}
    raise ValueError(f'NVIDIA did not list a checksum for {directory}{package}')


def digest(path, algorithm='sha256'):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, algorithm).hexdigest()


def obtain(source, work, cache):
    algorithm = source['checksum_algorithm']
    filename = source['url'].rsplit('/', 1)[-1]
    path = (cache / filename).resolve() if cache else work / filename
    if not path.exists():
        subprocess.run([*CURL, '--max-time', '420', source['url'], '-o', str(path)], check=True)
    if algorithm == 'makeself':
        run_installer(path, work, work / 'check.log', '--check')
        source['sha256'] = digest(path)
        return path
    expected = subprocess.check_output([*CURL, '--max-time', '35', source['checksum_url']], text=True).split()[0]
    size = hashlib.new(algorithm).digest_size * 2
    if not re.fullmatch(f'[0-9a-fA-F]{{{size}}}', expected):
        raise ValueError(f'Invalid NVIDIA {algorithm} checksum for {source["url"]}')
    if digest(path, algorithm) != expected.lower():
        raise ValueError(f'NVIDIA {algorithm} checksum mismatch for {path}')
    source.update(expected_checksum=expected.lower(), sha256=expected.lower() if algorithm == 'sha256' else digest(path))
    return path


def run_installer(source, work, log, *args):
    with log.open('wb') as output:
        result = subprocess.run(
            ['sh', str(source), *args], cwd=work, stdout=output, stderr=subprocess.STDOUT,
            env={'PATH': os.environ['PATH'], 'HOME': str(work), 'LANG': 'C'},
        )
    if result.returncode:
        raise RuntimeError(f'{source.name} {args[0]} failed: {log.read_text(errors="replace")[-2500:]}')


def unpack(source, target, log):
    if source.name.endswith('.run'):
        run_installer(source, target.parent, log, '--extract-only', '--target', str(target))
    else:
        target.mkdir()
        subprocess.run(['bsdtar', '-xf', str(source), '-C', str(target)], check=True)


def embedded(object_file):
    with object_file.open('rb') as stream:
        elf = ELFFile(stream)
        symbols = elf.get_section_by_name('.symtab')
        if symbols is None:
            return
        for symbol in symbols.iter_symbols():
            index, size = symbol['st_shndx'], symbol['st_size']
            if not isinstance(index, int) or not size or symbol['st_info']['type'] != 'STT_OBJECT':
                continue
            name = symbol.name
            match = BINDATA.fullmatch(name)
            if not match and not (re.fullmatch(r'[A-Za-z0-9_]+', name) and LEGACY_UCODE.search(name)):
                continue
            section = elf.get_section(index)
            if section['sh_type'] == 'SHT_NOBITS':
                continue
            offset = symbol['st_value']
            if elf['e_type'] != 'ET_REL':
                offset -= section['sh_addr']
            if offset < 0 or offset + size > section['sh_size']:
                raise ValueError(f'{object_file.name}: symbol {name} exceeds its ELF section')
            stream.seek(section['sh_offset'] + offset)
            data = stream.read(size)
            if len(data) != size:
                raise ValueError(f'{object_file.name}: truncated symbol {name}')
            path = '/'.join(match.group('archive', 'label')) if match else name
            yield path, name, data


def legacy_pgraph(object_file):
    # Legacy PGRAPH gzip tables are documented by envytools/firmware's extractor.
    # Keep the exact bytes, and use archive offsets since GPU order varies by version.
    with object_file.open('rb') as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        for candidate in re.finditer(b'\x1f\x8b\x08', data):
            offset = candidate.start()
            decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
            try:
                image = decoder.decompress(data[offset:offset + 1024 * 1024], 1024 * 1024)
            except zlib.error:
                continue
            if not decoder.eof or len(image) < 8:
                continue
            magic, count = struct.unpack_from('<II', image)
            if magic or not 1 <= count <= len(PGRAPH_LABELS):
                continue
            header = 8 + count * 12
            if len(image) < header:
                continue
            entries = list(struct.iter_unpack('<III', image[8:header]))
            if len({i for i, _, _ in entries}) != count or any(
                i >= len(PGRAPH_LABELS) or not size or start < header or start + size > len(image)
                for i, size, start in entries
            ):
                continue
            for index, size, start in entries:
                yield f'legacy-pgraph/{offset:x}/{PGRAPH_LABELS[index]}', offset, image[start:start + size]


def collect(root, stage, major):
    records = []
    grants = []
    for item in sorted(root.rglob('*')):
        if not item.is_file() or item.is_symlink():
            continue
        relative = item.relative_to(root)
        name = item.name.lower()
        if name in LICENSE_NAMES:
            kind, base = 'license', 'licenses'
            text = ' '.join(item.read_text(errors='replace').lower().split())
            if any(grant in text for grant in REDISTRIBUTION) and 'binary files thereof are not modified' in text:
                grants.append(relative.as_posix())
        elif ('firmware' in relative.parts[:-1] or item.suffix.lower() in FIRMWARE_EXTENSIONS
              or FIRMWARE_BINARY.fullmatch(name)):
            kind, base = 'standalone', 'files'
        else:
            if name not in {'nv-kernel.o_binary', 'nvidia.ko', 'nv-kernel.o'}:
                continue
            for path, symbol, data in embedded(item):
                checksum = hashlib.sha256(data).hexdigest()
                destination = stage / 'embedded' / relative / f'{path}.bin'
                if destination.exists():
                    if digest(destination) == checksum:
                        continue
                    destination = destination.with_name(f'{destination.stem}-{checksum[:12]}.bin')
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(data)
                records.append({'path': destination.relative_to(stage).as_posix(), 'type': 'embedded',
                                'source_path': relative.as_posix(), 'symbol': symbol,
                                'size': len(data), 'sha256': checksum})
            if major < 515 and item.stat().st_size:
                for path, offset, data in legacy_pgraph(item):
                    destination = stage / 'embedded' / relative / f'{path}.bin'
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.write_bytes(data)
                    records.append({'path': destination.relative_to(stage).as_posix(), 'type': 'embedded',
                                    'source_path': relative.as_posix(), 'archive_offset': offset,
                                    'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
            continue
        destination = stage / base / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(item, destination)
        records.append({'path': destination.relative_to(stage).as_posix(), 'type': kind,
                        'source_path': relative.as_posix(), 'size': item.stat().st_size, 'sha256': digest(destination)})
    return records, grants


def collect_legacy_video(root, stage, arch, version):
    kernel = Path('kernel/nv-kernel.o')
    userspace = Path(f'libnvcuvid.so.{version}')
    if arch not in ('x86', 'x86_64') or version not in LEGACY_VP_VERSIONS:
        return []
    if not all((root / item).is_file() for item in (kernel, userspace)):
        return []
    work = root.parent / 'legacy-video'
    work.mkdir()
    (work / f'NVIDIA-Linux-{arch}-{version}').symlink_to(root, target_is_directory=True)
    extractor = work / 'extract_firmware.py'
    subprocess.run([*CURL, '--max-time', '35', LEGACY_VP_SOURCE, '-o', str(extractor)], check=True)
    if digest(extractor) != LEGACY_VP_SHA256:
        raise ValueError('envytools extractor checksum mismatch')
    subprocess.run(
        ['python3', str(extractor)], cwd=work, check=True,
        env={'PATH': os.environ['PATH'], 'HOME': str(work), 'LANG': 'C'},
    )
    records = []
    for item in sorted(work.iterdir()):
        # The extractor also emits aliases and repadded PGRAPH entries.
        # PGRAPH entries are collected separately without changing their bytes.
        if (not item.is_file() or item.is_symlink()
                or not re.fullmatch(r'nv[0-9a-f]+_(?:bsp|vp|ppp)(?:-[a-z0-9_-]+)?', item.name)):
            continue
        destination = stage / 'embedded' / 'legacy-video' / f'{item.name}.bin'
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(item, destination)
        records.append({'path': destination.relative_to(stage).as_posix(), 'type': 'embedded',
                        'source_paths': [kernel.as_posix(), userspace.as_posix()],
                        'extractor': LEGACY_VP_SOURCE, 'size': item.stat().st_size, 'sha256': digest(destination)})
    return records


def bundle(arch, version, output, cache):
    name = f'nvidia-linux-{arch}-{version}-firmware'
    output.mkdir(parents=True, exist_ok=True)
    manifest = output / f'{name}.json'
    result = {'schema': 1, 'version': version, 'architecture': arch}
    source = installer(arch, version)
    if source is None:
        result['status'] = 'no-installer'
    else:
        result['source'] = source
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            package = obtain(source, work, cache)
            unpack(package, work / 'driver', work / 'extract.log')
            stage = work / 'stage'
            stage.mkdir()
            records, grants = collect(work / 'driver', stage, version_key(version)[0])
            records.extend(collect_legacy_video(work / 'driver', stage, arch, version))
            result.update(files=records, redistribution_notices=grants)
            if not any(record['type'] != 'license' for record in records):
                result['status'] = 'no-firmware-found'
            elif not grants:
                result['status'] = 'redistribution-unconfirmed'
            else:
                result['status'] = 'ready'
                (stage / 'manifest.json').write_text(json.dumps(result, indent=2) + '\n')
                asset = output / f'{name}.tar.zst'
                with subprocess.Popen(
                    ['tar', '--sort=name', '--mtime=@0', '--owner=0', '--group=0', '--numeric-owner',
                     '--mode=u=rwX,go=rX', '-C', str(stage), '-cf', '-', '.'],
                    stdout=subprocess.PIPE,
                ) as tar:
                    subprocess.run(['zstd', '-q', '-10', '-o', str(asset)], stdin=tar.stdout, check=True)
                    tar.stdout.close()
                    if tar.wait():
                        raise RuntimeError('Failed to archive firmware')
                (output / f'{asset.name}.sha256').write_text(f'{digest(asset)}  {asset.name}\n')
    manifest.write_text(json.dumps(result, indent=2) + '\n')
    print(f'{arch} {version}: {result["status"]}, {sum(item["type"] != "license" for item in result.get("files", []))} firmware files')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    discover = commands.add_parser('catalog')
    discover.add_argument('selection')
    discover.add_argument('directory', type=Path)
    discover.add_argument('--shards', type=int, default=32)
    build = commands.add_parser('bundle')
    build.add_argument('arch', choices=ARCHES)
    build.add_argument('version')
    build.add_argument('output', type=Path)
    build.add_argument('--cache', type=Path)
    args = parser.parse_args()
    if args.action == 'catalog':
        if not 1 <= args.shards <= 256:
            parser.error('--shards must be between 1 and 256')
        entries, shards, newest = catalog(args.selection, args.shards)
        args.directory.mkdir(parents=True, exist_ok=True)
        (args.directory / 'catalog.json').write_text(json.dumps(entries, indent=2) + '\n')
        for shard in shards:
            (args.directory / f'{shard}.json').write_text(json.dumps(entries[shard::args.shards]) + '\n')
        print(f'{len(entries)} versions / {sum(len(entry["arches"]) for entry in entries)} architecture builds')
        if github_output := os.environ.get('GITHUB_OUTPUT'):
            with open(github_output, 'a') as stream:
                print(f'shards={json.dumps(shards, separators=(",", ":"))}', file=stream)
                print(f'newest={newest}', file=stream)
        return
    if not VERSION.fullmatch(args.version):
        parser.error('invalid NVIDIA version')
    if args.cache:
        args.cache.mkdir(parents=True, exist_ok=True)
    bundle(args.arch, args.version, args.output, args.cache)


if __name__ == '__main__':
    main()
