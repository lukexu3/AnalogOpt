"""Isolation-only corruption checks. WP5_STATIC_PACKAGE selects an existing package."""
from contextlib import contextmanager
import copy
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import package_static_demo as p


class PackageChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = os.environ.get('ANALOGOPT_LOCAL_PACKAGE') or str(Path(__file__).resolve().parents[1]/'demo/static')
        if not Path(source).is_dir():
            raise FileNotFoundError("Local candidate package must be supplied; tests are not skipped")
        cls.temp = tempfile.TemporaryDirectory(prefix='analogopt_wp5_tests_')
        cls.root = Path(cls.temp.name) / 'package'
        shutil.copytree(source, cls.root)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    @contextmanager
    def edit(self, relative):
        target = self.root / relative
        before = target.read_bytes() if target.exists() else None
        try:
            yield target
        finally:
            if before is None:
                target.unlink(missing_ok=True)
            else:
                target.write_bytes(before)

    def private_identity_fixture(self):
        return {'source_commit_S':None, 'delivery_commit_D':None,
                'source_state':p.SOURCE_UNFROZEN,
                'fresh_clone_verified':False, 'visible_edge_offline_verified':False,
                'version_identity_policy':copy.deepcopy(p.VERSION_IDENTITY_POLICY)}

    def manifest(self):
        return json.loads((self.root / 'package_manifest.json').read_text(encoding='utf-8'))

    def change_manifest(self, path, manifest, relative, data):
        path.write_bytes(data)
        entry = next(e for e in manifest['files'] if e['path'] == relative)
        entry.update(bytes=len(data), sha256=p.sha(data))
        (self.root / 'package_manifest.json').write_bytes(p.json_bytes(manifest))

    def test_valid_isolated_copy(self):
        result = p.verify_public(self.root)
        self.assertEqual((result['records'], result['ac_samples'], result['raw_log_files']), (100, 50463, 0))
        self.assertEqual(result['evidence_status'], {'Packaged': 162, 'Not Packaged': 990, 'Source Missing': 252})

    def test_source_commit_is_a_recorded_claim_not_git_verification(self):
        with self.edit('package_manifest.json') as target:
            manifest = self.manifest()
            manifest['source_snapshot_commit'] = 'a' * 40
            target.write_bytes(p.json_bytes(manifest))
            result = p.verify_public(self.root)
            self.assertFalse(result['source_commit_git_verified'])
            self.assertFalse(result['public_release_authorized'])

    def test_default_source_remains_truthfully_unfrozen(self):
        result = p.version_metadata(self.private_identity_fixture())
        self.assertIsNone(result['source_commit_S'])
        self.assertFalse(result['source_commit_git_verified'])
        self.assertEqual(result['git_round_trip'], 'NOT EXECUTED')

    def test_delivery_commit_claim_is_rejected_without_self_hash(self):
        for claim in ('a' * 40, '', False, 0, {}):
            with self.subTest(claim=claim):
                m = self.private_identity_fixture(); m['delivery_commit_D'] = claim
                with self.assertRaisesRegex(ValueError, 'D must remain null'):
                    p.version_metadata(m)

    def test_invalid_source_commit_claims_are_rejected(self):
        for claim in ('a' * 7, 'a' * 39, 'a' * 41, 'A' * 40, '0' * 40, True, 123, []):
            with self.subTest(claim=claim):
                m = self.private_identity_fixture(); m['source_commit_S'] = claim
                with self.assertRaisesRegex(ValueError, 'S must be null'):
                    p.version_metadata(m)

    def test_source_claim_and_unfrozen_state_cannot_conflict(self):
        for claim,state in ((None,p.SOURCE_RECORDED),('a'*40,p.SOURCE_UNFROZEN),(None,[]),(None,None)):
            with self.subTest(claim=claim):
                m = self.private_identity_fixture();m.update(source_commit_S=claim,source_state=state)
                with self.assertRaisesRegex(ValueError, 'Source state contradicts'):
                    p.version_metadata(m)

    def test_legacy_unfrozen_phase1_metadata_remains_compatible(self):
        m = self.private_identity_fixture(); m.pop('version_identity_policy',None)
        m.update(source_commit_S=None,delivery_commit_D=None,source_state=p.LEGACY_SOURCE_UNFROZEN)
        self.assertIsNone(p.version_metadata(m)['source_commit_S'])

    def test_missing_identity_or_changed_policy_is_rejected(self):
        for key in ('source_commit_S','delivery_commit_D'):
            with self.subTest(key=key):
                m = self.private_identity_fixture(); del m[key]
                with self.assertRaisesRegex(ValueError, 'Missing S/D'):
                    p.version_metadata(m)
        m = self.private_identity_fixture();m['version_identity_policy']={'delivery':'self-hash'}
        with self.assertRaisesRegex(ValueError, 'policy contradicts'):
            p.version_metadata(m)

    def test_pre_freeze_cannot_claim_final_clone_or_browser_acceptance(self):
        for key in ('fresh_clone_verified','visible_edge_offline_verified'):
            for claim in (True,1,'false',None):
                with self.subTest(key=key,claim=claim):
                    m=self.private_identity_fixture();m[key]=claim
                    with self.assertRaisesRegex(ValueError, 'cannot claim'):
                        p.version_metadata(m)

    def test_manifest_does_not_inventory_its_own_bytes(self):
        self.assertNotIn('package_manifest.json',[e['path']for e in self.manifest()['files']])

    def test_package_readme_matches_current_packager_guidance(self):
        self.assertEqual((self.root/'README.md').read_bytes(),p.PUBLIC_README.encode('utf-8'))

    def test_removed_evidence_rejected(self):
        e = next(e for e in self.manifest()['evidence'] if e['packaging_status'] == 'Packaged')
        with self.edit(e['package_path']) as target:
            target.unlink()
            with self.assertRaisesRegex(ValueError, 'missing'):
                p.verify_public(self.root)

    def test_changed_netlist_rejected(self):
        e = next(e for e in self.manifest()['evidence'] if e['package_path'] and e['package_path'].endswith('.cir'))
        with self.edit(e['package_path']) as target:
            target.write_bytes(target.read_bytes() + b'\ncorrupt')
            with self.assertRaisesRegex(ValueError, 'hash mismatch'):
                p.verify_public(self.root)

    def test_unlisted_file_rejected(self):
        with self.edit('unapproved.log') as target:
            target.write_bytes(b'not approved')
            with self.assertRaisesRegex(ValueError, 'Unexpected'):
                p.verify_public(self.root)

    def test_manifest_evidence_conflict_rejected(self):
        with self.edit('package_manifest.json') as target:
            m = self.manifest()
            next(e for e in m['evidence'] if e['packaging_status'] == 'Not Packaged')['packaging_status'] = 'Source Missing'
            target.write_bytes(p.json_bytes(m))
            with self.assertRaisesRegex(ValueError, 'contradicts'):
                p.verify_public(self.root)

    def test_external_link_rejected_even_with_updated_hash(self):
        with self.edit('package_manifest.json'), self.edit('index.html') as target:
            m = self.manifest()
            data = target.read_bytes().replace(b'</body>', b'<a href="https://example.invalid/leak">bad</a></body>')
            self.change_manifest(target, m, 'index.html', data)
            with self.assertRaisesRegex(ValueError, 'Nonlocal link'):
                p.verify_public(self.root)

    def test_dataset_contradiction_rejected_even_with_updated_hash(self):
        m = self.manifest()
        rel = 'dataset/phase2b_20261016T192835Z_tggxe_t6.json'
        with self.edit('package_manifest.json'), self.edit(rel) as target:
            data = json.loads(target.read_text(encoding='utf-8'))
            data['overview']['records'][20]['parameters']['RD']['value'] = -12345
            self.change_manifest(target, m, rel, p.json_bytes(data))
            with self.assertRaisesRegex(ValueError, 'overview conflict'):
                p.verify_public(self.root)

    def test_scope_expansion_rejected(self):
        with self.edit('package_manifest.json') as target:
            m = self.manifest()
            m['approved_raw_log'].append('outputs/unapproved/circuit.raw')
            target.write_bytes(p.json_bytes(m))
            with self.assertRaisesRegex(ValueError, 'scope mismatch'):
                p.verify_public(self.root)

    def test_path_traversal_rejected(self):
        for value in ['../source.raw', 'C:/private.raw', '/absolute.raw', 'safe/../../private.raw']:
            with self.subTest(value=value), self.assertRaises(ValueError):
                p.portable(value)

    def test_unknown_sensitive_path_stops_redaction(self):
        with self.assertRaisesRegex(ValueError, 'sensitive/path'):
            p.redact(b'Title: C:\\unreviewed\\secret.cir\nValues:\n123\n', 'outputs/experiment/candidate/op/circuit.raw', Path('Z:/example_project'))

    def test_redaction_preserves_numeric_bytes(self):
        source = b'Title: Z:\\example_project\\outputs\\example\\op\\circuit.cir\r\nValues:\r\n0\t1.234e-12\r\n'
        derived, fields = p.redact(source, 'outputs/example/op/circuit.raw', Path('Z:/example_project'))
        self.assertEqual(source.split(b'Values:')[1], derived.split(b'Values:')[1])
        self.assertEqual(fields[0]['field'], 'Title')
        self.assertNotEqual(p.sha(source), p.sha(derived))

    def test_build_refuses_existing_target(self):
        with self.assertRaisesRegex(ValueError, 'must be new'):
            p.build_public(self.root, self.root)


    def test_public_data_permission_requires_explicit_approval(self):
        with self.edit('package_manifest.json') as target:
            for value in (False, None, 1, 'true'):
                m = self.manifest()
                m['public_data_permission'] = value
                target.write_bytes(p.json_bytes(m))
                with self.assertRaisesRegex(ValueError, 'Owner-approved data scope'):
                    p.verify_public(self.root)
            m.pop('public_data_permission')
            target.write_bytes(p.json_bytes(m))
            with self.assertRaisesRegex(ValueError, 'Owner-approved data scope'):
                p.verify_public(self.root)

    def test_data_approval_does_not_approve_release_or_license(self):
        result = p.verify_public(self.root)
        self.assertIs(result['public_data_permission'], True)
        self.assertIs(result['public_release_authorized'], False)
        self.assertIs(result['software_license_decided'], False)
        for flag in ('public_release_authorized', 'software_license_decided'):
            for value in (True, 1, 'false', None):
                with self.subTest(flag=flag, value=value), self.edit('package_manifest.json') as target:
                    m = self.manifest()
                    m[flag] = value
                    target.write_bytes(p.json_bytes(m))
                    with self.assertRaisesRegex(ValueError, 'cannot claim publication or licence'):
                        p.verify_public(self.root)

    def test_approved_readme_contact_is_not_a_general_privacy_exception(self):
        with self.edit('package_manifest.json'), self.edit('README.md') as target:
            m = self.manifest()
            self.change_manifest(target, m, 'README.md',
                                 target.read_bytes() + b'\nother@example.invalid\n')
            with self.assertRaisesRegex(ValueError, 'README guidance mismatch'):
                p.verify_public(self.root)
        rel = next(e['path'] for e in self.manifest()['files'] if e['path'].endswith('.cir'))
        with self.edit('package_manifest.json'), self.edit(rel) as target:
            m = self.manifest()
            self.change_manifest(target, m, rel,
                                 target.read_bytes() + b'\n* lukexu3@outlook.com\n')
            with self.assertRaisesRegex(ValueError, 'sensitive/path'):
                p.verify_public(self.root)



    def test_notice_refresh_is_idempotent_and_preserves_saved_projection(self):
        relative = 'grid/index.html'
        text = (self.root/relative).read_text('utf-8')
        self.assertEqual(p.sync_candidate_notice(text, relative), text)
        data_before = p.DATA.search(text)[2]
        legacy = text.replace(p.public_notice(relative),
                              '<aside class="showcase-candidate-notice">Old local notice</aside>', 1)
        legacy = legacy.replace(p.PUBLIC_NOTICE_CSS, '', 1)
        refreshed = p.sync_candidate_notice(legacy, relative)
        self.assertEqual(p.DATA.search(refreshed)[2], data_before)
        self.assertIn(p.public_notice(relative), refreshed)
        self.assertIn(p.PUBLIC_NOTICE_CSS, refreshed)

    def test_notice_layout_removal_is_rejected_even_with_updated_hash(self):
        relative = 'grid/index.html'
        with self.edit('package_manifest.json'), self.edit(relative) as target:
            manifest = self.manifest()
            changed = target.read_bytes().replace(p.PUBLIC_NOTICE_CSS.encode('utf-8'), b'', 1)
            self.change_manifest(target, manifest, relative, changed)
            with self.assertRaisesRegex(ValueError, 'Candidate notice layout missing'):
                p.verify_public(self.root)

    def test_nested_notice_links_remain_inside_the_package(self):
        relative = next(e['path'] for e in self.manifest()['files']
                        if '/candidates/' in e['path'] and e['path'].endswith('.html'))
        parser = p.Links()
        parser.feed(p.public_notice(relative))
        self.assertEqual(len(parser.links), 1)
        p.check_link(parser.links[0], self.root/relative, self.root)
        stylesheet = (Path(__file__).resolve().parents[1]/'ui/analysis_workbench.css').read_text('utf-8')
        self.assertIn(p.PUBLIC_NOTICE_CSS, stylesheet)
        self.assertIn('margin-left:var(--sidebar-width)', p.PUBLIC_NOTICE_CSS)


    def test_public_renderer_regression_is_rejected_even_with_updated_payload_hash(self):
        relative = 'grid/index.html'
        with self.edit('package_manifest.json'), self.edit(relative) as target:
            m = self.manifest()
            old = target.read_text('utf-8')
            self.assertIn('Not Packaged / 未打包', old)
            changed = old.replace('Not Packaged / 未打包', 'Missing / 缺失', 1).encode('utf-8')
            self.change_manifest(target, m, relative, changed)
            with self.assertRaisesRegex(ValueError, 'presentation evidence labels'):
                p.verify_public(self.root)

    def test_ai_capability_claim_is_rejected_even_with_updated_payload_hash(self):
        relative = 'grid/index.html'
        with self.edit('package_manifest.json'), self.edit(relative) as target:
            m = self.manifest()
            old = target.read_text('utf-8')
            self.assertIn('Evidence-Linked', old)
            changed = old.replace('Evidence-Linked', 'AI-Augmented', 1).encode('utf-8')
            self.change_manifest(target, m, relative, changed)
            with self.assertRaisesRegex(ValueError, 'presentation labels'):
                p.verify_public(self.root)

    def test_public_presentation_refresh_preserves_saved_json_and_is_idempotent(self):
        for e in self.manifest()['files']:
            if not e['path'].endswith('.html'):
                continue
            value = (self.root/e['path']).read_text('utf-8')
            kind = p.page_data(value)['view_kind']
            with self.subTest(page=e['path']):
                self.assertEqual(p.sync_public_presentation(value, kind), value)
                legacy = value.replace('Evidence-Linked', 'AI-Augmented')
                refreshed = p.sync_public_presentation(legacy, kind)
                self.assertEqual(p.DATA.search(refreshed)[2], p.DATA.search(value)[2])
                self.assertEqual(refreshed, value)

    def test_private_ui_patch_retains_legacy_and_updated_renderer_compatibility(self):
        for kind, name in [('saved_grid_results', 'grid_workbench.js'),
                           ('saved_random_results', 'random_workbench.js'),
                           ('parameter_exploration', 'exploration_workbench.js')]:
            value = (Path(__file__).resolve().parents[1]/'ui'/name).read_text('utf-8')
            self.assertEqual(p.patch_ui(value, kind), value)
            legacy = ("a.artifact_id+' · Unavailable / 缺失'" if kind == 'parameter_exploration'
                      else "artifact.artifact_id+' · Missing / 缺失'")
            self.assertIn("+' · '+", p.patch_ui(legacy, kind))


