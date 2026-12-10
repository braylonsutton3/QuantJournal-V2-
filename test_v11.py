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
TRADE = '45678901-1234-1234-1234-123456789abc'
REPORT = '56789012-1234-1234-1234-123456789abc'
SUMMARY = '67890123-1234-1234-1234-123456789abc'
ENTRY = '78901234-1234-1234-1234-123456789abc'


def text(value, **options):
    return {'plain_text': value, **options}


def block(id, kind, data, children=False):
    return {'id': id, 'type': kind, kind: data, 'has_children': children}


class ReadOnlyNotion(Notion):
    def __init__(self):
        self.research = [(ENTRY, '001')]

    def pages(self, parent):
        return {
            SOURCE: [(TRADE, 'Dec 9, 2026 | Asia MES long')],
            STATISTICS: [(REPORT, f'001 — Asia MES long [QJ:{TRADE}]'),
                         (SUMMARY, 'QuantJournal Performance [QJ:SUMMARY]')],
            RESEARCH: self.research,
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

    def test_separate_deployment_reads_all_three_journals(self):
        notion = ReadOnlyNotion()
        credentials = {'Authorization': 'Basic ' + b64encode(b'quantjournal:local').decode()}
        variables = {'TRADING_JOURNAL_ID': SOURCE, 'STATISTICS_JOURNAL_ID': STATISTICS,
                     'RESEARCH_JOURNAL_ID': RESEARCH, 'APP_PASSWORD': 'local',
                     'PUBLISH_STATISTICS': '0'}
        with patch.dict(state), patch.dict(os.environ, variables), patch('app.Notion', return_value=notion):
            sync()
            self.assertIsNone(state['error'])
            self.assertIsNone(state['research_error'])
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
            self.assertEqual(client.get(f'/research/{TRADE}', headers=credentials).status_code, 404)
            with patch('app.threading.Thread') as thread:
                result = client.post('/sync', headers=credentials, data={'tab': 'research'})
                self.assertTrue(result.location.endswith('/research'))
                thread.return_value.start.assert_called_once()
