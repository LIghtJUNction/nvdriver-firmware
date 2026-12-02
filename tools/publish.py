#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
"""Publish one shard of the NVIDIA firmware catalog to GitHub Releases."""

from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from elftools.common.exceptions import ELFError

from firmware import bundle, digest


def release_assets(repo, tag):
    result = subprocess.run(['gh', 'api', f'repos/{repo}/releases/tags/{tag}'],
                            text=True, capture_output=True)
    if result.returncode:
        if '(HTTP 404)' in result.stderr:
            return None
        raise RuntimeError(result.stderr.strip())
    return {asset['name']: asset.get('digest') for asset in json.loads(result.stdout)['assets']}


def publish(repo, tag, version, out, names, existing):
    paths = []
    digests = {}
    for name in names:
        path = out / name
        digests[name] = f'sha256:{digest(path)}'
        if existing is not None and name in existing:
            if existing[name] != digests[name]:
                raise ValueError(f'Published asset differs from this build: {tag}/{name}')
        else:
            paths.append(str(path))
    title = f'NVIDIA Linux firmware {version}'
    latest = version == os.environ.get('NEWEST_VERSION')
    if existing is None:
        subprocess.run(['gh', 'release', 'create', tag, *paths, '--repo', repo, '--title', title,
                        '--target', os.environ['GITHUB_SHA'], f'--latest={str(latest).lower()}',
                        '--notes', 'Firmware from NVIDIA Linux installers. Use the architecture-specific manifest and SHA-256 checksum.'],
                       check=True)
    elif paths:
        subprocess.run(['gh', 'release', 'upload', tag, *paths, '--repo', repo], check=True)
        args = ['gh', 'release', 'edit', tag, '--repo', repo, '--title', title]
        if latest:
            args.append('--latest')
        subprocess.run(args, check=True)
    return {**(existing or {}), **digests}


def process(entry, repo, report):
    version = entry['version']
    tag = f'v{version}'
    counts = Counter()
    existing = None
    for arch in entry['arches']:
        stem = f'nvidia-linux-{arch}-{version}-firmware'
        manifests = f'{stem}.json'
        names = [f'{stem}.tar.zst', f'{stem}.tar.zst.sha256', manifests]
        try:
            if existing is None:
                existing = release_assets(repo, tag)
            if existing and all(name in existing for name in names):
                result = {'version': version, 'architecture': arch, 'status': 'already-published'}
                print(f'{arch} {version}: already published', flush=True)
            else:
                with tempfile.TemporaryDirectory() as temp:
                    path = Path(temp)
                    result = bundle(arch, version, path, None)
                    if result['status'] == 'ready':
                        existing = publish(repo, tag, version, path, names, existing)
                        result['status'] = 'published'
        except (OSError, ValueError, RuntimeError, ELFError, subprocess.CalledProcessError) as error:
            result = {'version': version, 'architecture': arch, 'status': 'failed', 'error': str(error)}
            print(f'{arch} {version}: {error}', file=sys.stderr, flush=True)
        (report / manifests).write_text(json.dumps(result, indent=2) + '\n')
        counts[result['status']] += 1
    return counts


def main():
    shard, report = map(Path, sys.argv[1:])
    report.mkdir(parents=True, exist_ok=True)
    counts = Counter()
    for entry in json.loads(shard.read_text()):
        counts.update(process(entry, os.environ['GITHUB_REPOSITORY'], report))
    print(dict(counts))
    if summary := os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(summary, 'a') as stream:
            for status, count in sorted(counts.items()):
                print(f'- {status}: {count}', file=stream)
    return int(bool(counts['failed']))


if __name__ == '__main__':
    sys.exit(main())
