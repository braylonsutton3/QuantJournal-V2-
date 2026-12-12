import os
from base64 import b64encode
from datetime import date
from unittest import TestCase
from unittest.mock import patch

from app import Notion, app, state, sync, summary_text
from journal_views import period_calendar

SOURCE = '12345678-1234-1234-1234-123456789abc'
STATISTICS = '23456789-1234-1234-1234-123456789abc'
RESEARCH = '34567890-1234-1234-1234-123456789abc'
BACKTESTING = '34567890-1234-1234-1234-123456789abd'
TRADE = '45678901-1234-1234-1234-123456789abc'
REPORT = '56789012-1234-1234-1234-123456789abc'
SUMMARY = '67890123-1234-1234-1234-123456789abc'
ENTRY = '78901234-1234-1234-1234-123456789abc'
BACKTEST_ENTRY = '78901234-1234-1234-1234-123456789abd'


def text(value, **options):
    return {'plain_text': value, **options}


def block(id, kind, data, children=False):
    return {'id': id, 'type': kind, kind: data, 'has_children': children}


class ReadOnlyNotion(Notion):
    def __init__(self):
        self.research = [(ENTRY, '001')]
        self.backtesting = [(BACKTEST_ENTRY, '001-Baseline backtest')]

    def pages(self, parent):
        return {
            SOURCE: [(TRADE, 'Dec 9, 2026 | Asia MES long')],
            STATISTICS: [(REPORT, f'001 — Asia MES long [QJ:{TRADE}]'),
                         (SUMMARY, 'QuantJournal Performance [QJ:SUMMARY]')],
            RESEARCH: self.research,
            BACKTESTING: self.backtesting,
        }[parent]

    def blocks(self, id):
        return iter({
            TRADE: [block('trade', 'paragraph', {'rich_text': [text(
                '\n'.join(['QuantJournal Statistical Data', 'Trade date: 2026-12-09',
                          'Entry time (ET): 18:18', 'Session: Asia', 'Direction: Long',
                          'Entry price: 7287.25', 'Original stop-loss price: 7278.75',
                          'Original take-profit price: 7303.75', 'Executed exit price: 7291.25',
                          'Initial risk in points: 8.50', 'Initial risk in dollars: $42.50',
                          'Original target R: 1.94R', 'Realized R (+/-): +0.47R',
                          'Realized dollar amount (+/-): +$20.00', 'Outcome: Win']) )]})],
            REPORT: [block('report', 'paragraph', {'rich_text': [text(f'Source ID: {TRADE}\nStatus: Included')]})],
            SUMMARY: [block('summary', 'paragraph', {'rich_text': [text(
                summary_text([{'date': '2026-12-09', 'r': 4 / 8.5, 'pnl': 20}], [], date(2026, 12, 9)))]})],
            BACKTEST_ENTRY: [
                block('backtest-heading', 'heading_1', {'rich_text': [text('Baseline backtest')]}),
                block('backtest-summary', 'paragraph', {'rich_text': [text('Status: In Progress')]}),
            ],
            ENTRY: [
                block('heading', 'heading_1', {'rich_text': [text('Baseline dataset')]}),
                block('evidence', 'paragraph', {'rich_text': [text('Hypothesis <script>'), text(' Unsafe', href='javascript:alert(1)')]}),
                block('table', 'table', {'has_column_header': True}, children=True),
            ],
            'table': [block('cell', 'table_row', {'cells': [[text('Evidence')], [text('Limitations')]]})],
            'new': [],
        }[id])

    def call(self, method, path, **kwargs):
        raise AssertionError(f'Unexpected Notion request {method} {path}')


