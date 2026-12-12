"""Read-only illustration of the review dataset. No live client or journal state."""
from datetime import date, timedelta

from flask import Blueprint, abort, render_template

AS_OF = date(2026, 12, 12)
RETURNS = (-1, 1.5, 0, -1, 2, 0, .5, -1, 2, 0, -1, 1, 0, 2, -1,
           0, -1, 1.5, 0, -1, 2, 0, 2, -1, .5, 0, 1.5, -1, 2, 0)
LABELS = ('Range breakout', 'Opening range retest', 'Pullback to VWAP',
          'Prior session high', 'Range low retest', 'Value area rotation')


def sample_trades(fields, validate):
    trades = []
    for i, result in enumerate(RETURNS):
        day = AS_OF - timedelta(days=1 + (len(RETURNS) - 1 - i) // 2)
        if day.weekday() > 4:
            day -= timedelta(days=2)
        mnq = i % 4 == 1
        symbol = 'MNQ' if mnq else 'MES'
        entry = 20000 if mnq else 6000
        sign = 1 if i % 3 else -1
        direction = 'Long' if sign == 1 else 'Short'
        risk = (4 + i % 3 * 2) * (4 if mnq else 1)
        dollars = risk * (2 if mnq else 5)
        values = [
            day, '18:30' if i % 2 else '10:15', 'Asia' if i % 2 else 'New York',
            direction, entry, entry - sign*risk, entry + sign*2*risk,
            entry + sign*risk*result, risk, dollars, 2, result, result*dollars,
            'Win' if result > 0 else 'Loss' if result < 0 else 'Breakeven',
        ]
        title = (f'{day:%b} {day.day}, {day.year} | {symbol} {direction.lower()}'
                 f' · {LABELS[i % len(LABELS)]}')
        trade = validate(dict(zip(fields, map(str, values))), title)
        trade.update(id=f'sample-{i+1:02d}', title=title, url='Synthetic example')
        trades.append(trade)
    return sorted(trades, key=lambda t: (t['date'], t['time'], t['id']))


def sample_pages(descriptions):
    def line(kind, value):
        return {'kind': kind, 'text': [{'plain_text': value}], 'children': []}

    rows = [('Input', 'Unit', 'Source'), ('Entry time', 'ET', 'Trade journal'),
            ('Initial risk', 'Points', 'Original stop'),
            ('Realized return', 'R', 'Execution prices')]
    table = {'kind': 'table', 'data': {'has_column_header': True}, 'children': [
        {'kind': 'table_row', 'data': {'cells': [[{'plain_text': s}] for s in row]}}
        for row in rows
    ]}
    return [
        {'id': f'sample-{i:03d}', 'number': f'{i:03d}', 'title': title,
         'description': description,
         'blocks': [
             line('heading_1', 'Scope'), line('paragraph', description),
             line('callout', 'Sample data only. No research findings or backtest results are represented.'),
             line('heading_2', 'Data requirements'), table,
             line('heading_2', 'Review notes'),
             line('bulleted_list_item', 'Verify timestamps in Eastern Time.'),
             line('bulleted_list_item', 'Record missing fields separately.'),
         ]}
        for i, (title, description) in enumerate(descriptions, 1)
    ]


def make_demo(*, fields, validate, report_body, summary_text, overview, ledger, stats):
    """Bind a fixed dataset once. Every public lookup stays inside this closure."""
    demo = Blueprint('demo', __name__, url_prefix='/demo')
    trades = sample_trades(fields, validate)
    skipped = [{'title': 'Observation · Test entry', 'reason': 'Non-executed observation'}]
    sample = {
        'trades': trades, 'skipped': skipped, 'source_titles': {},
        'reports': [{'number': i, 'id': trade['id'], 'title': f'{i:03d} — {trade["title"]}',
                     'content': report_body(trade)} for i, trade in enumerate(trades, 1)],
        'summary': {'content': summary_text(trades, skipped, AS_OF)},
        'research': sample_pages([
            ('Opening range structure', 'How does the opening range define the session context?'),
            ('Volume profile alignment', 'Compare levels across the current and previous sessions.'),
            ('Breakeven management', 'Review the timing of the first return to entry.'),
            ('Session classification', 'Separate session labels from the direction of each trade.'),
        ]),
        'backtesting': sample_pages([
            ('Baseline specification', 'Summary of required inputs and coverage checks.'),
            ('Entry window sensitivity', 'Compare execution windows using the same source records.'),
            ('Risk normalization', 'Review the conversion between points, dollars and R.'),
        ]),
    }

    def find(collection, key):
        for item in sample[collection]:
            if item['id'] == key:
                return item
        abort(404)

    @demo.context_processor
    def label():
        return {'is_demo': True}

    @demo.get('/')
    def home():
        return overview(sample, AS_OF)

    @demo.get('/trades')
    def trade_directory():
        return ledger(sample)

    @demo.get('/trade/<id>')
    def detail(id):
        return render_template('trade.html', state=sample, tab='trade_directory', t=find('trades', id))

    @demo.get('/statistics')
    def statistics():
        return stats(sample)

    @demo.get('/statistics/<id>')
    def statistics_detail(id):
        return render_template('report.html', state=sample, tab='statistics', report=find('reports', id))

    @demo.get('/research')
    def research():
        return render_template('research.html', state=sample, tab='research')

    @demo.get('/backtesting')
    def backtesting():
        return render_template('backtesting.html', state=sample, tab='backtesting')

    @demo.get('/research/<id>')
    def research_detail(id):
        entry = find('research', id)
        return render_template('research_entry.html', state=sample, tab='research',
                               entry=entry, blocks=entry['blocks'])

    @demo.get('/backtesting/<id>')
    def backtesting_detail(id):
        entry = find('backtesting', id)
        return render_template('backtesting_entry.html', state=sample, tab='backtesting',
                               entry=entry, blocks=entry['blocks'])

    return demo
