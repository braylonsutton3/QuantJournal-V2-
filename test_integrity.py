"""Offline publisher, data integrity, snapshot, and browser contract tests."""
import json
import os
import re
from html import unescape
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import UUID

import app as journal
from app import app, state, Notion, sync
from test_v11 import (
    SOURCE, STATISTICS, RESEARCH, BACKTESTING, TRADE, ENTRY, BACKTEST_ENTRY,
    MNQ_TRADE, MNQ_LINES, MNQ_TITLE, ReadOnlyNotion, block, text,
)


class MemoryJournal(ReadOnlyNotion):
    """Exercise the real publisher with writes restricted to an in-memory Statistics page."""

    def __init__(self):
        super().__init__()
        self.sources = [(TRADE, 'MES sample')]
        self.entries = {}
        self.writes = []
        self.invalid = False

    def pages(self, parent):
        if parent == SOURCE:
            return self.sources
        if parent == STATISTICS:
            return [(key, value[0]) for key, value in self.entries.items()]
        return super().pages(parent)

    def lines(self, page):
        if self.invalid and page == TRADE:
            return []
        if page == MNQ_TRADE:
            return MNQ_LINES
        return super().lines(page)

    def blocks(self, page):
        if page in self.entries:
            return [block(page, 'paragraph', {'rich_text': [text(self.entries[page][1])]})]
        return super().blocks(page)

    def call(self, method, path, json):
        self.writes.append((method, path))
        if method == 'POST' and path == 'pages' and json['parent'] == {'page_id': STATISTICS}:
            uid = str(UUID(int=len(self.entries)+1))
            title = json['properties']['title']['title'][0]['text']['content']
            self.entries[uid] = [title, json['children'][0]['paragraph']['rich_text'][0]['text']['content']]
            return {'id': uid}
        if method == 'PATCH' and path.startswith('blocks/'):
            uid = path.split('/')[1]
            self.entries[uid][1] = json['paragraph']['rich_text'][0]['text']['content']
            return {'id': uid}
        raise AssertionError('Unexpected write')


