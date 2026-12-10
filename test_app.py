import os
os.environ['ENABLE_SYNC']='0'
import unittest
from app import validate,FIELDS,metrics,parse
class Tests(unittest.TestCase):
 def setUp(self): self.f=dict(zip(FIELDS,['2026-12-09','18:18','Asia','Long','7287','7278.50','7303.50','7291','8.5','42.50','1.94R','+0.47R','+$20','Win']))
 def test_valid(self): self.assertAlmostEqual(validate(self.f)['r'],4/8.5)
 def test_missing(self):
  self.f['Entry price']=''
  with self.assertRaises(ValueError): validate(self.f)
 def test_wrong(self):
  self.f['Realized dollar amount (+/-)']='21'
  with self.assertRaises(ValueError): validate(self.f)
 def test_short(self):
  self.f.update({'Direction':'Short','Entry price':'100','Original stop-loss price':'102','Original take-profit price':'96','Executed exit price':'102','Initial risk in points':'2','Initial risk in dollars':'10','Original target R':'2','Realized R (+/-)':'-1','Realized dollar amount (+/-)':'-10','Outcome':'Loss'}); self.assertEqual(validate(self.f)['r'],-1)
 def test_parse(self): self.assertEqual(parse(['QuantJournal Statistical Data']+[k+': '+v for k,v in self.f.items()]),self.f)
 def test_metrics(self): self.assertEqual(metrics([{'r':2,'pnl':10},{'r':-1,'pnl':-5}])['drawdown'],1)

