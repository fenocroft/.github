#!/usr/bin/env python3
"""Release validation and catalog update helpers; Python 3.11+."""
import argparse
import hashlib
import json
import math
import re
import subprocess
from pathlib import Path

TARGETS = ('x86_64-unknown-linux-musl', 'aarch64-unknown-linux-musl')
SLUG = re.compile(r'^(?!feno-mcp-)[a-z0-9][a-z0-9_-]{1,31}$')
VERSION = re.compile(r'^v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$')
CHAT = {'discord', 'slack', 'telegram', 'whatsapp', 'matrix', 'ntfy'}
BUDGETS = {**dict.fromkeys(CHAT, 600),
           **dict.fromkeys(('github', 'forgejo', 'gitlab'), 1100),
           'linear': 800, 'sentry': 750, 'systemd': 700, 'containers': 650,
           'homeassistant': 900, 'grafana': 920, 'proxmox': 920,
           'storage': 820, 'tailscale': 780}


def identity(slug, tag):
    if not SLUG.fullmatch(slug) or not VERSION.fullmatch(tag):
        raise ValueError('invalid slug or release tag (expected vMAJOR.MINOR.PATCH)')
    return tag[1:]


def measure(path, slug):
    if not SLUG.fullmatch(slug):
        raise ValueError('invalid slug')
    tools = json.loads(Path(path).read_text())
    if not isinstance(tools, list) or any(not isinstance(t, dict) or not isinstance(t.get('name'), str) or not t['name'] or not isinstance(t.get('inputSchema'), dict) for t in tools):
        raise ValueError('--tools-json must return an array of named tool objects with inputSchema')
    visible = [t for t in tools if not t['name'].startswith('feno_chat.')]
    tokens = math.ceil(len(json.dumps(visible, ensure_ascii=False, separators=(',', ':')).encode()) / 4)
    budget = BUDGETS.get(slug, 1500)
    if tokens > budget:
        raise ValueError(f'schema budget exceeded: {tokens} > {budget} for {slug}')
    if slug in CHAT and len(visible) > 3:
        raise ValueError('chat plugins may expose at most 3 visible tools')
    return len(visible), tokens


def server_json(source, destination, slug, tag):
    version = identity(slug, tag)
    server = json.loads(Path(source).read_text())
    if not isinstance(server, dict) or server.get('name') not in {
            f'dev.fenocroft/{slug}', f'dev.fenocroft/feno-mcp-{slug}'}:
        raise ValueError('server.json namespace does not match slug')
    server['version'] = version
    Path(destination).write_text(json.dumps(server, ensure_ascii=False, indent=2) + '\n')


def static_binary(path):
    headers = subprocess.run(['readelf', '-l', str(path)], check=True, capture_output=True, text=True).stdout
    dynamic = subprocess.run(['readelf', '-d', str(path)], check=True, capture_output=True, text=True).stdout
    if 'INTERP' in headers or '(NEEDED)' in dynamic:
        raise ValueError('binary is dynamically linked')


def image_reference(slug, digest):
    if not SLUG.fullmatch(slug) or not re.fullmatch(r'sha256:[a-f0-9]{64}', digest) or digest == 'sha256:' + '0' * 64:
        raise ValueError('invalid OCI slug or index digest')
    return f'ghcr.io/fenocroft/feno-mcp-{slug}@{digest}'


def compare_tools(native, container):
    if json.loads(Path(native).read_text()) != json.loads(Path(container).read_text()):
        raise ValueError('container/native tools mismatch')


def verify_index(path):
    index = json.loads(Path(path).read_text())
    if index.get('mediaType') not in ('application/vnd.oci.image.index.v1+json', 'application/vnd.docker.distribution.manifest.list.v2+json'):
        raise ValueError('registry image is not a multi-platform index')
    platforms = [(m.get('platform', {}).get('os'), m.get('platform', {}).get('architecture'))
                 for m in index.get('manifests', [])]
    if any(platforms.count(('linux', arch)) != 1 for arch in ('amd64', 'arm64')):
        raise ValueError('index must contain one linux/amd64 and one linux/arm64 image')


