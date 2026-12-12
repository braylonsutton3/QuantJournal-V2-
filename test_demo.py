"""Public presentation must stay isolated from private sync state, even after sign-in."""
import html
import json
import os
import re
from unittest import TestCase
from unittest.mock import patch

from app import app, state
from test_v11 import ReadOnlyNotion, SOURCE, STATISTICS, RESEARCH, BACKTESTING, TRADE


class DemoTests(TestCase):
    def setUp(self):
        self.client = app.test_client()
        self.auth = ('quantjournal', 'local-fixture')
        for ctx in (
            patch.dict(os.environ, {'APP_PASSWORD': self.auth[1]}, clear=True),
            patch.dict(state),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_browser_entry_and_private_challenge(self):
        browser = {'Accept': 'text/html,application/xhtml+xml'}
        first = self.client.get('/', headers=browser)
        self.assertEqual(first.status_code, 302)
        self.assertEqual(first.location, '/demo/')
        self.assertIn('no-store', first.headers['Cache-Control'])
        challenge = self.client.get('/journal', headers=browser)
        self.assertEqual(challenge.status_code, 401)
        self.assertIn('Basic', challenge.headers['WWW-Authenticate'])
        self.assertEqual(self.client.get('/journal', auth=('quantjournal', 'wrong')).status_code, 401)
        for path in ('/journal', '/'):
            page = self.client.get(path, headers=browser, auth=self.auth)
            self.assertEqual(page.status_code, 200)
            self.assertIn(b'Sync Notion', page.data)
            self.assertNotIn(b'Sample data only', page.data)

    def test_all_public_pages_are_isolated(self):
        # A live read or a fallback to state must fail this test.
        state.update(trades=[{'title':'private-marker'}], error='private-marker',
                     research_error='private-marker', running=True,
                     reports=[{'title':'private-marker'}])
        routes = ['/', '/trades', '/trades?page=2', '/statistics', '/research', '/backtesting',
                  '/?period=month&date=2026-12-12', '/?period=week&date=2026-11-30']
        for section in ('trade', 'statistics'):
            routes.extend(f'/{section}/sample-{i:02d}' for i in range(1,31))
        for section, count in [('research',4),('backtesting',3)]:
            routes.extend(f'/{section}/sample-{i:03d}' for i in range(1,count+1))
        with patch('app.Notion', side_effect=AssertionError('Unexpected live connection')), \
             patch('app.sync', side_effect=AssertionError('Unexpected live sync')):
            for route in routes:
                with self.subTest(route=route):
                    response = self.client.get('/demo'+route)
                    self.assertEqual(response.status_code, 200)
                    source = response.get_data(as_text=True)
                    self.assertEqual(self.client.get('/demo'+route, auth=self.auth).data, response.data)
                    self.assertIn('Sample data only', source)
                    self.assertIn('href="/journal"', source)
                    for marker in ('private-marker', 'notion.so', 'Sync Notion', '<form', '/sync',
                                   'local-fixture', 'NOTION_API_KEY', 'APP_PASSWORD'):
                        self.assertNotIn(marker, source)
                    for url in re.findall(r'(?:href|src)="([^"]+)"', source):
                        self.assertTrue(url.startswith(('/demo/', '/static/', '#')) or url == '/journal', url)

    def test_approved_sample_curve_and_report(self):
        page = self.client.get('/demo/').text
        points = json.loads(html.unescape(re.search('data-points="([^"]+)"',page)[1]))
        self.assertEqual(len(points),30)
        self.assertEqual(points[-1][2:4], [9.5,464])
        self.assertEqual(len({row[4] for row in points}),30)
        self.assertTrue(all(p[4].startswith('/demo/trade/sample-') for p in points))
        stats = self.client.get('/demo/statistics').text
        for metric in ('+9.50R','40.00%', '2.06', '+0.32R', '2.00R'):
            self.assertIn(metric,page)
            self.assertIn(metric,stats)
        self.assertIn('/demo/trades?page=2',self.client.get('/demo/trades').text)
        self.assertIn('/demo/statistics/sample-01',self.client.get('/demo/trade/sample-01').text)
        self.assertIn('Data requirements',self.client.get('/demo/backtesting/sample-001').text)

    def test_demo_cannot_resolve_live_entries_or_publish(self):
        with patch('app.Notion') as client, patch('app.threading.Thread') as thread:
            for section in ('trade','statistics','research','backtesting'):
                path = '/'+section+'/'+TRADE
                self.assertEqual(self.client.get('/demo'+path, auth=self.auth).status_code,404)
                self.assertEqual(self.client.get(path).status_code,401)
            self.assertEqual(self.client.post('/demo/sync', auth=self.auth).status_code,404)
            self.assertEqual(self.client.post('/demo/').status_code,405)
            self.assertEqual(self.client.post('/sync').status_code,401)
            self.assertEqual(self.client.get('/sync-status').status_code,401)
            client.assert_not_called()
            thread.assert_not_called()

    def test_demo_survives_missing_credentials(self):
        os.environ.clear()
        self.assertEqual(self.client.get('/demo/').status_code,200)
        self.assertEqual(self.client.get('/journal').status_code,503)

    def test_authenticated_snapshot_never_crosses_over(self):
        from app import sync
        with patch.dict(os.environ, {
            'TRADING_JOURNAL_ID':SOURCE,'STATISTICS_JOURNAL_ID':STATISTICS,
            'RESEARCH_JOURNAL_ID':RESEARCH,'BACKTESTING_JOURNAL_ID':BACKTESTING,
        }), patch('app.Notion',return_value=ReadOnlyNotion()):
            sync()
            private = self.client.get('/journal',auth=self.auth).text
            public = self.client.get('/demo/',auth=self.auth).text
            self.assertIn('/trade/'+TRADE,private)
            self.assertNotIn(TRADE,public)
            self.assertNotIn('/demo/',private)
            self.assertIn('+$20.00',private)
            self.assertIn('+$464.00',public)
            self.assertNotIn('+$464.00',private)
            self.assertEqual(self.client.get('/trades',auth=self.auth).status_code,200)
            self.assertEqual(self.client.get('/statistics',auth=self.auth).status_code,200)

    def test_manual_sync_with_redacted_browser_origin(self):
        with patch.dict(state, running=True):
            for site, status in [('same-origin',302), ('cross-site',403), ('same-site',403)]:
                response = self.client.post('/sync', auth=self.auth,
                                            headers={'Origin':'null','Sec-Fetch-Site':site})
                self.assertEqual(response.status_code, status)
            self.assertEqual(self.client.post('/sync',auth=self.auth,
                                               headers={'Origin':'null'}).status_code,403)
