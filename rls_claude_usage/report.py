import math
import os
from datetime import datetime

from .ledger import dumps, tag_of
from .period import months_between

UNTAGGED = '(untagged)'


def _local(iso):
    return datetime.fromisoformat(iso.replace('Z', '+00:00')).astimezone()


def local_date(iso):
    """Local date of an ISO timestamp, YYYY-MM-DD."""
    return _local(iso).strftime('%Y-%m-%d')


def _local_datetime(iso):
    return _local(iso).strftime('%Y-%m-%d %H:%M')


def _project_name(rec):
    p = (rec.get('project') or '').rstrip('\\/')
    return os.path.basename(p) if p else ''


def _first(r):
    return r['first']


def filter_sessions(ledger, f):
    """Ledger entries matching the command-line filters, newest first."""
    tags = None if f.get('tag') is None else [t.strip().lower() for t in f['tag'].split(',') if t.strip()]
    search = (f.get('search') or '').lower()
    title = (f.get('title') or '').lower()
    project = (f.get('project') or '').lower()

    def keep(r):
        tag = tag_of(r)
        day = local_date(r['first'])
        if tags is not None and (tag or UNTAGGED).lower() not in tags and not (tag is None and 'untagged' in tags):
            return False
        if search and not any(search in (s or '').lower() for s in (r.get('title'), r.get('project'), r.get('id'))):
            return False
        if title and title not in (r.get('title') or '').lower():
            return False
        if project and project not in (r.get('project') or '').lower():
            return False
        if f.get('session') and not r['id'].startswith(f['session']):
            return False
        if f.get('since') and day < f['since']:
            return False
        if f.get('until') and day > f['until']:
            return False
        return True

    return sorted(filter(keep, ledger['sessions'].values()), key=_first, reverse=True)


GROUP_KEYS = {
    'tag': lambda r: tag_of(r) or UNTAGGED,
    'project': lambda r: _project_name(r) or '(unknown)',
    'month': lambda r: local_date(r['first'])[:7],
    'day': lambda r: local_date(r['first']),
}
GROUPS = list(GROUP_KEYS)


def group_sessions(sessions, by):
    """
    Totals per group, most expensive first (chronological for month/day).
    Keys are case-insensitive ("webshop" and "Webshop" are one tag), labelled as the newest session spells them.
    """
    groups = {}
    for r in sorted(sessions, key=_first, reverse=True):
        label = GROUP_KEYS[by](r)
        last = r.get('last') or r['first']
        g = groups.setdefault(label.lower(), {by: label, 'sessions': 0, 'usd': 0, 'first': r['first'], 'last': last})
        g['sessions'] += 1
        g['usd'] += r['usd']
        g['first'] = min(g['first'], r['first'])
        g['last'] = max(g['last'], last)
    out = list(groups.values())
    if by in ('month', 'day'):
        return sorted(out, key=lambda g: g[by])
    return sorted(out, key=lambda g: g['usd'], reverse=True)


def _usd(n):
    return f'{n:.2f}'


def _table(rows, align):
    """A None row is a separator line a third of the table width."""
    cells = [r for r in rows if r is not None]
    widths = [max(len(str(r[i])) for r in cells) for i in range(len(cells[0]))]
    rule = '-' * math.floor((sum(widths) + 2 * (len(widths) - 1)) / 3 + 0.5)
    lines = []
    for r in rows:
        if r is None:
            lines.append(rule)
        else:
            lines.append('  '.join(str(c).rjust(widths[i]) if align[i] == 'r' else str(c).ljust(widths[i])
                                   for i, c in enumerate(r)).rstrip())
    return '\n'.join(lines)


def format_groups(groups, by):
    rows = [[by, 'sessions', 'USD', 'first', 'last']]
    for g in groups:
        rows.append([g[by], g['sessions'], _usd(g['usd']), local_date(g['first']), local_date(g['last'])])
    rows.append(['total', sum(g['sessions'] for g in groups), _usd(sum(g['usd'] for g in groups)), '', ''])
    return _table(rows, 'lrrll')