class PublicPreparationChecks(unittest.TestCase):
    root = Path(__file__).resolve().parents[1]

    def test_attributes_cover_public_roots_without_private_freeze_inventory(self):
        lines=[line.split() for line in (self.root/'.gitattributes').read_text('utf-8').splitlines()
               if line.strip() and not line.startswith('#')]
        rules={parts[0]:parts[1:] for parts in lines}
        expected={'/circuits/**','/scripts/**','/tests/**','/ui/**','/demo/static/**',
                  '/docs/**','/README.md','/requirements*.txt','/.gitignore','/.gitattributes'}
        self.assertEqual(set(rules),expected)
        self.assertTrue(all(v==['-text','-filter','-ident','-working-tree-encoding'] for v in rules.values()))

    def test_local_manifest_does_not_authorize_publication_or_licensing(self):
        m=json.loads((self.root/'demo/static/package_manifest.json').read_text('utf-8'))
        self.assertEqual(m['schema'],p.PUBLIC_SCHEMA)
        self.assertIs(m['public_data_permission'],True)
        for key in ('public_release_authorized','software_license_decided'):
            self.assertIs(m[key],False)

    def test_private_freeze_files_and_license_are_not_copied(self):
        for name in ('demo/wp5_freeze_candidates.json','demo/wp5_file_allowlist.json',
                     'docs/wp5-owner-decisions.md','LICENSE','.git'):
            self.assertFalse((self.root/name).exists(),name)




    def test_manual_entry_redirect_and_fallback_stay_local(self):
        from html.parser import HTMLParser
        class EntryLinks(HTMLParser):
            def __init__(self):
                super().__init__()
                self.refresh = []
                self.links = []
                self.scripts = 0
            def handle_starttag(self, tag, attrs):
                a = dict(attrs)
                if tag == 'meta' and a.get('http-equiv', '').lower() == 'refresh':
                    self.refresh.append(a.get('content'))
                if tag == 'a':
                    self.links.append(a.get('href'))
                if tag == 'script':
                    self.scripts += 1
        entry = EntryLinks()
        entry.feed((self.root/'index.html').read_text('utf-8'))
        self.assertEqual(entry.refresh, ['0; url=demo/static/index.html'])
        self.assertEqual(entry.links, ['demo/static/index.html'])
        self.assertEqual(entry.scripts, 0)
        self.assertTrue((self.root/entry.links[0]).is_file())


