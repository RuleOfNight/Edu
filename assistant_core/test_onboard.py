import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from assistant_core import onboard
from assistant_core.proposal import propose as request_proposals


DDL = """
-- secret-comment
CREATE TABLE orders (id INTEGER PRIMARY KEY, org TEXT NOT NULL, store_code TEXT NOT NULL,
                     gross REAL, net REAL DEFAULT 123456789);
INSERT INTO orders VALUES (1, 'hidden-org', 'hidden-store', 120, 100);
"""


def proposals(catalogs):
    sid = sorted(catalogs)[0]

    def option(title, value, metric='sum'):
        return {'title': title, 'resource': {
            'source_id': sid, 'table': 'orders', 'tenant_column': 'org', 'dimensions': ['store_code'],
            'metric': metric, 'value': value, 'label': title, 'grain': 'Mỗi đơn', 'keywords': [title],
        }}

    return {'proposals': [
        {'id': 'sales', 'question': 'Cách tính doanh thu nào?',
         'options': [option('Trước thuế', 'net'), option('Sau thuế', 'gross')]},
        {'id': 'volume', 'question': '', 'options': [option('Số đơn', 'id', 'count')]},
        {'id': 'confirm', 'question': 'Cần số tiền trung bình?', 'options': [option('Trung bình', 'net', 'avg')]},
    ], 'tenant_columns': {source: {'orders': 'org'} for source in catalogs}}