def update(manifest, slug, tag, artifacts, tools, digest=None):
    import tomlkit
    version = identity(slug, tag)
    path = Path(manifest)
    doc = tomlkit.parse(path.read_text())
    if doc['plugin']['id'] != slug or doc['plugin']['tier'] != 'official' or doc['plugin']['repo_slug'] != f'fenocroft/feno-mcp-{slug}':
        raise ValueError('catalog manifest identity mismatch')
    dist = doc['distribution']
    if dist['kind'] != 'native_binary' or dist['binary_name'] != f'feno-mcp-{slug}':
        raise ValueError('catalog distribution mismatch')
    count, tokens = measure(tools, slug)
    doc['plugin']['version'] = version
    doc['capabilities']['tool_count'] = count
    doc['capabilities']['estimated_schema_tokens'] = tokens
    dist['pending_first_release'] = False
    if digest is not None:
        dist['oci_image'] = image_reference(slug, digest)
    elif 'oci_repository' in dist or 'oci_image' in dist:
        raise ValueError('dual delivery requires a fresh OCI digest for this release')
    if 'archives' not in dist:
        dist['archives'] = tomlkit.table()
    for target in TARGETS:
        name = f'feno-mcp-{slug}-{tag}-{target}.tar.zst'
        data = (Path(artifacts) / name).read_bytes()
        if not data:
            raise ValueError(f'empty archive: {name}')
        if target not in dist['archives']:
            dist['archives'][target] = tomlkit.table()
        archive = dist['archives'][target]
        archive['url'] = f'https://github.com/fenocroft/feno-mcp-{slug}/releases/download/{tag}/{name}'
        archive['sha256'] = hashlib.sha256(data).hexdigest()
    snapshot = path.parents[2] / 'schemas' / 'tools' / f'{slug}.json'
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    snapshot.write_text(Path(tools).read_text())
    path.write_text(tomlkit.dumps(doc))


def check_rmcp(metadata):
    packages = [p for p in metadata['packages'] if p['name'] == 'rmcp']
    if not packages:
        raise ValueError('rmcp dependency not found')
    for package in packages:
        m = re.match(r'^(\d+)\.(\d+)\.(\d+)(.*)$', package['version'])
        if not m or tuple(map(int, m.group(1, 2, 3))) < (3, 6, 0) or (tuple(map(int, m.group(1, 2, 3))) == (3, 6, 0) and m.group(4).startswith('-')):
            raise ValueError(f"rmcp below 3.6.0: {package['version']}")


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest='command', required=True)
    i = sub.add_parser('identity'); i.add_argument('slug'); i.add_argument('tag')
    m = sub.add_parser('measure'); m.add_argument('tools'); m.add_argument('slug')
    j = sub.add_parser('server-json'); j.add_argument('source'); j.add_argument('destination'); j.add_argument('slug'); j.add_argument('tag')
    s = sub.add_parser('static'); s.add_argument('binary')
    r = sub.add_parser('rmcp'); r.add_argument('metadata')
    x = sub.add_parser('verify-index'); x.add_argument('index')
    d = sub.add_parser('image-reference'); d.add_argument('slug'); d.add_argument('digest')
    c = sub.add_parser('compare-tools'); c.add_argument('native'); c.add_argument('container')
    u = sub.add_parser('update'); u.add_argument('manifest'); u.add_argument('slug'); u.add_argument('tag'); u.add_argument('artifacts'); u.add_argument('tools')
    u.add_argument('--oci-digest')
    a = p.parse_args()
    if a.command == 'identity': print(identity(a.slug, a.tag))
    elif a.command == 'measure': print(*measure(a.tools, a.slug))
    elif a.command == 'server-json': server_json(a.source, a.destination, a.slug, a.tag)
    elif a.command == 'static': static_binary(a.binary)
    elif a.command == 'rmcp': check_rmcp(json.loads(Path(a.metadata).read_text()))
    elif a.command == 'verify-index': verify_index(a.index)
    elif a.command == 'image-reference': print(image_reference(a.slug, a.digest))
    elif a.command == 'compare-tools': compare_tools(a.native, a.container)
    else: update(a.manifest, a.slug, a.tag, a.artifacts, a.tools, a.oci_digest)

if __name__ == '__main__':
    main()