class PublicContractSeparationTests(unittest.TestCase):
    setUpClass=classmethod(PackageChecks.setUpClass.__func__)
    tearDownClass=classmethod(PackageChecks.tearDownClass.__func__)
    edit=PackageChecks.edit
    manifest=PackageChecks.manifest
    private_identity_fixture=PackageChecks.private_identity_fixture
    change_manifest=PackageChecks.change_manifest

    def test_original_private_raw_scope_is_not_relaxed(self):
        # The original private privacy rule still rejects the new public contact.
        with self.assertRaisesRegex(ValueError, 'sensitive/path'):
            p.clean_text(p.PUBLIC_README)
        # Remove only that contact from the isolated fixture so the original
        # RAW/LOG cardinality check can be reached without changing its rule.
        with self.edit('package_manifest.json'), self.edit('README.md') as target:
            manifest = self.manifest()
            manifest.update(self.private_identity_fixture())
            fixture = p.PUBLIC_README.replace('lukexu3@outlook.com', '').encode('utf-8')
            self.change_manifest(target, manifest, 'README.md', fixture)
            with self.assertRaisesRegex(ValueError,'RAW/LOG scope mismatch'):
                p.verify(self.root)

    def test_public_copy_uses_only_explicit_existing_candidate(self):
        with tempfile.TemporaryDirectory(prefix='local_copy_synthetic_') as t:
            target=Path(t)/'copy'
            result=p.build_public(self.root,target)
            self.assertEqual(result['files'],272)
            self.assertEqual((target/'package_manifest.json').read_bytes(),
                             (self.root/'package_manifest.json').read_bytes())

    def test_public_mode_rejects_a_private_repository_argument(self):
        with patch('sys.argv',['packager','verify-public',str(self.root),'--repo',str(self.root)]):
            with self.assertRaisesRegex(ValueError,'never reads a private repository'):
                p.main()


if __name__ == '__main__':
    unittest.main(verbosity=2)