class RegressionTests(unittest.TestCase):
    def test_multiline_and_strict_values(self):
        sample = Tests()
        sample.setUp()
        block = '\n'.join(['QuantJournal Statistical Data',
                           *(f'{key}: {value}' for key, value in sample.f.items())])
        self.assertEqual(parse([block]), sample.f)
        for key, value in [('Trade date', '20261209'), ('Entry time (ET)', '8:18'),
                           ('Initial risk in dollars', '4,2.50')]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate(dict(sample.f, **{key: value}))

    def test_report_lifecycle_reconciles_interrupted_write(self):
        from app import Notion, sync_journals, state
        from unittest.mock import patch

        class MemoryNotion(Notion):
            source = '12345678-1234-1234-1234-123456789abc'
            report_id = '23456789-1234-1234-1234-123456789abc'

            def __init__(self):
                self.entries = {}
                self.fields = {}
                self.interrupt = True

            def write_summary(self, parent, summary_pages, body):
                self.summary = body

            def pages(self, parent):
                if parent == 'source':
                    return [(self.source, 'MES trade')]
                return [('baseline', '001'), *[(key, val[0]) for key, val in self.entries.items()]]

            def lines(self, page):
                return ['QuantJournal Statistical Data',
                        *(f'{key}: {value}' for key, value in self.fields.items())]

            def blocks(self, page):
                if page in self.entries:
                    return [{'id': page, 'type': 'paragraph', 'paragraph': {'rich_text': [
                        {'plain_text': self.entries[page][1]}]}}]
                return []

            def call(self, method, path, json):
                if method == 'POST':
                    if self.report_id in self.entries:
                        raise AssertionError('Attempted duplicate creation')
                    title = json['properties']['title']['title'][0]['text']['content']
                    payload = json['children'][0]['paragraph']
                    self.entries[self.report_id] = (title, payload['rich_text'][0]['text']['content'])
                    if self.interrupt:
                        self.interrupt = False
                        raise RuntimeError('Response lost')
                    return {'id': self.report_id}
                page = path.split('/')[1]
                title, _ = self.entries[page]
                self.entries[page] = (title, json['paragraph']['rich_text'][0]['text']['content'])

        notion = MemoryNotion()
        sample = Tests()
        sample.setUp()
        with patch.dict(state):
            sync_journals(notion, 'source', 'destination')
            self.assertEqual(len(state['skipped']), 1)
            notion.fields = sample.f
            with self.assertRaisesRegex(RuntimeError, 'Response lost'):
                sync_journals(notion, 'source', 'destination')
            sync_journals(notion, 'source', 'destination')
            title, body = notion.entries[notion.report_id]
            self.assertTrue(title.startswith('002 — '))
            self.assertIn('Status: Included', body)
            self.assertEqual(len(state['trades']), 1)
            self.assertIn('Trades: 1', notion.summary)
            self.assertIn('$+20.00', notion.summary)
            notion.fields['Outcome'] = ''
            sync_journals(notion, 'source', 'destination')
            self.assertEqual(state['trades'], [])
            self.assertIn('Status: Excluded', notion.entries[notion.report_id][1])
            notion.fields['Outcome'] = 'Win'
            sync_journals(notion, 'source', 'destination')
            self.assertEqual(len(notion.entries), 1)
            self.assertIn('Status: Included', notion.entries[notion.report_id][1])

    def test_dashboard_and_sync_authorization(self):
        from base64 import b64encode
        from unittest.mock import patch
        from app import app
        client = app.test_client()
        encoded = b64encode(b'quantjournal:test-password').decode()
        headers = {'Authorization': 'Basic ' + encoded}
        with patch.dict(os.environ, APP_PASSWORD='test-password'):
            self.assertEqual(client.get('/health').status_code, 200)
            self.assertEqual(client.get('/').status_code, 401)
            self.assertEqual(client.post('/sync').status_code, 401)
            response = client.get('/', headers=headers)
            self.assertEqual(response.status_code, 200)
            self.assertIn(b'Cumulative R', response.data)
            self.assertEqual(client.get('/trade/unknown', headers=headers).status_code, 404)
            with patch('app.threading.Thread') as thread:
                self.assertEqual(client.post('/sync', headers=headers).status_code, 302)
                thread.return_value.start.assert_called_once()

    def test_summary_periods_and_idempotent_write(self):
        from datetime import date
        from unittest.mock import Mock
        from app import Notion, performance_periods, summary_text
        trades = [
            {'date': '2026-12-31', 'r': 2, 'pnl': 20},
            {'date': '2027-01-03', 'r': -1, 'pnl': -5},
            {'date': '2027-01-04', 'r': 0, 'pnl': 0},
        ]
        sunday = date(2027, 1, 3)
        # Dashboard periods receive only trades already journaled as of the snapshot.
        all_time, week, month = performance_periods(trades[:2], sunday)
        self.assertEqual((all_time['count'], week['count'], month['count']), (2, 2, 1))
        self.assertEqual((week['total'], month['pnl'], week['drawdown']), (1, -5, 1))
        body = summary_text(trades[:2], [], sunday)
        self.assertIn('2026-W53', body)
        notion = object.__new__(Notion)
        notion.call = Mock()
        notion.write_summary('destination', [], body)
        self.assertEqual(notion.call.call_args.args, ('POST', 'pages'))
        notion.call.reset_mock()
        notion.write_summary('destination', [('page', 'block', body)], body)
        notion.call.assert_not_called()
        notion.write_summary('destination', [('page', 'block', body)], body + '\nUpdated')
        self.assertEqual(notion.call.call_args.args, ('PATCH', 'blocks/block'))


    def test_gunicorn_starts_poller_only_after_worker_initialization(self):
        import runpy
        from unittest.mock import patch

        configuration = runpy.run_path('gunicorn.conf.py')
        with patch.dict(os.environ, {
            'ENABLE_SYNC': '1',
            'NOTION_API_KEY': 'test',
            'TRADING_JOURNAL_ID': 'source',
            'STATISTICS_JOURNAL_ID': 'destination',
        }), patch('app.threading.Thread') as thread:
            thread.assert_not_called()
            configuration['post_worker_init'](None)
            thread.return_value.start.assert_called_once()


if __name__ == "__main__":
    unittest.main()
