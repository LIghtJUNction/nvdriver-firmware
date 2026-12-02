#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
"""Inventory and archive firmware from NVIDIA's official Linux display drivers."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from html.parser import HTMLParser
from urllib.parse import urljoin

from elftools.elf.elffile import ELFFile

ORIGIN = 'https://download.nvidia.com/XFree86/'
ARCHES = ('x86_64', 'aarch64', 'x86')
VERSION = re.compile(r'[0-9]+(?:[.-][0-9]+)+')
BINDATA = re.compile(r'(?P<archive>[A-Za-z0-9_]+)_BINDATA_LABEL_(?P<label>[A-Za-z0-9_]+)_data')
LEGACY_UCODE = re.compile(r'(?:^|_)(?:ucode|firmware)(?:_|$)', re.I)
FIRMWARE_EXTENSIONS = {'.bin', '.fw', '.ucode', '.rom'}
LICENSE_NAMES = {'license', 'license.txt', 'copying', 'copyright'}
REDISTRIBUTION = 'distribute the software provided for use with operating system kernels'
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
        requested = available
        if selection == 'latest':
            requested = [max(available, key=version_key)]
        elif selection != 'all':
            requested = [version for version in available if version in selection.split()]
        for version in requested:
            versions.setdefault(version, []).append(arch)
    if selection not in ('all', 'latest') and set(selection.split()) != versions.keys():
        raise ValueError(f'Unknown NVIDIA versions: {", ".join(set(selection.split()) - versions.keys())}')
    entries = [{'version': v, 'arches': versions[v]} for v in sorted(versions, key=version_key, reverse=True)]
    buckets = [entries[i::shards] for i in range(shards)]
    return entries, [i for i, bucket in enumerate(buckets) if bucket]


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
    raise ValueError(f'NVIDIA did not list a checksum for {directory}{package}')


def digest(path, algorithm='sha256'):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, algorithm).hexdigest()


def obtain(source, work, cache):
    expected = subprocess.check_output([*CURL, '--max-time', '35', source['checksum_url']], text=True).split()[0]
    algorithm = source['checksum_algorithm']
    size = hashlib.new(algorithm).digest_size * 2
    if not re.fullmatch(f'[0-9a-fA-F]{{{size}}}', expected):
        raise ValueError(f'Invalid NVIDIA {algorithm} checksum for {source["url"]}')
    filename = source['url'].rsplit('/', 1)[-1]
    path = (cache / filename).resolve() if cache else work / filename
    if not path.exists():
        subprocess.run([*CURL, '--max-time', '420', source['url'], '-o', str(path)], check=True)
    if digest(path, algorithm) != expected.lower():
        raise ValueError(f'NVIDIA {algorithm} checksum mismatch for {path}')
    source.update(expected_checksum=expected.lower(), sha256=expected.lower() if algorithm == 'sha256' else digest(path))
    return path


def unpack(source, target, log):
    with log.open('wb') as output:
        if source.name.endswith('.run'):
            command = ['sh', str(source), '--extract-only', '--target', str(target)]
        else:
            target.mkdir()
            command = ['bsdtar', '-xf', str(source), '-C', str(target)]
        result = subprocess.run(
            command, cwd=target.parent, stdout=output, stderr=subprocess.STDOUT,
            env={'PATH': os.environ['PATH'], 'HOME': str(target.parent), 'LANG': 'C'},
        )
    if result.returncode:
        raise RuntimeError(f'Extraction failed for {source.name}: {log.read_text(errors="replace")[-2500:]}')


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


def collect(root, stage):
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
            if REDISTRIBUTION in text and 'binary files thereof are not modified' in text:
                grants.append(relative.as_posix())
        elif 'firmware' in relative.parts[:-1] or item.suffix.lower() in FIRMWARE_EXTENSIONS:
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
            continue
        destination = stage / base / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(item, destination)
        records.append({'path': destination.relative_to(stage).as_posix(), 'type': kind,
                        'source_path': relative.as_posix(), 'size': item.stat().st_size, 'sha256': digest(destination)})
    return records, grants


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
            records, grants = collect(work / 'driver', stage)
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
        entries, shards = catalog(args.selection, args.shards)
        args.directory.mkdir(parents=True, exist_ok=True)
        (args.directory / 'catalog.json').write_text(json.dumps(entries, indent=2) + '\n')
        for shard in shards:
            (args.directory / f'{shard}.json').write_text(json.dumps(entries[shard::args.shards]) + '\n')
        print(f'{len(entries)} versions / {sum(len(entry["arches"]) for entry in entries)} architecture builds')
        if github_output := os.environ.get('GITHUB_OUTPUT'):
            with open(github_output, 'a') as stream:
                print(f'shards={json.dumps(shards, separators=(",", ":"))}', file=stream)
        return
    if not VERSION.fullmatch(args.version):
        parser.error('invalid NVIDIA version')
    if args.cache:
        args.cache.mkdir(parents=True, exist_ok=True)
    bundle(args.arch, args.version, args.output, args.cache)


if __name__ == '__main__':
    main()
