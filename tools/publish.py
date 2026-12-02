#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
"""Publish complete versions from one shard of the NVIDIA firmware catalog."""

from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from elftools.common.exceptions import ELFError

from firmware import bundle


def release_assets(repo, tag):
    result = subprocess.run(['gh', 'api', f'repos/{repo}/releases/tags/{tag}'],
                            text=True, capture_output=True)
    if result.returncode:
        if '(HTTP 404)' in result.stderr:
            return None
        raise RuntimeError(result.stderr.strip())
    return {asset['name'] for asset in json.loads(result.stdout)['assets']}


def manifest_name(arch, version):
    return f'nvidia-linux-{arch}-{version}-firmware.json'


def create_release(repo, tag, version, files):
    latest = version == os.environ.get('NEWEST_VERSION')
    subprocess.run(
        ['gh', 'release', 'create', tag, *map(str, files), '--repo', repo,
         '--title', f'NVIDIA Linux firmware {version}',
         '--target', os.environ['GITHUB_SHA'], f'--latest={str(latest).lower()}',
         '--notes', 'Firmware from NVIDIA Linux installers. Verify the SHA-256 checksum and see the architecture-specific manifest.'],
        check=True,
    )


def process(entry, repo, report):
    version = entry['version']
    arches = entry['arches']
    tag = f'linux-v{version}'
    results = {}
    with tempfile.TemporaryDirectory() as temp:
        output = Path(temp)
        try:
            previous = release_assets(repo, tag)
            if previous is not None:
                missing = {manifest_name(arch, version) for arch in arches} - previous
                if missing:
                    raise ValueError(f'Immutable release {tag} is missing manifests: {", ".join(sorted(missing))}')
                for arch in arches:
                    results[arch] = {'status': 'already-published'}
                print(f'{version}: complete release already exists', flush=True)
            else:
                for arch in arches:
                    try:
                        results[arch] = bundle(arch, version, output, None)
                    except (OSError, ValueError, RuntimeError, ELFError, subprocess.CalledProcessError) as error:
                        results[arch] = {'status': 'failed', 'error': str(error)}
                        print(f'{version} {arch}: {error}', file=sys.stderr, flush=True)
                statuses = {result['status'] for result in results.values()}
                if 'ready' in statuses:
                    if 'failed' in statuses:
                        for result in results.values():
                            if result['status'] == 'ready':
                                result['status'] = 'waiting-for-other-architectures'
                    else:
                        create_release(repo, tag, version, sorted(output.iterdir()))
                        for result in results.values():
                            if result['status'] == 'ready':
                                result['status'] = 'published'
        except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
            print(f'{version}: {error}', file=sys.stderr, flush=True)
            for arch in arches:
                results.setdefault(arch, {}).update(status='failed', error=str(error))

    counts = Counter()
    for arch, result in results.items():
        result.update(version=version, architecture=arch)
        (report / manifest_name(arch, version)).write_text(json.dumps(result, indent=2) + '\n')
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