class Version11Tests(TestCase):
    def test_calendar_across_months_and_break_even(self):
        trades = [
            {'date': '2026-12-31', 'r': 1.5, 'pnl': 25},
            {'date': '2026-12-31', 'r': -0.5, 'pnl': -25},
            {'date': '2027-01-01', 'r': -1.25, 'pnl': -50},
        ]
        today = date(2027, 1, 1)
        week = period_calendar(trades, today, '2027-01-01', 'week')
        self.assertEqual(len(week['days']), 7)
        self.assertEqual((week['days'][3]['count'], week['days'][3]['r'],
                          week['days'][3]['tone']), (2, 1, 'flat'))
        self.assertEqual(week['days'][4]['tone'], 'loss')
        month = period_calendar(trades, today, '2027-01-01', 'month')
        self.assertEqual(month['trades'], trades[2:])
        self.assertEqual(month['previous'], date(2026, 12, 31))

    def test_page_mention_uses_the_source_title_and_canonical_link(self):
        from journal_views import notion_url, rich_reference
        mention = text('Untitled', mention={'type': 'page', 'page': {'id': TRADE}})
        self.assertEqual(rich_reference(mention, {TRADE: 'Source trade'}),
                         ('Source trade', notion_url(TRADE)))

    def test_separate_deployment_reads_all_four_journals(self):
        notion = ReadOnlyNotion()
        credentials = {'Authorization': 'Basic ' + b64encode(b'quantjournal:local').decode()}
        variables = {'TRADING_JOURNAL_ID': SOURCE, 'STATISTICS_JOURNAL_ID': STATISTICS,
                     'RESEARCH_JOURNAL_ID': RESEARCH, 'BACKTESTING_JOURNAL_ID': BACKTESTING,
                     'APP_PASSWORD': 'local',
                     'PUBLISH_STATISTICS': '0'}
        with patch.dict(state), patch.dict(os.environ, variables), patch('app.Notion', return_value=notion):
            sync()
            self.assertIsNone(state['error'])
            self.assertIsNone(state['research_error'])
            self.assertIsNone(state['backtesting_error'])
            self.assertEqual(state['backtesting'][0]['title'], 'Baseline backtest')
            self.assertAlmostEqual(state['trades'][0]['r'], 4 / 8.5)
            self.assertEqual(state['trades'][0]['pnl'], 20)
            self.assertEqual(state['reports'][0]['id'], REPORT)
            self.assertEqual(state['research'][0]['title'], 'Baseline dataset')
            notion.research.append(('new', 'New research'))
            sync()
            self.assertEqual(len(state['research']), 2)

            client = app.test_client()
            for route, expected in (
                ('/?period=month&date=2026-12-09', '+$20.00'),
                ('/trades', 'Asia MES long'),
                (f'/trade/{TRADE}', '7287.25'),
                ('/statistics', 'QJ:SUMMARY'),
                (f'/statistics/{REPORT}', 'Status: Included'),
                ('/research', 'New research'),
                (f'/research/{ENTRY}', '<th scope="col">Evidence</th>'),
                ('/backtesting', 'Baseline backtest'),
                (f'/backtesting/{BACKTEST_ENTRY}', '<h2>Baseline backtest</h2>'),
            ):
                with self.subTest(route=route):
                    response = client.get(route, headers=credentials)
                    self.assertEqual(response.status_code, 200)
                    self.assertIn(expected, response.get_data(as_text=True))
            entry = client.get(f'/research/{ENTRY}', headers=credentials).get_data(as_text=True)
            self.assertIn('Hypothesis &lt;script&gt;', entry)
            self.assertNotIn('javascript:', entry)
            self.assertEqual(state['research'][1]['title'], 'New research')
            self.assertEqual(client.get('/research').status_code, 401)
            self.assertEqual(client.get('/backtesting').status_code, 401)
            self.assertEqual(client.get('/backtesting/missing', headers=credentials).status_code, 404)
            self.assertEqual(client.get(f'/research/{TRADE}', headers=credentials).status_code, 404)
            with patch('app.threading.Thread') as thread:
                result = client.post('/sync', headers=credentials, data={'tab': 'research'})
                self.assertTrue(result.location.endswith('/research'))
                result = client.post('/sync', headers=credentials, data={'tab': 'backtesting'})
                self.assertTrue(result.location.endswith('/backtesting'))
                self.assertEqual(thread.return_value.start.call_count, 2)