def format_sessions(sessions):
    rows = [['started', 'session', 'USD', 'tag', 'project', 'title']]
    prev_day = None
    for r in reversed(sessions):  # oldest first: the latest sessions end up at the bottom of the terminal
        day = local_date(r['first'])
        if prev_day and day != prev_day:
            rows.append(None)
        prev_day = day
        flags = ('*' if r.get('source') == 'computed' else ' ') + ('!' if r.get('unpricedModels') else ' ')
        rows.append([_local_datetime(r['first']), r['id'][:8], _usd(r['usd']) + flags, tag_of(r) or '—',
                     _project_name(r), r.get('title') or '—'])
    notes = []
    if any(r.get('source') == 'computed' for r in sessions):
        notes.append('* computed from token usage at list price — no cost record from Claude Code: not yet '
                     '(an open session; the next sync picks it up) or never (older Claude Code versions)')
    unpriced = list(dict.fromkeys(m for r in sessions for m in (r.get('unpricedModels') or [])))
    if unpriced:
        notes.append(f"! counts no cost for unpriced models: {', '.join(unpriced)} — "
                     'add them to rls_claude_usage/prices.py')
    return _table(rows, 'llrlll') + ('\n\n' + '\n'.join(notes) if notes else '')


def monthly_breakdown(sessions, by, frm=None, to=None):
    """
    Totals per group (tag or project) and month: {by, months: [YYYY-MM...], rows: [{by, months: {YYYY-MM: usd},
    sessions, usd}]}, most expensive group first. `months` runs from `frm` to `to` (YYYY-MM), or the sessions'
    own range where not given.
    """
    rows = {g[by].lower(): {by: g[by], 'months': {}, 'sessions': g['sessions'], 'usd': g['usd']}
            for g in group_sessions(sessions, by)}
    for r in sessions:
        row = rows[GROUP_KEYS[by](r).lower()]
        m = local_date(r['first'])[:7]
        row['months'][m] = row['months'].get(m, 0) + r['usd']
    seen = sorted(local_date(r['first'])[:7] for r in sessions)
    frm = frm or (seen[0] if seen else None)
    to = to or (seen[-1] if seen else None)
    return {'by': by, 'months': months_between(frm, to) if frm and to else [], 'rows': list(rows.values())}


def format_monthly(b):
    by, months, rows = b['by'], b['months'], b['rows']
    head = [by, *months, 'total']
    out = [head]
    for r in rows:
        out.append([r[by], *(_usd(r['months'][m]) if r['months'].get(m) else '·' for m in months), _usd(r['usd'])])

    def col(m):
        return sum(r['months'].get(m, 0) for r in rows)

    out.append(['total', *(_usd(col(m)) if col(m) else '·' for m in months), _usd(sum(r['usd'] for r in rows))])
    return _table(out, ['l'] + ['r'] * (len(head) - 1))


def csv_cell(v):
    s = str(v)
    return '"' + s.replace('"', '""') + '"' if any(c in s for c in '",\n') else s


def monthly_csv(b):
    by, months, rows = b['by'], b['months'], b['rows']
    lines = [','.join(csv_cell(c) for c in [by, *months, 'total'])]
    for r in rows:
        lines.append(','.join(csv_cell(c) for c in
                              [r[by], *(f"{r['months'].get(m, 0):.4f}" for m in months), f"{r['usd']:.4f}"]))
    return '\n'.join(lines) + '\n'


def groups_csv(groups, by):
    lines = [f'{by},sessions,usd,first,last']
    for g in groups:
        lines.append(','.join(csv_cell(c) for c in [g[by], g['sessions'], f"{g['usd']:.4f}", g['first'], g['last']]))
    return '\n'.join(lines)


CSV_COLUMNS = ['id', 'started', 'last', 'tag', 'title', 'project', 'usd', 'source', 'computed_usd',
               'subagent_usd', 'subagents', 'calls', 'tokens', 'models', 'transcript']


def to_csv(sessions):
    lines = [','.join(CSV_COLUMNS)]
    for r in sessions:
        lines.append(','.join(csv_cell(c) for c in [
            r['id'], r['first'], r.get('last') or '', tag_of(r) or '', r.get('title', ''), r.get('project', ''),
            f"{r['usd']:.4f}", r.get('source', ''), f"{r.get('computedUsd', 0):.4f}",
            f"{r.get('subagentUsd', 0):.4f}", r.get('subagents', 0), r.get('calls', 0), r.get('tokens', 0),
            ' '.join(r.get('models') or []), r.get('transcript', '')]))
    return '\n'.join(lines) + '\n'


def to_json(sessions):
    return dumps([{**{k: v for k, v in r.items() if k != 'fingerprint'}, 'tag': tag_of(r)} for r in sessions]) + '\n'
