"""Offline CLI tests. Only the proposal provider is replaced."""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from assistant_core import onboard, proposal
from assistant_core.test_onboard import DDL, proposals


COMMON = DDL.replace('REAL', 'INTEGER')
AMBIGUOUS = COMMON.replace('orders (', 'Orders (')


class AutoCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / 'private'
        self.ddl = self.root / 'test.sql'
        self.ddl.write_text(COMMON, encoding='utf-8-sig')
        self.profile = self.root / 'profile.json'
        self.out = self.root / 'config.json'
        self.config = {
            'tenant_id': 'private-tenant', 'issuer': 'host', 'audience': 'core', 'keys': {'sample': 'public.pem'},
            'sources': {'shop': {'database': 'secret.sqlite', 'tenant_columns': {'orders': 'org'},
                                 'scope_columns': {'orders': ['store_code']}}},
        }
        self.profile.write_text(json.dumps(self.config), encoding='utf-8')
        env = {name: '' for name in os.environ if name.startswith('ASSISTANT_') and name.endswith('_DIALECT')}
        for mock in (patch.object(Path, 'home', return_value=self.root), patch.dict(os.environ, env)):
            mock.start()
            self.addCleanup(mock.stop)
        provider = patch.object(proposal, 'propose', side_effect=proposals)
        self.propose = provider.start()
        self.addCleanup(provider.stop)

    def cli(self, *args, fail=False, default=False):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            argv = [str(arg) for arg in args]
            if not default:
                argv.extend(['--state', str(self.state)])
            try:
                onboard.main(argv)
            except SystemExit as error:
                self.assertTrue(fail, errors.getvalue())
                self.assertEqual(error.code, 2)
                self.assertEqual(output.getvalue(), '')
                return errors.getvalue()
            self.assertFalse(fail, output.getvalue())
        return output.getvalue()

    def analyze(self, *args, **kwargs):
        return self.cli('analyze', '--schema', self.ddl, *args, **kwargs)

    def answer(self):
        return self.cli('answer', '--choose', 'sales=2', '--choose', 'confirm=0')

    def build(self, fail=False):
        return self.cli('build', '--profile', self.profile, '--out', self.out, fail=fail)

    def load(self):
        return json.loads((self.state / 'state.json').read_bytes())

    def test_file_only_default_state_builds_with_single_named_profile(self):
        text = self.analyze(default=True)
        self.assertNotIn('--dialect', text)
        self.assertIn('[main]', text)
        self.assertIn('DDL dùng chung', text)
        self.state, = (self.root / '.assistant_core' / 'onboard').iterdir()
        self.assertIn(str(self.state), text)
        self.assertEqual(self.propose.call_args.args[0]['main']['dialect'], 'generic')
        self.answer()
        before = self.load()
        self.build()
        runtime = json.loads(self.out.read_bytes())
        self.assertEqual(runtime['sources']['shop']['source'], 'sqlite')
        self.assertEqual(runtime['resources']['sales']['source_id'], 'shop')
        self.assertEqual(runtime['resources']['sales']['value'], 'gross')
        self.assertEqual(self.load(), before)
        self.assertIn('Dùng lại', self.analyze(default=True))
        self.propose.assert_called_once()

    def test_profile_detects_sid_and_driver_without_persisting_inputs(self):
        self.ddl.write_text(DDL, encoding='utf-8')
        result = self.analyze('--profile', self.profile)
        self.assertIn('[shop] sqlite', result)
        self.assertEqual(self.propose.call_args.args[0]['shop']['dialect'], 'sqlite')
        self.answer()
        self.build()
        for secret in ('secret.sqlite', 'secret-comment', 'private-tenant', 'public.pem', '123456789',
                       'hidden-store', 'CREATE TABLE', 'test.sql', 'profile.json'):
            self.assertNotIn(secret, json.dumps(self.load()) + str(self.propose.call_args))
        self.propose.assert_called_once()

    def test_default_isolation_and_multi_source_order(self):
        self.analyze(default=True)
        other = self.root / 'second' / 'test.sql'
        other.parent.mkdir()
        other.write_bytes(self.ddl.read_bytes())
        self.cli('analyze', '--schema', other, default=True)
        for a, b in (('shop', 'ops'), ('ops', 'shop')):
            self.cli('analyze', '--schema', f'{a}={other}', '--schema', f'{b}={other}', default=True)
        self.assertEqual(len(list((self.root / '.assistant_core' / 'onboard').iterdir())), 3)
        self.assertEqual(self.propose.call_count, 3)
        self.assertEqual(set(self.propose.call_args.args[0]), {'ops', 'shop'})

    def test_ambiguous_source_saved_per_schema_and_no_stale_build(self):
        self.ddl.write_text(AMBIGUOUS, encoding='utf-8')
        self.assertIn('--dialect', self.analyze(fail=True))
        self.assertIn('analyze', self.build(fail=True))
        self.propose.assert_not_called()
        self.analyze('--dialect', 'postgres')
        self.answer()
        previous = self.load()
        self.ddl.write_text(AMBIGUOUS + '-- changed comment', encoding='utf-8')
        self.assertIn('Dùng lại', self.analyze())
        self.assertEqual(previous, self.load())
        self.ddl.write_text(AMBIGUOUS.replace('gross INTEGER', 'gross BIGINT'), encoding='utf-8')
        self.assertIn('--dialect', self.analyze(fail=True))
        self.assertEqual(self.load()['schemas'], previous['schemas'])
        self.assertEqual(self.load()['active'], previous['active'])
        self.assertIn('analyze', self.build(fail=True))
        self.assertIn('analyze', self.cli('answer', '--choose', 'sales=1', fail=True))
        self.assertFalse(self.out.exists())
        self.ddl.write_text(AMBIGUOUS, encoding='utf-8')
        self.assertIn('Dùng lại', self.analyze())
        self.assertEqual(previous, self.load())
        self.propose.assert_called_once()

    def test_repeated_driver_override_and_source_isolation(self):
        self.ddl.write_text(DDL, encoding='utf-8')
        for driver in ('postgres', 'sqlite', 'postgres'):
            self.cli('analyze', '--schema', f'a={driver}={self.ddl}')
            self.assertIn(f'[a] {driver}', self.cli('analyze', '--schema', f'a={self.ddl}'))
        self.assertIn('[b]', self.cli('analyze', '--schema', f'b={self.ddl}', fail=True))
        self.state = self.root / 'another'
        self.assertIn('[a]', self.cli('analyze', '--schema', f'a={self.ddl}', fail=True))
        self.assertEqual(self.propose.call_count, 2)

    def test_generic_to_explicit_dialect_reuses_review(self):
        self.analyze()
        self.answer()
        self.assertIn('Dùng lại', self.analyze('--dialect', 'sqlite'))
        self.assertIn('[main] sqlite', self.analyze())
        self.build()
        self.propose.assert_called_once()

    def test_legacy_state_preserves_review_under_auto_mode(self):
        self.ddl.write_text(DDL, encoding='utf-8')
        self.cli('analyze', '--schema', f'shop=sqlite={self.ddl}')
        self.answer()
        old = self.load()
        (self.state / 'state.json').write_text(json.dumps({k: old[k] for k in ('version', 'active', 'schemas')}),
                                               encoding='utf-8')
        self.assertIn('Dùng lại', self.cli('analyze', '--schema', f'shop={self.ddl}'))
        self.assertEqual(self.load()['schemas'], old['schemas'])
        self.build()
        self.propose.assert_called_once()

    def test_driver_only_required_at_build_when_metadata_equal(self):
        self.analyze()
        self.answer()
        self.config['sources']['shop']['database'] = 'inventory'
        self.profile.write_text(json.dumps(self.config), encoding='utf-8')
        self.assertIn('source', self.build(fail=True))
        self.assertFalse(self.out.exists())
        self.config['sources']['shop']['source'] = 'postgres'
        self.profile.write_text(json.dumps(self.config), encoding='utf-8')
        self.build()
        self.assertEqual(json.loads(self.out.read_bytes())['sources']['shop']['source'], 'postgres')
        self.propose.assert_called_once()

    def test_conflicting_connection_blocks_build_until_fixed(self):
        self.analyze('--profile', self.profile)
        self.answer()
        self.assertIn('xung đột', self.analyze('--dialect', 'mysql', '--profile', self.profile, fail=True))
        self.assertIn('analyze', self.build(fail=True))
        self.ddl.write_text(COMMON.replace('id INTEGER', 'id BIGSERIAL'), encoding='utf-8')
        self.assertIn('xung đột', self.analyze('--profile', self.profile, fail=True))
        self.assertIn('analyze', self.build(fail=True))
        self.ddl.write_text(COMMON, encoding='utf-8')
        self.assertIn('Dùng lại', self.analyze('--profile', self.profile))
        self.build()
        self.propose.assert_called_once()

    def test_explicit_id_is_never_bound_to_another_source(self):
        self.cli('analyze', '--schema', f'main={self.ddl}')
        self.answer()
        self.build(fail=True)
        self.assertFalse(self.out.exists())
        self.propose.assert_called_once()