MNQ_TRADE = '89abcd01-1234-1234-1234-123456789abc'
MNQ_TITLE = 'Dec 11, 2026 | NY MNQ long: range breakout and delta sell-zone retest (Breakeven)'
MNQ_LINES = [
    'QuantJournal Statistical Data', 'Trade date: 2026-12-11',
    'Entry time (ET): 10:27', 'Session: New York', 'Direction: Long',
    'Entry price: 26200.75', 'Original stop-loss price: 26146.50',
    'Original take-profit price: 26309.00', 'Executed exit price: 26200.75',
    'Initial risk in points: 54.25', 'Initial risk in dollars: $108.50',
    'Original target R: 2.00R', 'Realized R (+/-): 0.00R',
    'Realized dollar amount (+/-): $0.00', 'Outcome: Breakeven',
]


class InstrumentSyncTests(TestCase):
    def test_exact_mnq_entry_and_explicit_future_instrument(self):
        from app import parse, validate

        fields = parse(MNQ_LINES)
        trade = validate(fields, MNQ_TITLE)
        self.assertEqual((trade['instrument'], trade['risk_usd'], trade['r'], trade['pnl']),
                         ('MNQ', 108.50, 0, 0))
        fields = parse([*MNQ_LINES, 'Instrument: MNQ'])
        fields.update({'Executed exit price': '26225.75', 'Realized R (+/-)': '+0.46R',
                       'Realized dollar amount (+/-)': '+$50.00', 'Outcome': 'Win'})
        self.assertEqual(validate(fields, 'NY long')['pnl'], 50)
        with self.assertRaisesRegex(ValueError, 'conflicts'):
            validate(fields, 'NY MES long')
        with self.assertRaisesRegex(ValueError, 'Ambiguous instrument'):
            validate(parse(MNQ_LINES), 'NY MES or MNQ long')
        for unknown in ('NQ', 'ES'):
            with self.subTest(instrument=unknown), self.assertRaisesRegex(ValueError, 'Unsupported instrument'):
                validate(parse(MNQ_LINES), f'NY {unknown} long')
        fields['Initial risk in dollars'] = '$271.25'
        with self.assertRaisesRegex(ValueError, r'MNQ initial risk should be .108.50'):
            validate(fields, 'NY MNQ long')

    def test_sync_publishes_and_counts_mnq_with_mes_performance(self):
        from app import parse, sync_journals, validate

        class MixedNotion(ReadOnlyNotion):
            def __init__(self):
                super().__init__()
                self.writes = {}

            def pages(self, parent):
                existing = super().pages(parent)
                return existing + [(MNQ_TRADE, MNQ_TITLE)] if parent == SOURCE else existing

            def lines(self, id):
                return iter(MNQ_LINES) if id == MNQ_TRADE else super().lines(id)

            def report(self, dest, trade, existing, seq):
                self.writes[trade['id']] = dict(trade)
                return f'https://www.notion.so/{trade["id"].replace("-", "")}'

            def write_summary(self, parent, summaries, body):
                self.summary_body = body

        n = MixedNotion()
        credentials = {'Authorization': 'Basic ' + b64encode(b'quantjournal:local').decode()}
        with patch.dict(state), patch.dict(os.environ, {'APP_PASSWORD': 'local'}):
            sync_journals(n, SOURCE, STATISTICS)
            mes = validate(parse(n.lines(TRADE)))
            self.assertEqual({k: n.writes[TRADE][k] for k in mes}, mes)
            self.assertNotIn('instrument', n.writes[TRADE])
            self.assertEqual(n.writes[MNQ_TRADE]['instrument'], 'MNQ')
            self.assertEqual(n.writes[MNQ_TRADE]['risk_usd'], 108.50)
            self.assertEqual(state['skipped'], [])
            self.assertIn('MES and MNQ · normalized one-contract gross results', n.summary_body)
            self.assertIn('Trades: 2 · Wins: 1 · Losses: 0 · Breakevens: 1', n.summary_body)
            client = app.test_client()
            for path, expected in (('/trades', 'NY MNQ long'),
                                   (f'/trade/{MNQ_TRADE}', '$108.50'),
                                   ('/', 'Total trades'),
                                   ('/', '1 / 0 / 1')):
                response = client.get(path, headers=credentials)
                self.assertEqual(response.status_code, 200)
                self.assertIn(expected, response.get_data(as_text=True))
