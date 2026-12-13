import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

import tomlkit

spec = importlib.util.spec_from_file_location('release', Path(__file__).parents[1] / 'scripts/release.py')
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)

MANIFEST = '''# retained comment
[plugin]
id = "forgejo"
tier = "official"
repo_slug = "fenocroft/feno-mcp-forgejo"
version = "0.1.0"
[capabilities]
tool_count = 0
estimated_schema_tokens = 0
[distribution]
kind = "native_binary"
binary_name = "feno-mcp-forgejo"
pending_first_release = true
[distribution.archives.x86_64-unknown-linux-musl]
url = "old"
sha256 = "old"
[distribution.archives.aarch64-unknown-linux-musl]
url = "old"
sha256 = "old"
'''

class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.manifest = self.root / 'plugins' / 'official' / 'forgejo.toml'
        self.manifest.parent.mkdir(parents=True)
        self.manifest.write_text(MANIFEST)
        self.tools = self.root / 'tools.json'
        self.tools.write_text(json.dumps([{'name': 'list', 'inputSchema': {'type': 'object'}}]))
        for target in r.TARGETS:
            (self.root / f'feno-mcp-forgejo-v1.2.3-{target}.tar.zst').write_bytes(target.encode())

    def update(self):
        r.update(self.manifest, 'forgejo', 'v1.2.3', self.root, self.tools)

    def test_update_hashes_and_preserves_comment(self):
        self.update()
        text = self.manifest.read_text()
        doc = tomlkit.parse(text)
        self.assertIn('# retained comment', text)
        self.assertEqual(doc['plugin']['version'], '1.2.3')
        self.assertFalse(doc['distribution']['pending_first_release'])
        self.assertEqual(doc['capabilities']['tool_count'], 1)
        self.assertEqual(json.loads((self.root / 'schemas/tools/forgejo.json').read_text()), json.loads(self.tools.read_text()))
        for target in r.TARGETS:
            archive = doc['distribution']['archives'][target]
            self.assertEqual(archive['sha256'], hashlib.sha256(target.encode()).hexdigest())
            self.assertIn('/v1.2.3/', archive['url'])

    def test_failures_do_not_write(self):
        (self.root / f'feno-mcp-forgejo-v1.2.3-{r.TARGETS[1]}.tar.zst').unlink()
        with self.assertRaises(FileNotFoundError): self.update()
        self.assertEqual(self.manifest.read_text(), MANIFEST)
        self.manifest.write_text(MANIFEST.replace('id = "forgejo"', 'id = "other"'))
        with self.assertRaises(ValueError): self.update()

    def test_pending_without_archives(self):
        self.manifest.write_text(MANIFEST.split('[distribution.archives.')[0])
        self.update()
        doc = tomlkit.parse(self.manifest.read_text())
        self.assertEqual(set(doc['distribution']['archives']), set(r.TARGETS))

    def test_visible_schemas_and_budgets(self):
        hidden = {'name': 'feno_chat.ack_input', 'inputSchema': {}, 'description': 'x' * 8000}
        visible = {'name': 'list', 'inputSchema': {}}
        self.tools.write_text(json.dumps([hidden, visible]))
        count, tokens = r.measure(self.tools, 'discord')
        self.assertEqual(count, 1)
        self.assertLess(tokens, 600)
        visible['description'] = 'x' * 2800
        self.tools.write_text(json.dumps([visible]))
        with self.assertRaises(ValueError): r.measure(self.tools, 'containers')
        r.measure(self.tools, 'sentry')
        self.tools.write_text(json.dumps([{'name': str(i), 'inputSchema': {}} for i in range(4)]))
        with self.assertRaises(ValueError): r.measure(self.tools, 'discord')

    def test_all_handoff_budgets(self):
        expected = {'discord': 600, 'slack': 600, 'telegram': 600, 'whatsapp': 600,
                    'matrix': 600, 'ntfy': 600, 'github': 1100, 'forgejo': 1100,
                    'gitlab': 1100, 'linear': 800, 'sentry': 750,
                    'systemd': 700, 'containers': 650, 'homeassistant': 900,
                    'grafana': 920, 'proxmox': 920, 'storage': 820, 'tailscale': 780}
        for slug, budget in expected.items():
            with self.subTest(slug=slug):
                self.assertEqual(r.BUDGETS[slug], budget)
                self.tools.write_text(json.dumps([{'name': 'a', 'inputSchema': {}, 'description': 'x' * (budget * 4)}]))
                with self.assertRaises(ValueError): r.measure(self.tools, slug)

    def test_server_version(self):
        src = self.root / 'server.json'
        dst = self.root / 'out.json'
        src.write_text(json.dumps({'name': 'dev.fenocroft/forgejo', 'version': '0.0.1'}))
        r.server_json(src, dst, 'forgejo', 'v1.2.3')
        self.assertEqual(json.loads(dst.read_text())['version'], '1.2.3')
        self.assertEqual(json.loads(src.read_text())['version'], '0.0.1')
        with self.assertRaises(ValueError): r.server_json(src, dst, 'discord', 'v1.2.3')

    def test_server_json_accepts_only_matching_namespace_forms(self):
        src = self.root / 'server.json'
        dst = self.root / 'out.json'
        for name in ('dev.fenocroft/grafana', 'dev.fenocroft/feno-mcp-grafana'):
            src.write_text(json.dumps({'name': name}))
            r.server_json(src, dst, 'grafana', 'v1.2.3')
            self.assertEqual(json.loads(dst.read_text())['version'], '1.2.3')
        for name in ('dev.fenocroft/feno-mcp-other', 'dev.fenocroft/other'):
            src.write_text(json.dumps({'name': name}))
            with self.subTest(name=name), self.assertRaises(ValueError):
                r.server_json(src, dst, 'grafana', 'v1.2.3')

    def test_server_namespace_prefix_cannot_collide_with_slug(self):
        src = self.root / 'server.json'
        dst = self.root / 'out.json'
        src.write_text(json.dumps({'name': 'dev.fenocroft/feno-mcp-grafana'}))
        r.server_json(src, dst, 'grafana', 'v1.2.3')
        with self.assertRaises(ValueError):
            r.server_json(src, dst, 'feno-mcp-grafana', 'v1.2.3')
        with self.assertRaises(ValueError):
            r.identity('feno-mcp-grafana', 'v1.2.3')

    def test_catalog_oci_pinned_and_native_archives_retained(self):
        digest = 'sha256:' + 'a' * 64
        r.update(self.manifest, 'forgejo', 'v1.2.3', self.root, self.tools, digest)
        doc = tomlkit.parse(self.manifest.read_text())
        self.assertEqual(doc['distribution']['kind'], 'native_binary')
        self.assertEqual(doc['distribution']['oci_image'], f'ghcr.io/fenocroft/feno-mcp-forgejo@{digest}')
        self.assertEqual(set(doc['distribution']['archives']), set(r.TARGETS))

    def test_bad_oci_digests_do_not_write(self):
        for digest in ['latest', 'sha256:' + 'A' * 64, 'sha256:abc', 'sha256:' + 'b' * 64 + '\n']:
            with self.subTest(digest=digest):
                with self.assertRaises(ValueError):
                    r.update(self.manifest, 'forgejo', 'v1.2.3', self.root, self.tools, digest)
                self.assertEqual(self.manifest.read_text(), MANIFEST)
                self.assertFalse((self.root / 'schemas/tools/forgejo.json').exists())

    def test_missing_digest_cannot_reuse_an_older_image(self):
        value = 'ghcr.io/fenocroft/feno-mcp-forgejo@sha256:' + 'a' * 64
        self.manifest.write_text(MANIFEST.replace('pending_first_release = true', f'pending_first_release = true\noci_image = \"{value}\"'))
        with self.assertRaisesRegex(ValueError, 'fresh OCI digest'):
            self.update()
        self.assertEqual(tomlkit.parse(self.manifest.read_text())['distribution']['oci_image'], value)

    def test_verify_index(self):
        index = self.root / 'index.json'
        doc = {'mediaType': 'application/vnd.oci.image.index.v1+json', 'manifests': [
            {'platform': {'os': 'linux', 'architecture': 'amd64'}},
            {'platform': {'os': 'linux', 'architecture': 'arm64'}}]}
        index.write_text(json.dumps(doc))
        r.verify_index(index)
        doc['manifests'].pop()
        index.write_text(json.dumps(doc))
        with self.assertRaises(ValueError): r.verify_index(index)
        doc['mediaType'] = 'application/vnd.oci.image.manifest.v1+json'
        index.write_text(json.dumps(doc))
        with self.assertRaises(ValueError): r.verify_index(index)

    def test_compare_tools_json(self):
        container = self.root / 'container.json'
        container.write_text(self.tools.read_text())
        r.compare_tools(self.tools, container)
        container.write_text('[]')
        with self.assertRaises(ValueError): r.compare_tools(self.tools, container)
        container.write_text('log\\n[]')
        with self.assertRaises(ValueError): r.compare_tools(self.tools, container)

    def test_invalid_inputs(self):
        for slug, tag in [('../bad', 'v1.0.0'), ('feno-mcp-grafana', 'v1.0.0'),
                          ('ok', 'v1.0.0;evil'), ('ok', '1.0.0')]:
            with self.assertRaises(ValueError): r.identity(slug, tag)
        for data in [{}, [{'name': 'x'}], [{'name': 'x', 'inputSchema': {}, 'description': 'x' * 7000}]]:
            self.tools.write_text(json.dumps(data))
            with self.assertRaises(ValueError): r.measure(self.tools, 'forgejo')

    def test_rmcp_floor(self):
        for version in ['3.5.9', '3.6.0-rc.1']:
            with self.assertRaises(ValueError): r.check_rmcp({'packages': [{'name': 'rmcp', 'version': version}]})
        r.check_rmcp({'packages': [{'name': 'rmcp', 'version': '3.6.0'}]})
        with self.assertRaises(ValueError): r.check_rmcp({'packages': []})

    def test_dynamic_binary_rejected(self):
        with self.assertRaises(ValueError): r.static_binary('/bin/ls')

if __name__ == '__main__': unittest.main()