class OnboardCases(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / 'workspace'
        self.snapshot = self.state / 'state.json'
        self.ddl = self.root / 'shop.sql'
        self.ddl.write_text(DDL, encoding='utf-8-sig')
        self.analyze = ['analyze', '--schema', f'shop=sqlite={self.ddl}']
        self.profile = self.root / 'profile.json'
        self.out = self.root / 'config.json'
        self.build = ['build', '--profile', str(self.profile), '--out', str(self.out)]
        self.profile.write_text(json.dumps({
            'tenant_id': 'private-tenant', 'issuer': 'host', 'audience': 'core', 'keys': {'sample': 'public.pem'},
            'sources': {'shop': {'database': 'shop.sqlite', 'tenant_columns': {'orders': 'org'},
                                 'scope_columns': {'orders': ['store_code']}}},
        }), encoding='utf-8')
        mock = patch('assistant_core.proposal.propose', side_effect=proposals)
        self.propose = mock.start()
        self.addCleanup(mock.stop)

    def cli(self, *args, fail=False):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            argv = [*args, '--state', str(self.state)]
            if fail:
                with self.assertRaises(SystemExit) as raised:
                    onboard.main(argv)
                self.assertEqual(raised.exception.code, 2)
                self.assertEqual(output.getvalue(), '')
                return errors.getvalue()
            try:
                onboard.main(argv)
            except SystemExit:
                self.fail(errors.getvalue())
        return output.getvalue()

    def test_review_build_and_no_overwrite(self):
        text = self.cli(*self.analyze)
        for item in ('[sales]', 'Cách tính', '1. Trước thuế', '2. Sau thuế', 'shop.orders',
                     'SUM(net)', 'store_code', 'COUNT(id)', 'Cần số tiền trung bình?', '0. Bỏ qua'):
            self.assertIn(item, text)
        self.assertIn('confirm', self.cli(*self.build, fail=True))
        self.assertFalse(self.out.exists())
        self.cli('answer', '--choose', 'sales=2', '--choose', 'confirm=0')
        self.cli(*self.build)
        data = self.out.read_bytes()
        resources = json.loads(data)['resources']
        self.assertEqual(set(resources), {'sales', 'volume'})
        self.assertEqual(resources['sales']['value'], 'gross')
        self.assertIn('đã tồn tại', self.cli(*self.build, fail=True))
        self.assertEqual(self.out.read_bytes(), data)
        for secret in ('secret-comment', 'hidden-org', 'hidden-store', '123456789', 'private-tenant', 'public.pem'):
            self.assertNotIn(secret, self.snapshot.read_text(encoding='utf-8') + text + str(self.propose.call_args))
        self.propose.assert_called_once()

    def test_bad_choice_and_write_failure_are_atomic(self):
        self.cli(*self.analyze)
        before = self.snapshot.read_bytes()
        for entry in ('missing=1', 'confirm=2', 'sales=1', 'confirm=-1', 'confirm=abc'):
            self.cli('answer', '--choose', 'sales=2', '--choose', entry, fail=True)
            self.assertEqual(self.snapshot.read_bytes(), before)
        with patch('assistant_core.onboard.os.replace', side_effect=OSError('private-failure')):
            self.assertNotIn('private-failure', self.cli('answer', '--choose', 'sales=2', fail=True))
        self.assertEqual(self.snapshot.read_bytes(), before)
        self.assertEqual({p.name for p in self.state.iterdir()}, {'state.json', '.onboard.lock'})

    @patch('assistant_core.proposal._request')
    def test_cache_reuses_pending_partial_and_complete_review(self, request):
        # Exercise normalization at the provider boundary with a flat single-source reply.
        reply = proposals({'shop': {}})
        reply['tenant_columns'] = reply['tenant_columns']['shop']
        request.return_value = reply
        self.propose.side_effect = request_proposals
        first = self.cli(*self.analyze)
        for choice in ('sales=1', 'sales=2', 'sales=0', 'confirm=1', 'confirm=0'):
            self.assertIn('--choose ' + choice, first)
        self.assertIn('Còn 2 câu hỏi', first)
        for choice, expected, saved in (
                (None, 'Còn 2 câu hỏi', {'volume': 1}),
                ('sales=2', 'Còn 1 câu hỏi', {'volume': 1, 'sales': 2}),
                ('confirm=0', 'onboard build', {'volume': 1, 'sales': 2, 'confirm': 0})):
            with self.subTest(choice=choice):
                if choice:
                    self.cli('answer', '--choose', choice)
                before = self.snapshot.read_bytes()
                result = self.cli(*self.analyze)
                self.assertIn('Dùng lại', result)
                self.assertIn(expected, result)
                if 'sales' in saved:
                    self.assertNotIn('--choose sales=', result)
                state = json.loads(before)
                self.assertEqual(state['schemas'][state['active']]['choices'], saved)
                self.assertEqual(self.snapshot.read_bytes(), before)
                self.propose.assert_called_once()
                request.assert_called_once()

    def test_failed_schema_switch_blocks_stale_review_until_cached_schema_is_reselected(self):
        self.cli(*self.analyze)
        self.cli('answer', '--choose', 'sales=2', '--choose', 'confirm=0')
        before = self.snapshot.read_bytes()
        self.ddl.write_text(DDL.replace('gross REAL', 'gross INTEGER'), encoding='utf-8')
        self.propose.side_effect = lambda _: {'error': 'private-provider-response'}
        self.assertNotIn('private-provider-response', self.cli(*self.analyze, fail=True))
        self.assertEqual(self.snapshot.read_bytes(), before)
        self.assertEqual((self.state / '.onboard.pending').read_bytes(), b'')
        self.assertIn('analyze', self.cli(*self.build, fail=True))
        self.assertIn('analyze', self.cli('answer', '--choose', 'sales=1', fail=True))
        self.assertFalse(self.out.exists())
        self.ddl.write_text(DDL, encoding='utf-8')
        self.assertIn('Dùng lại', self.cli(*self.analyze))
        self.assertEqual(self.snapshot.read_bytes(), before)
        self.cli(*self.build)
        self.assertEqual(json.loads(self.out.read_bytes())['resources']['sales']['value'], 'gross')
        self.assertEqual(self.propose.call_count, 2)

    def test_cache_per_version_and_failure_preserves_answers(self):
        self.cli(*self.analyze)
        self.cli('answer', '--choose', 'sales=2', '--choose', 'confirm=0')
        snapshot = self.snapshot.read_bytes()
        self.ddl.write_text(DDL + '-- new comment\n', encoding='utf-8')
        self.assertIn('Dùng lại', self.cli(*self.analyze))
        self.assertEqual(snapshot, self.snapshot.read_bytes())
        self.propose.assert_called_once()
        self.ddl.write_text(DDL.replace('gross REAL', 'gross INTEGER'), encoding='utf-8')
        self.propose.side_effect = RuntimeError('authorization-secret')
        self.assertNotIn('authorization-secret', self.cli(*self.analyze, fail=True))
        self.assertEqual(snapshot, self.snapshot.read_bytes())
        self.propose.side_effect = proposals
        self.assertIn('Schema đã thay đổi', self.cli(*self.analyze))
        self.assertIn('sales', self.cli(*self.build, fail=True))
        self.ddl.write_text(DDL, encoding='utf-8')
        self.assertIn('Dùng lại', self.cli(*self.analyze))
        self.assertEqual(self.propose.call_count, 3)
        self.cli(*self.build)
        self.assertEqual(json.loads(self.out.read_bytes())['resources']['sales']['value'], 'gross')

    def test_single_and_multiple_sources_are_isolated(self):
        self.cli('analyze', '--schema', str(self.ddl), '--dialect', 'sqlite')
        self.assertEqual(set(self.propose.call_args.args[0]), {'main'})
        other = ['--schema', f'ops=sqlite={self.ddl}']
        self.cli(*self.analyze, *other)
        self.assertEqual(set(self.propose.call_args.args[0]), {'ops', 'shop'})
        self.cli('analyze', *other, *self.analyze[1:])
        self.cli(*self.analyze, *self.analyze[1:], fail=True)
        self.assertEqual(self.propose.call_count, 2)
        self.state = self.root / 'another'
        self.cli(*self.analyze, *other)
        self.assertEqual(self.propose.call_count, 3)

    def test_modified_option_order_invalidates_decisions(self):
        self.cli(*self.analyze)
        self.cli('answer', '--choose', 'sales=1', '--choose', 'confirm=0')
        state = json.loads(self.snapshot.read_bytes())
        proposal = state['schemas'][state['active']]['raw']['proposals'][0]
        proposal['options'].reverse()
        self.snapshot.write_text(json.dumps(state), encoding='utf-8')
        before = self.snapshot.read_bytes()
        self.assertIn('không nhất quán', self.cli(*self.build, fail=True))
        self.assertFalse(self.out.exists())
        self.assertEqual(self.snapshot.read_bytes(), before)
        self.propose.assert_called_once()

    def test_bad_inputs_keep_last_good_version(self):
        self.cli(*self.analyze)
        self.cli('answer', '--choose', 'sales=2', '--choose', 'confirm=0')
        before = self.snapshot.read_bytes()
        self.ddl.write_text("CREATE TABLE x (bad TEXT DEFAULT 'hidden-ddl", encoding='utf-8')
        self.assertNotIn('hidden-ddl', self.cli(*self.analyze, fail=True))
        self.profile.write_text('{"keys":"secret-value","keys":{}}', encoding='utf-8')
        self.assertNotIn('secret-value', self.cli(*self.build, fail=True))
        self.assertEqual(before, self.snapshot.read_bytes())
        self.assertFalse(self.out.exists())
        self.propose.assert_called_once()

    def test_lookup_display_identifies_foreign_key(self):
        option = {'title': 'Doanh thu', 'resource': {
            'source_id': 'ops', 'schema_name': 'public', 'table': 'orders',
            'metric': 'sum', 'value': 'amount', 'unit': 'VND', 'date_column': 'paid_at',
            'lookups': {'region': {'table': 'stores', 'column': 'zone', 'via': [['org', 'billing_id']]}}}}
        text = onboard._option(1, option)
        for part in ('ops.public.orders', 'SUM(amount) VND', 'billing_id', 'stores.zone', 'paid_at'):
            self.assertIn(part, text)

    def test_busy_workspace(self):
        with onboard._locked(self.state):
            self.assertIn('đang bận', self.cli(*self.analyze, fail=True))
        self.propose.assert_not_called()
        self.cli(*self.analyze)
        self.propose.assert_called_once()


if __name__ == '__main__':
    unittest.main()
