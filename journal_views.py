"""Presentation helpers for the existing QuantJournal engine."""

import calendar
from collections import defaultdict
from datetime import date, timedelta
import re
from urllib.parse import urlsplit


def notion_url(page_id):
    return 'https://www.notion.so/' + page_id.replace('-', '')


def safe_url(url):
    if not isinstance(url, str):
        return None
    try:
        parsed = urlsplit(url)
        if parsed.scheme in ('http', 'https') and parsed.hostname and not parsed.username:
            return url
    except ValueError:
        pass
    return None


def rich_reference(part, source_titles):
    """Restore an accessible title for Notion page mentions returned as Untitled."""
    display = part.get('plain_text', '')
    href = safe_url(part.get('href'))
    mention = part.get('mention', {})
    kind = mention.get('type')
    target = mention.get(kind, {}) if kind in ('page', 'database') else {}
    target_id = target.get('id')
    if target_id:
        href = notion_url(target_id)
        if not display or display.casefold() == 'untitled':
            display = source_titles.get(target_id) or 'Open Notion reference'
    return display, href


def clean_title(title):
    return re.sub(r' \[QJ:[0-9a-f-]{36}\]$', '', title)


def period_calendar(trades, today, anchor, mode):
    try:
        selected = date.fromisoformat(anchor or today.isoformat())
        if not 2 <= selected.year <= 9998:
            selected = today
    except ValueError:
        selected = today

    monthly = mode == 'month'
    if monthly:
        start = selected.replace(day=1)
        length = calendar.monthrange(start.year, start.month)[1]
        end = start + timedelta(days=length - 1)
        previous = start - timedelta(days=1)
        following = end + timedelta(days=1)
        grid_start = start - timedelta(days=start.weekday())
        grid_end = end + timedelta(days=6 - end.weekday())
        label = start.strftime('%B %Y')
    else:
        start = selected - timedelta(days=selected.weekday())
        end = start + timedelta(days=6)
        grid_start, grid_end = start, end
        previous, following = start - timedelta(days=7), start + timedelta(days=7)
        label = (f'{start:%B} {start.day}–{end.day}, {end.year}'
                 if start.month == end.month
                 else f'{start:%b} {start.day}, {start.year} – {end:%b} {end.day}, {end.year}')

    daily = defaultdict(list)
    for trade in trades:
        daily[trade['date']].append(trade)

    period_trades = []
    days = []
    for offset in range((grid_end - grid_start).days + 1):
        day = grid_start + timedelta(days=offset)
        in_period = start <= day <= end
        entries = daily.get(day.isoformat(), []) if in_period else []
        period_trades.extend(entries)
        pnl = sum(t['pnl'] for t in entries)
        days.append({
            'date': day, 'in_period': in_period, 'count': len(entries),
            'r': sum(t['r'] for t in entries), 'pnl': pnl,
            'tone': 'gain' if pnl > 0 else 'loss' if pnl < 0 else 'flat',
        })
    return dict(days=days, label=label, previous=previous, following=following,
                selected=selected, mode='month' if monthly else 'week', trades=period_trades)


def summary_sections(content):
    """Present the published report verbatim, arranging its existing values in rows."""
    groups = []
    notes = []
    for line in (content or '').splitlines():
        if not line:
            continue
        if line == 'All time' or line.startswith(('ISO week ', 'Calendar month ')):
            groups.append({'title': line, 'rows': []})
        elif groups:
            parts = line.split(' · ')
            if len(parts) == 4 and parts[0].startswith('Trades: ') and all(': ' in p for p in parts):
                groups[-1]['rows'].append(tuple(parts[0].split(': ', 1)))
                groups[-1]['rows'].append(('Wins / Losses / BE', ' / '.join(p.split(': ', 1)[1] for p in parts[1:])))
            else:
                for part in parts:
                    fields = part.split(': ', 1)
                    groups[-1]['rows'].append((fields[0], fields[1] if len(fields) == 2 else ''))
        else:
            notes.append(line)
    return notes, groups


def rich_plain(items):
    return ''.join(item.get('plain_text', '') for item in items)


def page_blocks(notion, page_id):
    """Keep the hierarchy and formatting data for the escaped Jinja renderer."""
    blocks = []
    for block in notion.blocks(page_id):
        kind = block['type']
        data = block.get(kind, {})
        children = []
        if block.get('has_children') and kind not in ('child_page', 'child_database'):
            children = page_blocks(notion, block['id'])
        file_kind = data.get('type')
        asset = data.get(file_kind, {}) if file_kind in ('external', 'file') else {}
        link = asset.get('url') or data.get('url')
        if kind in ('child_page', 'child_database'):
            link = notion_url(block['id'])
        if kind == 'link_to_page':
            target = data.get(data.get('type'))
            if target:
                link = notion_url(target)
        blocks.append({'id': block['id'], 'kind': kind, 'data': data,
                       'text': data.get('rich_text', []), 'children': children,
                       'url': safe_url(link)})
    return blocks


def research_directory(notion, parent):
    directory = []
    for page_id, title in notion.pages(parent):
        blocks = list(notion.blocks(page_id))
        heading = next((rich_plain(b[b['type']].get('rich_text', []))
                        for b in blocks if b['type'].startswith('heading_')), '')
        introduction = next((rich_plain(b['paragraph'].get('rich_text', []))
                             for b in blocks if b['type'] == 'paragraph' and
                             rich_plain(b['paragraph'].get('rich_text', [])).strip()), '')
        prefix = re.match(r'^(?:Research\s+)?(\d+)\b', title, flags=re.I)
        remainder = title[prefix.end():].lstrip(' .–—-:') if prefix else title
        directory.append({
            'id': page_id, 'number': prefix[1] if prefix else page_id.split('-')[0],
            'title': remainder or heading or title,
            'url': notion_url(page_id),
            'description': introduction[:155].rstrip() + ('…' if len(introduction) > 155 else ''),
        })
    return directory
