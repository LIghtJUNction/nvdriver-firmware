#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
"""Refresh the README download matrix from published firmware releases."""

import argparse
import json
from pathlib import Path
import re
import subprocess

ARCHES = ('x86_64', 'aarch64', 'x86')
START = '<!-- firmware-downloads:start -->'
END = '<!-- firmware-downloads:end -->'
RELEASES = '''
query($owner: String!, $name: String!, $endCursor: String) {
  repository(owner: $owner, name: $name) {
    releases(first: 100, after: $endCursor, orderBy: {field: CREATED_AT, direction: DESC}) {
      nodes {
        tagName
        isDraft
        releaseAssets(first: 20) { nodes { name downloadUrl } }
      }
      pageInfo { hasNextPage endCursor }
    }
  }
}
'''


def published_releases(repository):
    owner, name = repository.split('/', 1)
    pages = json.loads(subprocess.check_output(
        ['gh', 'api', 'graphql', '--paginate', '--slurp', '-f', f'query={RELEASES}',
         '-f', f'owner={owner}', '-f', f'name={name}'],
        text=True,
    ))
    versions = {}
    for page in pages:
        for release in page['data']['repository']['releases']['nodes']:
            tag = re.fullmatch(r'linux-v([0-9]+(?:[.-][0-9]+)+)', release['tagName'])
            if not release['isDraft'] and tag:
                versions[tag[1]] = {asset['name']: asset['downloadUrl']
                                    for asset in release['releaseAssets']['nodes']}
    return versions


def matrix(versions):
    rows = [
        f'| Driver version | {" | ".join(ARCHES)} |',
        '| --- | --- | --- | --- |',
    ]
    for version in sorted(versions, key=lambda v: tuple(map(int, re.split(r'[.-]', v))), reverse=True):
        assets = versions[version]
        row = [version]
        for arch in ARCHES:
            stem = f'nvidia-linux-{arch}-{version}-firmware'
            items = (('Download', f'{stem}.tar.zst'), ('SHA-256', f'{stem}.tar.zst.sha256'),
                     ('Manifest', f'{stem}.json'))
            row.append(' · '.join(f'[{label}]({assets[name]})' for label, name in items if name in assets) or '—')
        rows.append(f'| {" | ".join(row)} |')
    return '\n'.join(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repository', help='GitHub owner/repository')
    parser.add_argument('readme', type=Path, nargs='?', default=Path('README.md'))
    args = parser.parse_args()
    versions = published_releases(args.repository)
    if not versions:
        raise SystemExit('GitHub returned no published firmware releases')
    readme = args.readme.read_text()
    before, rest = readme.split(START, 1)
    _, after = rest.split(END, 1)
    args.readme.write_text(f'{before}{START}\n{matrix(versions)}\n{END}{after}')
    print(f'Listed {len(versions)} published firmware versions')


if __name__ == '__main__':
    main()
