import fcntl
import logging
import math
import os
import re
import secrets
import tempfile
import threading
import time
from uuid import UUID
from datetime import datetime, date
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo
import requests
from flask import Flask, request, render_template, abort, redirect, url_for
from functools import wraps

from demo import make_demo
from journal_views import (clean_title, notion_url, page_blocks, period_calendar,
                           research_directory, rich_reference, summary_sections)

app=Flask(__name__)
app.logger.setLevel(logging.INFO)
FIELDS=['Trade date','Entry time (ET)','Session','Direction','Entry price','Original stop-loss price','Original take-profit price','Executed exit price','Initial risk in points','Initial risk in dollars','Original target R','Realized R (+/-)','Realized dollar amount (+/-)','Outcome']
POINT_VALUES = {'MES': Decimal('5'), 'MNQ': Decimal('2')}
TITLE_CONTRACT = re.compile(
    r'(?<![A-Z0-9])(MES|MNQ|ES|NQ|YM|MYM|RTY|M2K)(?:1!|[HMUZ]\d{1,4})?(?![A-Z0-9])',
    re.I,
)
SUMMARY_TITLE = 'QuantJournal Performance [QJ:SUMMARY]'
SUMMARY_MARKER = 'QuantJournal aggregate performance'
ET=ZoneInfo('America/New_York')
lock=threading.Lock(); state={'trades':[], 'skipped':[], 'last':None,'error':None,'running':False,
       'reports': [], 'summary': None, 'research': [], 'research_error': None, 'backtesting': [], 'backtesting_error': None, 'source_titles': {}}

def number(value):
    value = value.strip().replace('−', '-').replace('–', '-').replace(r'\$', '$')
    match = re.fullmatch(
        r'([+-]?)(\$?)(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?([Rr]?)', value
    )
    if not match or (match[2] and match[5]):
        raise ValueError('Invalid numeric format')
    return Decimal(match[1] + match[3].replace(',', '') + (match[4] or ''))


def resolve_instrument(fields, title=''):
    explicit = fields.get('Instrument', '').strip().upper()
    symbols = {match.group(1).upper() for match in TITLE_CONTRACT.finditer(title)}
    if explicit:
        if explicit not in POINT_VALUES:
            raise ValueError(f'Unsupported instrument: {explicit}')
        if len(symbols) == 1 and explicit not in symbols:
            raise ValueError('Instrument conflicts with trade title')
        return explicit
    if len(symbols) > 1:
        raise ValueError('Ambiguous instrument in trade title; add Instrument')
    instrument = next(iter(symbols), 'MES')
    if instrument not in POINT_VALUES:
        raise ValueError(f'Unsupported instrument: {instrument}')
    return instrument


def validate(fields, title=''):
    missing=[f for f in FIELDS if not fields.get(f,'').strip()]
    if missing: raise ValueError('Missing: '+', '.join(missing))
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', fields[FIELDS[0]]):
        raise ValueError('Trade date must use YYYY-MM-DD')
    if not re.fullmatch(r'\d{2}:\d{2}', fields[FIELDS[1]]):
        raise ValueError('Entry time must use HH:MM')
    d=date.fromisoformat(fields[FIELDS[0]]); t=datetime.strptime(fields[FIELDS[1]],'%H:%M').time()
    instrument = resolve_instrument(fields, title)
    point_value = POINT_VALUES[instrument]
    direction=fields['Direction'].lower(); sign={'long':1,'short':-1}.get(direction)
    if sign is None: raise ValueError('Invalid direction')
    e,s,p,x,r,rd,tr,rr,pnl=map(lambda f:number(fields[f]),FIELDS[4:13])
    if any(v<=0 or v%Decimal('.25') for v in (e,s,p,x)): raise ValueError(f'Invalid {instrument} tick price')
    risk=(e-s)*sign; target=(p-e)*sign; gain=(x-e)*sign
    if risk<=0 or target<=0: raise ValueError('Stop or target on wrong side')
    realized=gain/risk; planned=target/risk; dollars=gain*point_value
    risk_dollars = risk * point_value
    if r != risk:
        raise ValueError(f'Arithmetic discrepancy: initial risk should be {risk:.2f} points')
    if rd != risk_dollars:
        raise ValueError(f'Arithmetic discrepancy: {instrument} initial risk should be ${risk_dollars:.2f} per contract')
    if pnl != dollars:
        raise ValueError(f'Arithmetic discrepancy: {instrument} realized dollars should be ${dollars:.2f}')
    if abs(tr-planned)>Decimal('.011') or abs(rr-realized)>Decimal('.011'):
        raise ValueError('Arithmetic discrepancy: reported R does not match the trade prices')
    outcome='Win' if gain>0 else 'Loss' if gain<0 else 'Breakeven'
    if fields['Outcome'].lower()!=outcome.lower(): raise ValueError('Outcome discrepancy')
    trade = dict(date=str(d),time=t.strftime('%H:%M'),session=fields['Session'],direction=direction.title(),entry=float(e),stop=float(s),target=float(p),exit=float(x),risk=float(risk),risk_usd=float(risk_dollars),target_r=float(planned),r=float(realized),pnl=float(dollars),outcome=outcome)
    # Keep existing MES reports byte-for-byte compatible.
    if instrument != 'MES':
        trade['instrument'] = instrument
    return trade


