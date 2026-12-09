"""
Reporting periods: --this-month (the default), --last-month, --month, --this-year, --last-year, --year,
--last-12-months, --all, or an explicit --since/--until. All in local time, as YYYY-MM-DD bounds.
"""
import calendar
import os
import re
from datetime import date

PERIOD_FLAGS = ['this-month', 'last-month', 'month', 'this-year', 'last-year', 'year', 'last-12-months', 'all']


def ym(y, m):
    """YYYY-MM of year y and 0-based month m (which may run past 0..11)."""
    return f'{y + m // 12:04d}-{m % 12 + 1:02d}'


def last_day(month):
    y, m = map(int, month.split('-'))
    return f'{month}-{calendar.monthrange(y, m)[1]:02d}'


def today():
    """Today: overridable for tests with RLS_CLAUDE_USAGE_TODAY=YYYY-MM-DD."""
    fixed = os.environ.get('RLS_CLAUDE_USAGE_TODAY')
    return date.fromisoformat(fixed) if fixed else date.today()


def resolve_period(o, now=None):
    """
    The period the options ask for: {since, until, label, yearly} (since/until None when open;
    yearly: long enough for a per-month breakdown). Raises ValueError on conflicting or malformed options.
    """
    now = now or today()
    given = [k for k in PERIOD_FLAGS if o.get(k) not in (None, False)]
    if len(given) > 1:
        raise ValueError(f"--{', --'.join(given)}: pick one period")
    if given and (o.get('since') or o.get('until')):
        raise ValueError(f'--{given[0]} and --since/--until: pick one')
    if o.get('month') is not None and not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', o['month']):
        raise ValueError(f"--month {o['month']}: expected YYYY-MM")
    if o.get('year') is not None and not re.fullmatch(r'\d{4}', o['year']):
        raise ValueError(f"--year {o['year']}: expected YYYY")

    y, m, ymd = now.year, now.month - 1, now.isoformat()

    def month(key, label):
        return {'since': f'{key}-01', 'until': last_day(key), 'label': f'{key} ({label})', 'yearly': False}

    def year(yy, label):
        return {'since': f'{yy}-01-01', 'until': f'{yy}-12-31', 'label': f'{yy} ({label})', 'yearly': True}

    k = given[0] if given else None
    if k == 'last-month':
        return month(ym(y, m - 1), 'last month')
    if k == 'month':
        return month(o['month'], 'month')
    if k == 'this-year':
        return {**year(y, 'this year'), 'until': ymd, 'label': f'{y}-01-01 – {ymd} (this year)'}
    if k == 'last-year':
        return year(y - 1, 'last year')
    if k == 'year':
        return year(o['year'], 'year')
    if k == 'last-12-months':
        since = f'{ym(y, m - 11)}-01'
        return {'since': since, 'until': ymd, 'label': f'{since} – {ymd} (last 12 months)', 'yearly': True}
    if k == 'all':
        return {'since': None, 'until': None, 'label': 'all history', 'yearly': True}
    if k == 'this-month':
        return month(ym(y, m), 'this month')
    if o.get('since') or o.get('until'):
        return {'since': o.get('since') or None, 'until': o.get('until') or None,
                'label': f"{o.get('since') or '…'} – {o.get('until') or '…'}", 'yearly': True}
    if o.get('session'):
        return {'since': None, 'until': None, 'label': 'all history', 'yearly': True}  # an id lookup: don't hide it by date
    return month(ym(y, m), 'this month')


def months_between(frm, to):
    """Every YYYY-MM from `frm` to `to` inclusive."""
    out = []
    y, m = map(int, frm.split('-'))
    key = ym(y, m - 1)
    while key <= to:
        out.append(key)
        m += 1
        key = ym(y, m - 1)
    return out