class IntegrityTests(TestCase):
    def setUp(self):
        self.n = MemoryJournal()
        self.client = app.test_client()
        self.auth = ('quantjournal', 'test-only')
        for ctx in (
            patch.dict(state),
            patch.dict(os.environ, {
                'TRADING_JOURNAL_ID': SOURCE, 'STATISTICS_JOURNAL_ID': STATISTICS,
                'RESEARCH_JOURNAL_ID': RESEARCH, 'BACKTESTING_JOURNAL_ID': BACKTESTING,
                'APP_PASSWORD': self.auth[1], 'PUBLISH_STATISTICS': '1',
            }, clear=True),
            patch('app.Notion', return_value=self.n),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)

    def get(self, url):
        response = self.client.get(url, auth=self.auth)
        self.assertEqual(response.status_code, 200)
        return response.get_data(as_text=True)

    def test_first_publish_and_repeat_are_consistent(self):
        sync()
        self.assertIsNone(state['error'])
        report = state['reports'][0]
        self.assertEqual(report['content'], self.n.entries[report['id']][1])
        self.assertIn('\nStatus: Included\n', self.get('/statistics/'+report['id']))
        self.assertIn(state['summary']['url'], self.get('/statistics'))
        self.assertIn('Trades: 1', state['summary']['content'])
        self.assertEqual(len(self.n.writes), 2)
        sync()
        self.assertEqual(len(self.n.writes), 2)

    def test_correction_exclusion_and_reinstatement_in_one_pass_each(self):
        sync()
        rid = state['reports'][0]['id']
        self.n.entries[rid][1] += '\nStale value'
        sync()
        self.assertNotIn('Stale value', self.get('/statistics/'+rid))
        self.n.invalid = True
        sync()
        self.assertIn('Status: Excluded', self.get('/statistics/'+rid))
        self.assertIn('No statistical section', self.get('/trades'))
        self.assertIn('No included trades', self.get('/'))
        self.n.invalid = False
        sync()
        self.assertIn('Status: Included', self.get('/statistics/'+rid))
        self.assertEqual(len(self.n.entries), 2)

    def test_new_trade_research_and_backtest_flow(self):
        sync()
        self.n.sources.extend([(MNQ_TRADE, MNQ_TITLE)] * 2)
        self.n.research.append(('new', '002 — Additional research'))
        self.n.backtesting.append(('new', '002 — Additional test'))
        sync()
        self.assertEqual(len(state['reports']), 2)
        self.assertIn('Trades: 2', state['summary']['content'])
        self.assertIn('50.00%', self.get('/statistics'))
        self.assertIn('50.00%', self.get('/'))
        self.assertIn(MNQ_TRADE, self.get('/trades'))
        self.assertIn('108.50', self.get('/trade/'+MNQ_TRADE))
        self.assertIn('instrument: MNQ', self.get('/statistics/'+state['reports'][1]['id']))
        self.assertIn('Additional research', self.get('/research'))
        self.assertIn('Additional test', self.get('/backtesting'))

    def test_deleted_source_and_duplicate_report_do_not_inflate_results(self):
        sync()
        original = state['reports'][0]['id']
        duplicate = str(UUID(int=99))
        self.n.entries[duplicate] = list(self.n.entries[original])
        sync()
        self.assertEqual(len(state['trades']), 1)
        self.assertIn('Duplicate of another', self.get('/statistics/'+duplicate))
        self.n.sources.clear()
        sync()
        self.assertIn('Source page no longer listed', self.get('/statistics/'+original))
        self.assertEqual(state['trades'], [])

    def test_reader_never_publishes(self):
        os.environ.pop('PUBLISH_STATISTICS')
        sync()
        self.assertEqual(self.n.writes, [])
        self.assertIn('awaiting publication', self.get('/trade/'+TRADE))
        self.assertIn('after it is published', self.get('/statistics'))

    def test_wrong_destination_cannot_write_into_source_journals(self):
        for parent in (SOURCE, RESEARCH, BACKTESTING):
            os.environ['STATISTICS_JOURNAL_ID'] = parent
            sync()
            self.assertIsNotNone(state['error'])
            self.assertEqual(self.n.writes, [])

    def test_temporary_failure_keeps_snapshot_without_echoing_errors(self):
        sync()
        last = state['last']
        with patch.object(self.n, 'pages', side_effect=RuntimeError('private-message')):
            with self.assertLogs(app.logger, level='WARNING') as logs:
                sync()
        self.assertEqual(state['last'], last)
        self.assertNotIn('private-message', str(logs.output))
        self.assertNotIn('private-message', self.get('/'))
        self.assertIn('last available snapshot', self.get('/'))
        self.assertIn('MES sample', self.get('/trades'))
        self.assertFalse(state['running'])
        sync()
        self.assertIsNone(state['error'])

    def test_directory_failure_and_detail_fallback(self):
        sync()
        original = self.n.blocks
        def failed(page):
            if page in (ENTRY, BACKTEST_ENTRY):
                raise RuntimeError('internal-detail')
            return original(page)
        with patch.object(self.n, 'blocks', side_effect=failed):
            sync()
            for tab, uid in (('research', ENTRY), ('backtesting', BACKTEST_ENTRY)):
                self.assertIn('last available directory', self.get('/'+tab))
                detail = self.client.get('/'+tab+'/'+uid, auth=self.auth)
                self.assertEqual(detail.status_code, 503)
                self.assertNotIn(b'internal-detail', detail.data)
                self.assertIn(b'Open the original in Notion', detail.data)
        sync()
        self.assertNotIn('Partial sync', self.get('/'))

    def test_unauthorized_responses_and_privacy_headers(self):
        for path in ('/', '/trades', '/trade/'+TRADE, '/statistics', '/statistics/1',
                     '/research', '/research/'+ENTRY, '/backtesting',
                     '/backtesting/'+BACKTEST_ENTRY, '/sync-status', '/sync'):
            method = self.client.post if path == '/sync' else self.client.get
            for auth in (None, ('wrong', self.auth[1]), (self.auth[0], 'incorrect')):
                with self.subTest(path=path):
                    response = method(path, auth=auth)
                    self.assertEqual(response.status_code, 401)
                    self.assertIn('Basic', response.headers['WWW-Authenticate'])
                    self.assertIn('no-store', response.headers['Cache-Control'])
        response = self.client.get('/', auth=self.auth)
        self.assertIn('no-store', response.headers['Cache-Control'])
        self.assertIn("frame-ancestors 'none'", response.headers['Content-Security-Policy'])
        self.assertEqual(response.headers['Referrer-Policy'], 'no-referrer')
        os.environ.pop('APP_PASSWORD')
        self.assertEqual(self.client.get('/').status_code, 503)
        self.assertEqual(self.client.get('/health').status_code, 200)

    def test_guard_manual_sync_and_keep_active_tab(self):
        for headers in [{'Sec-Fetch-Site': 'cross-site'}, {'Origin': 'https://other.invalid'}]:
            self.assertEqual(self.client.post('/sync', headers=headers, auth=self.auth).status_code, 403)
        self.assertEqual(self.client.get('/sync', auth=self.auth).status_code, 405)
        state['running'] = True
        with patch('app.threading.Thread') as thread:
            for tab, path in [('trade_directory','/trades'), ('statistics','/statistics'),
                              ('research','/research'), ('backtesting','/backtesting'),
                              ('home','/'), ('unknown','/')]:
                response = self.client.post('/sync', data={'tab':tab}, auth=self.auth)
                self.assertEqual(response.location, path)
            thread.assert_not_called()
        self.assertEqual(json.loads(self.get('/sync-status')), {'running': True})
        self.assertIn('data-running', self.get('/'))

    def test_manual_sync_from_http_to_first_published_summary(self):
        complete = Event()
        original = journal.sync
        def worker(*args):
            try:
                original(*args)
            finally:
                complete.set()
        with patch('app.sync', side_effect=worker):
            response = self.client.post('/sync', auth=self.auth, data={'tab':'statistics'},
                                        headers={'Origin':'http://localhost'})
            self.assertEqual(response.location, '/statistics')
            self.assertTrue(complete.wait(3))
        self.assertEqual(json.loads(self.get('/sync-status')), {'running':False})
        self.assertIn('QJ:SUMMARY', self.get('/statistics'))
        self.assertEqual(len(self.n.entries), 2)

    def test_chart_sequence_and_signed_zero(self):
        sync()
        trade = state['trades'][0]
        state['trades'] = [dict(trade, id=str(i), r=r, pnl=p)
                           for i,(r,p) in enumerate([(0.125,5),(-1.0,-20),(-0.0,0)])]
        chart = json.loads(unescape(re.search('data-points="([^"]+)"', self.get('/'))[1]))
        self.assertEqual([p[2] for p in chart], [0.125,-0.875,-0.875])
        self.assertEqual([p[3] for p in chart], [5,-15,-15])
        self.assertEqual(chart[0][5], '+0.12R')
        self.assertEqual(chart[-1][6], '−$15.00')
        self.assertEqual(chart[-1][4], '/trade/2')
        self.assertNotIn('-0.00R', self.get('/trades'))
        self.assertNotIn('-0.0000R', self.get('/trade/2'))

    def test_pagination_preserves_return_page(self):
        sync()
        trade = state['trades'][0]
        state['trades'] = [dict(trade, id=str(i)) for i in range(21)]
        self.assertIn('/trade/0?page=2', self.get('/trades?page=2'))
        self.assertIn('/trades?page=2', self.get('/trade/0?page=2'))
        self.assertIn('Page 2 of 2', self.get('/trades?page=999'))
        self.assertIn('Page 1 of 2', self.get('/trades?page=bad'))
        self.assertEqual(self.client.get('/trade/missing', auth=self.auth).status_code, 404)

    def test_cursor_integrity_and_invalid_json(self):
        notion = object.__new__(Notion)
        page = {'results': [1], 'has_more':True, 'next_cursor':'a'}
        notion.call = Mock(side_effect=[page, {'results':[2], 'has_more':False}])
        self.assertEqual(list(notion.blocks('parent')), [1,2])
        self.assertEqual(notion.call.call_args.kwargs['params']['start_cursor'], 'a')
        for bad in ([page,page], [{'results':[],'has_more':True}], [{'results':[]}], [None]):
            notion.call = Mock(side_effect=bad)
            with self.assertRaises(RuntimeError):
                list(notion.blocks('parent'))
        del notion.call
        notion.session = Mock()
        notion.session.request.return_value.json.side_effect = ValueError()
        with patch('app.time.sleep'), self.assertRaises(RuntimeError):
            notion.call('GET', 'test')

    def test_rate_limit_then_success_and_invalid_delay(self):
        notion = object.__new__(Notion)
        notion.session = Mock()
        limited = Mock(status_code=429, headers={'Retry-After':'1'})
        success = Mock(status_code=200, ok=True)
        success.json.return_value = {'results':[]}
        notion.session.request.side_effect = [limited, success]
        with patch('app.time.sleep') as pause:
            self.assertEqual(notion.call('GET','test'), {'results':[]})
            pause.assert_any_call(1)
        limited.headers['Retry-After'] = 'unexpected'
        notion.session.request.side_effect = [limited]
        with patch('app.time.sleep'), self.assertRaises(RuntimeError):
            notion.call('GET','test')

    def test_trade_read_failure_never_excludes_or_republishes(self):
        sync()
        with patch.object(self.n, 'lines', side_effect=ValueError('decoder failed')):
            sync()
        self.assertEqual(len(self.n.writes), 2)
        self.assertEqual(len(state['trades']), 1)
        self.assertEqual(state['skipped'], [])
        self.assertIsNotNone(state['error'])

    def test_optional_directory_failure_does_not_block_other_journals(self):
        os.environ['RESEARCH_JOURNAL_ID'] = 'invalid'
        sync()
        self.assertIsNone(state['error'])
        self.assertIsNotNone(state['research_error'])
        self.assertIsNone(state['backtesting_error'])
        self.assertIn('Baseline backtest', self.get('/backtesting'))
        self.assertIn('Trades: 1', state['summary']['content'])

    def test_first_sync_does_not_show_false_zero_results(self):
        state.update(last=None, running=True, trades=[])
        page = self.get('/')
        self.assertIn('Reading journals', page)
        self.assertNotIn('No trades this week', page)
        self.assertNotIn('0.00%', page)

    def test_empty_and_unavailable_detail_pages(self):
        sync()
        with patch.object(self.n, 'blocks', return_value=[]):
            self.assertIn('is empty', self.get('/backtesting/'+BACKTEST_ENTRY))
            self.assertIn('is empty', self.get('/research/'+ENTRY))
        self.assertEqual(self.client.get('/statistics/missing', auth=self.auth).status_code, 404)