def report_body(trade):
    """Use identical text for the Notion write and the current snapshot."""
    lines = [f'Source ID: {trade["id"]}', f'Source: {trade["url"]}', 'Status: Included']
    lines += [f'{k}: {v}' for k, v in trade.items()
              if k not in ('id', 'title', 'url', 'report_url')]
    return '\n'.join(lines)


def excluded_body(source, reason):
    return f'Source ID: {source}\nStatus: Excluded — {reason}'


class Notion:
    def __init__(self):
        self.session=requests.Session(); self.session.headers.update({'Authorization':'Bearer '+os.environ['NOTION_API_KEY'],'Notion-Version':'2022-06-28','Content-Type':'application/json'})
    def call(self,method,path,**kwargs):
        for i in range(6):
            time.sleep(.36)
            r=self.session.request(method,'https://api.notion.com/v1/'+path,timeout=30,**kwargs)
            if r.status_code == 429:
                try:
                    delay = float(r.headers.get('Retry-After', '2'))
                except ValueError as exc:
                    raise RuntimeError('Invalid rate limit response') from exc
                if not 0 <= delay <= 60:
                    raise RuntimeError('Notion rate limit')
                time.sleep(delay)
                continue
            if not r.ok:
                raise RuntimeError(f'Notion HTTP {r.status_code}')
            try:
                return r.json()
            except ValueError as exc:
                # A transport failure must never be treated as a bad trade.
                raise RuntimeError('Invalid response from Notion') from exc
        raise RuntimeError('Notion rate limit')
    def blocks(self,id):
        cursor = None
        seen = set()
        while True:
            params = {'page_size': 100}
            if cursor:
                params['start_cursor'] = cursor
            data = self.call('GET', f'blocks/{id}/children', params=params)
            if (not isinstance(data, dict) or not isinstance(data.get('results'), list)
                    or not isinstance(data.get('has_more'), bool)):
                raise RuntimeError('Incomplete Notion page')
            yield from data['results']
            if not data['has_more']:
                break
            cursor = data.get('next_cursor')
            if not isinstance(cursor, str) or not cursor or cursor in seen:
                raise RuntimeError('Invalid Notion pagination')
            seen.add(cursor)

    def pages(self,id):
        for b in self.blocks(id):
            if b['type']=='child_page': yield b['id'],b['child_page']['title']
    def lines(self,id):
        for b in self.blocks(id):
            typ=b['type']; data=b[typ]
            if 'rich_text' in data:
                yield from ''.join(x.get('plain_text', '') for x in data['rich_text']).splitlines()
            if b.get('has_children') and typ not in ('child_page','child_database'): yield from self.lines(b['id'])
    @staticmethod
    def rich_text(value):
        return [{'type': 'text', 'text': {'content': value[i:i+1800]}}
                for i in range(0, len(value), 1800)]

    def report(self, parent, trade, existing, seq):
        title = f'{seq:03d} — {trade["title"][:1800]} [QJ:{trade["id"]}]'
        body = report_body(trade)
        paragraph = {'rich_text': self.rich_text(body)}
        if existing:
            pid, block, old = existing
            if old != body:
                self.write_report_block(pid, block, paragraph)
        else:
            result = self.call('POST', 'pages', json={
                'parent': {'page_id': parent},
                'properties': {'title': {'type': 'title', 'title': self.rich_text(title)}},
                'children': [{'type': 'paragraph', 'paragraph': paragraph}],
            })
            pid = result['id']
        return 'https://www.notion.so/' + pid.replace('-', '')

    def write_report_block(self, page, block, paragraph):
        if block:
            self.call('PATCH', 'blocks/' + block, json={'paragraph': paragraph})
        else:
            self.call('PATCH', f'blocks/{page}/children', json={
                'children': [{'type': 'paragraph', 'paragraph': paragraph}],
            })

    def write_summary(self, parent, summary_pages, body):
        paragraph = {'rich_text': self.rich_text(body)}
        if not summary_pages:
            result = self.call('POST', 'pages', json={
                'parent': {'page_id': parent},
                'properties': {'title': {'type': 'title', 'title': self.rich_text(SUMMARY_TITLE)}},
                'children': [{'type': 'paragraph', 'paragraph': paragraph}],
            })
            return result.get('id')
        for index, (page_id, block_id, previous) in enumerate(summary_pages):
            if index == 0:
                content = body
            else:
                content = (f'{SUMMARY_MARKER}\nSuperseded by '
                           f'https://www.notion.so/{summary_pages[0][0].replace("-", "")}')
            if previous != content:
                self.write_report_block(page_id, block_id, {'rich_text': self.rich_text(content)})

    def exclude_report(self, source, existing, reason):
        pid, block, old = existing
        body = excluded_body(source, reason)
        if old != body:
            self.write_report_block(pid, block, {'rich_text': self.rich_text(body)})



def parse(lines):
    fields = {}
    active = False
    for raw in lines:
        for line in raw.splitlines():
            line = line.strip()
            if line == 'QuantJournal Statistical Data':
                if active:
                    raise ValueError('Duplicate statistical section')
                active = True
                continue
            if active:
                field, separator, value = line.partition(':')
                if separator and (field in FIELDS or field == 'Instrument'):
                    if field in fields:
                        raise ValueError('Duplicate field: ' + field)
                    fields[field] = value.strip()
    return fields


def sync(started=None):
    if not lock.acquire(False):
        if started is not None:
            started.set()
        app.logger.info('Notion sync already running')
        return
    state['running'] = True
    if started is not None:
        started.set()
    try:
        source = str(UUID(os.environ['TRADING_JOURNAL_ID']))
        dest = str(UUID(os.environ['STATISTICS_JOURNAL_ID']))
        if source == dest:
            raise ValueError('Source and destination must differ')
        publish = os.environ.get('PUBLISH_STATISTICS') == '1'
        if publish:
            for field in ('RESEARCH_JOURNAL_ID', 'BACKTESTING_JOURNAL_ID'):
                raw = os.environ.get(field)
                if not raw:
                    continue
                try:
                    parent = str(UUID(raw))
                except ValueError:
                    # Optional journal validation is reported by its own sync.
                    continue
                if parent == dest:
                    raise ValueError('Statistics cannot overwrite a read-only journal')
        path = os.path.join(tempfile.gettempdir(), f'quantjournal-{dest}.lock')
        with open(path, 'a') as sync_lock:
            try:
                fcntl.flock(sync_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                app.logger.info('Notion sync already running in another worker')
                return
            app.logger.info('Notion sync started')
            notion = Notion()
            # Only the designated publisher may update Statistics.
            sync_journals(notion, source, dest, publish=publish)
            sync_research(notion, source, dest)
            sync_backtesting(notion, source, dest)
            app.logger.info('Journal refresh finished: statistics=%s research=%s backtesting=%s',
                            'present' if state['summary'] else 'pending',
                            'unavailable' if state['research_error'] else 'ready',
                            'unavailable' if state['backtesting_error'] else 'ready')
    except Exception as exc:
        app.logger.warning('Notion sync failed (%s)', type(exc).__name__)
        state['error'] = 'Unable to refresh the journals. Check the Notion connection and retry.'
    finally:
        state['running'] = False
        lock.release()


def sync_journals(n, source, dest, *, publish=True):
    trades = []
    skipped = []
    source_titles = {}
    excluded = {}
    for pid, title in n.pages(source):
        if pid in source_titles:
            continue
        source_titles[pid] = title
        try:
            if re.search(r'\b(missed|observation)\b', title, re.I):
                raise ValueError('Non-executed observation')
            try:
                lines = list(n.lines(pid))
            except ValueError as exc:
                raise RuntimeError('Trade source read failed') from exc
            fields = parse(lines)
            if not fields:
                raise ValueError('No statistical section')
            trade = validate(fields, title)
            trade.update(id=pid, title=title, url='https://www.notion.so/' + pid.replace('-', ''))
            trades.append(trade)
        except (ValueError, InvalidOperation) as exc:
            reason = str(exc)
            skipped.append({'title': title, 'reason': reason})
            excluded[pid] = reason

    trades.sort(key=lambda trade: (trade['date'], trade['time'], trade['id']))
    existing = {}
    max_seq = 0
    duplicates = []
    summaries = []
    reports = []
    for pid, title in sorted(n.pages(dest), key=lambda page: page[0]):
        if title == SUMMARY_TITLE:
            summary = (pid, None, None)
            for block in n.blocks(pid):
                if block['type'] != 'paragraph':
                    continue
                body = ''.join(x.get('plain_text', '') for x in block['paragraph']['rich_text'])
                if body.split('\n', 1)[0] == SUMMARY_MARKER:
                    summary = (pid, block['id'], body)
                    break
            summaries.append(summary)
            continue
        sequence = re.match(r'(\d+)(?: — |$)', title)
        if sequence:
            max_seq = max(max_seq, int(sequence[1]))
        title_marker = re.search(r' \[QJ:([0-9a-f-]{36})\]$', title)
        source_id = title_marker[1] if title_marker else None
        report = (pid, None, None)
        for block in n.blocks(pid):
            if block['type'] != 'paragraph':
                continue
            body = ''.join(x.get('plain_text', '') for x in block['paragraph']['rich_text'])
            marker = re.match(r'Source ID: ([0-9a-f-]{36})(?:\n|$)', body)
            if marker and (source_id is None or marker[1] == source_id):
                source_id = marker[1]
                report = (pid, block['id'], body)
                break
            if source_id and body.startswith(('Source ID:', 'Status:')):
                report = (pid, block['id'], body)
        if sequence and source_id:
            reports.append({'id': pid, 'number': int(sequence[1]), 'title': clean_title(title),
                            'url': notion_url(pid), 'content': report[2]})
        if source_id:
            if source_id in existing:
                duplicates.append((source_id, report))
            else:
                existing[source_id] = report

    now = datetime.now(ET)
    if publish:
        by_id = {report['id']: report for report in reports}

        def exclude(source_id, report, reason):
            n.exclude_report(source_id, report, reason)
            if report[0] in by_id:
                by_id[report[0]]['content'] = excluded_body(source_id, reason)

        for source_id, report in duplicates:
            exclude(source_id, report, 'Duplicate of another QuantJournal report')
        for source_id, report in existing.items():
            if source_id not in source_titles:
                exclude(source_id, report, 'Source page no longer listed')
            elif source_id in excluded:
                exclude(source_id, report, excluded[source_id])
        for trade in trades:
            old = existing.get(trade['id'])
            if not old:
                max_seq += 1
            trade['report_url'] = n.report(dest, trade, old, max_seq)
            if old:
                if old[0] in by_id:
                    by_id[old[0]]['content'] = report_body(trade)
            else:
                report_id = str(UUID(trade['report_url'].rsplit('/', 1)[-1]))
                reports.append({
                    'id': report_id, 'number': max_seq,
                    'title': f'{max_seq:03d} — {trade["title"][:1800]}',
                    'url': notion_url(report_id), 'content': report_body(trade),
                })
        summary_content = summary_text(trades, skipped, now.date())
        created = n.write_summary(dest, summaries, summary_content)
        summary_id = summaries[0][0] if summaries else created
        summary = ({'url': notion_url(summary_id), 'content': summary_content}
                   if summary_id else None)
    else:
        for trade in trades:
            report = existing.get(trade['id'])
            trade['report_url'] = notion_url(report[0]) if report else None
        summary = ({'url': notion_url(summaries[0][0]), 'content': summaries[0][2]}
                   if summaries else None)
    state.update(trades=trades, skipped=skipped, last=now.isoformat(timespec='seconds'),
                 error=None, reports=sorted(reports, key=lambda report: report['number']),
                 summary=summary, source_titles=source_titles)
    app.logger.info('Notion sync complete: %d included, %d excluded', len(trades), len(skipped))


def sync_research(notion, source, dest):
    value = os.environ.get('RESEARCH_JOURNAL_ID')
    if not value:
        state['research_error'] = 'Research journal connection is awaiting setup.'
        return
    try:
        parent = str(UUID(value))
        if parent in (source, dest):
            raise ValueError('Research journal must be a separate page')
        directory = research_directory(notion, parent)
        state.update(research=directory, research_error=None)
    except (ValueError, RuntimeError, requests.RequestException) as exc:
        app.logger.warning('Research journal sync failed (%s)', type(exc).__name__)
        state['research_error'] = 'Research cannot be refreshed. Check the Notion connection.'


def sync_backtesting(notion, source, dest):
    value = os.environ.get('BACKTESTING_JOURNAL_ID')
    if not value:
        state['backtesting_error'] = 'Backtesting journal connection is awaiting setup.'
        return
    try:
        parent = str(UUID(value))
        research_parent = os.environ.get('RESEARCH_JOURNAL_ID')
        try:
            research_id = str(UUID(research_parent)) if research_parent else None
        except ValueError:
            research_id = None
        if parent in (source, dest, research_id):
            raise ValueError('Backtesting journal must be a separate page')
        directory = research_directory(notion, parent)
        state.update(backtesting=directory, backtesting_error=None)
    except (ValueError, RuntimeError, requests.RequestException) as exc:
        app.logger.warning('Backtesting journal sync failed (%s)', type(exc).__name__)
        state['backtesting_error'] = 'Backtesting cannot be refreshed. Check the Notion connection.'


def metrics(ts):
    rs=[t['r'] for t in ts]; wins=sum(r>0 for r in rs); losses=sum(r<0 for r in rs); gross=sum(r for r in rs if r>0); neg=-sum(r for r in rs if r<0); curve=[0]; peak=dd=0
    for r in rs:
        curve.append(curve[-1]+r); peak=max(peak,curve[-1]); dd=max(dd,peak-curve[-1])
    return dict(count=len(rs),wins=wins,losses=losses,be=len(rs)-wins-losses,winrate=100*wins/len(rs) if rs else 0,total=sum(rs),pnl=sum(t['pnl'] for t in ts),expectancy=sum(rs)/len(rs) if rs else 0,pf=f'{gross/neg:.2f}' if neg else ('∞' if gross else '—'),drawdown=dd,curve=curve)

def performance_periods(trades, today):
    week = [trade for trade in trades
            if date.fromisoformat(trade['date']).isocalendar()[:2] == today.isocalendar()[:2]]
    month = [trade for trade in trades if trade['date'][:7] == today.isoformat()[:7]]
    return metrics(trades), metrics(week), metrics(month)


def summary_text(trades, skipped, today):
    iso_year, iso_week, _ = today.isocalendar()
    labels = ('All time', f'ISO week {iso_year}-W{iso_week:02d} (ET)',
              f'Calendar month {today:%Y-%m} (ET)')
    lines = [SUMMARY_MARKER, 'MES and MNQ · normalized one-contract gross results',
             f'Excluded or incomplete entries: {len(skipped)}']
    for label, result in zip(labels, performance_periods(trades, today)):
        lines.extend([
            '',
            label,
            f'Trades: {result["count"]} · Wins: {result["wins"]} · Losses: {result["losses"]} · Breakevens: {result["be"]}',
            f'Win rate: {result["winrate"]:.2f}%',
            f'Cumulative R: {result["total"]:+.2f}R · Gross P&L: ${result["pnl"]:+.2f}',
            f'Expectancy: {result["expectancy"]:+.2f}R · Profit factor (R): {result["pf"]}',
            f'Maximum drawdown: {result["drawdown"]:.2f}R',
        ])
    return '\n'.join(lines)


def auth(fn):
    @wraps(fn)
    def wrapped(*a,**kw):
        password=os.environ.get('APP_PASSWORD',''); credentials=request.authorization
        if not password: return 'Journal temporarily unavailable.', 503
        if (not credentials or credentials.type != 'basic' or
                not secrets.compare_digest((credentials.username or '').encode(), b'quantjournal') or
                not secrets.compare_digest((credentials.password or '').encode(), password.encode())): return 'Authentication required',401,{'WWW-Authenticate':'Basic realm="QuantJournal"'}
        return fn(*a,**kw)
    return wrapped

@app.after_request
def response_headers(response):
    if request.endpoint != 'static':
        response.headers['Cache-Control'] = 'private, no-store'
    response.headers['Referrer-Policy'] = 'no-referrer'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['Content-Security-Policy'] = (
        "default-src 'self'; img-src 'self' https: http:; object-src 'none'; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    )
    return response


@app.get('/sync-status')
@auth
def sync_status():
    return {'running': state['running']}


@app.template_filter('sync_time')
def sync_time(value):
    stamp = datetime.fromisoformat(value).astimezone(ET)
    return f'{stamp:%b} {stamp.day}, {stamp:%H:%M} ET'


@app.get('/health')
def health(): return 'ok'
@app.template_filter('money')
def money(value):
    return f'{"+" if value > 0 else "−" if value < 0 else ""}${abs(value):,.2f}'


@app.template_filter('trade_title')
def trade_title(title):
    return re.sub(r'^\w{3} \d{1,2}, \d{4} \| ', '', title)


@app.template_filter('date_label')
def date_label(value):
    day = date.fromisoformat(value)
    return f'{day:%b} {day.day}, {day.year}'


app.jinja_env.globals['rich_reference'] = rich_reference


def chart_points(trades, curve):
    # Keep the exact engine order, including trades with identical timestamps.
    points = []
    gross = 0
    for trade, cumulative_r in zip(trades, curve[1:]):
        gross += trade['pnl']
        points.append([trade['date'], trade['time'], cumulative_r, gross,
                       url_for('.detail', id=trade['id']), f'{cumulative_r:+.2f}R', money(gross)])
    return points


@app.get('/')
def home():
    # Preserve direct authenticated access and the Basic challenge for API clients.
    if 'Authorization' not in request.headers and 'text/html' in request.accept_mimetypes:
        return redirect(url_for('demo.home'))
    return private_home()


@app.get('/journal')
@auth
def private_home():
    return render_overview(state.copy(), datetime.now(ET).date())


def render_overview(snapshot, today):
    trades = snapshot['trades']
    all_time, week, month = performance_periods(trades, today)
    period = period_calendar(trades, today, request.args.get('date'), request.args.get('period'))
    return render_template('index.html', state=snapshot, tab='home', all=all_time, week=week,
                           month=month, period=period, period_metrics=metrics(period['trades']),
                           today=today, chart=chart_points(trades, all_time['curve']))


@app.get('/trades')
@auth
def trade_directory():
    return render_ledger(state.copy())


def render_ledger(snapshot):
    directory = list(reversed(snapshot['trades']))
    pages = max(1, math.ceil(len(directory) / 20))
    page = min(pages, max(1, request.args.get('page', 1, type=int)))
    return render_template('trades.html', state=snapshot, tab='trade_directory',
                           trades=directory[(page-1)*20:page*20], page=page, pages=pages)


@app.get('/trade/<id>')
@auth
def detail(id):
    snapshot = state.copy()
    trade = next((t for t in snapshot['trades'] if t['id'] == id), None)
    if trade is None:
        abort(404)
    return render_template('trade.html', t=trade, state=snapshot, tab='trade_directory')


@app.get('/statistics')
@auth
def statistics():
    return render_statistics(state.copy())


def render_statistics(snapshot):
    notes, groups = summary_sections((snapshot['summary'] or {}).get('content'))
    return render_template('statistics.html', state=snapshot, tab='statistics', notes=notes, groups=groups)


@app.get('/statistics/<id>')
@auth
def statistics_detail(id):
    snapshot = state.copy()
    report = next((r for r in snapshot['reports'] if r['id'] == id), None)
    if report is None:
        abort(404)
    return render_template('report.html', state=snapshot, tab='statistics', report=report)


@app.get('/research')
@auth
def research():
    return render_template('research.html', state=state.copy(), tab='research')


@app.get('/research/<id>')
@auth
def research_detail(id):
    snapshot = state.copy()
    entry = next((r for r in snapshot['research'] if r['id'] == id), None)
    if entry is None:
        abort(404)
    try:
        blocks = page_blocks(Notion(), id)
    except (RuntimeError, requests.RequestException) as exc:
        app.logger.warning('Research page read failed (%s)', type(exc).__name__)
        return render_template('research_entry.html', state=snapshot, tab='research', entry=entry,
                               blocks=None), 503
    return render_template('research_entry.html', state=snapshot, tab='research', entry=entry, blocks=blocks)


@app.get('/backtesting')
@auth
def backtesting():
    return render_template('backtesting.html', state=state.copy(), tab='backtesting')


@app.get('/backtesting/<id>')
@auth
def backtesting_detail(id):
    snapshot = state.copy()
    entry = next((r for r in snapshot['backtesting'] if r['id'] == id), None)
    if entry is None:
        abort(404)
    try:
        blocks = page_blocks(Notion(), id)
    except (RuntimeError, requests.RequestException) as exc:
        app.logger.warning('Backtesting page read failed (%s)', type(exc).__name__)
        return render_template('backtesting_entry.html', state=snapshot, tab='backtesting',
                               entry=entry, blocks=None), 503
    return render_template('backtesting_entry.html', state=snapshot, tab='backtesting',
                           entry=entry, blocks=blocks)


@app.post('/sync')
@auth
def manual():
    if request.headers.get('Sec-Fetch-Site') not in (None, 'same-origin', 'none'):
        abort(403)
    # Older clients can supply Origin without Fetch Metadata.
    origin = request.headers.get('Origin')
    # With no-referrer a browser can redact the origin on a same-origin POST.
    redacted = origin == 'null' and request.headers.get('Sec-Fetch-Site') == 'same-origin'
    if origin and not redacted and origin not in ('https://' + request.host, 'http://' + request.host):
        abort(403)
    if not state['running']:
        started = threading.Event()
        threading.Thread(target=sync, args=(started,), daemon=True).start()
        # Wait for admission only, never for a Notion request.
        started.wait(timeout=0.2)
    tab = request.form.get('tab')
    if tab not in ('home', 'trade_directory', 'statistics', 'research', 'backtesting'):
        tab = 'home'
    return redirect(url_for(tab))


def loop():
    try:
        interval = max(60, int(os.environ.get('SYNC_SECONDS', '300')))
    except ValueError:
        app.logger.warning('Invalid SYNC_SECONDS. Using 300 seconds.')
        interval = 300
    app.logger.info('Notion background polling enabled: %s seconds between runs', interval)
    while True:
        sync()
        time.sleep(interval)
def start_poller():
    required = ('NOTION_API_KEY', 'TRADING_JOURNAL_ID', 'STATISTICS_JOURNAL_ID')
    if os.environ.get('ENABLE_SYNC', '1') == '1' and all(os.environ.get(k) for k in required):
        threading.Thread(target=loop, name='notion-poller', daemon=True).start()


app.register_blueprint(make_demo(
    fields=FIELDS, validate=validate, report_body=report_body, summary_text=summary_text,
    overview=render_overview, ledger=render_ledger, stats=render_statistics,
))
