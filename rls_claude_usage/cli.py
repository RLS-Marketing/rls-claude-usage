import argparse
import os
import re
import sys

from .hook import hook_status, install_hook, settings_path, uninstall_hook
from .ledger import default_ledger_path, dumps, load_ledger, save_ledger, sync_ledger, write_text
from .period import resolve_period
from .report import (GROUPS, filter_sessions, format_groups, format_monthly, format_sessions, group_sessions,
                     groups_csv, monthly_breakdown, monthly_csv, to_csv, to_json)
from .transcripts import projects_dir

HELP = f'''rls-claude-usage — a permanent ledger of what your Claude Code sessions cost

Usage: rls-claude-usage [command] [options]

Commands
  report            (default) the sessions, then totals per tag — this month
  summary           totals only
  list              sessions only
  sync              update the ledger from the transcripts, print nothing else
  retag <id> <tag>  set a session's tag by hand ("" to go back to the title's tag)
  install-hook      add a SessionEnd hook to Claude Code that runs "sync"
  uninstall-hook    remove it
  where             print the ledger, transcript and settings paths

Period (report, summary, list) — one of; default --this-month
  --this-month      the current calendar month
  --last-month      the previous calendar month
  --month <YYYY-MM> any month
  --this-year       the current calendar year, 1 January to today
  --last-year       the previous calendar year
  --year <YYYY>     any calendar year
  --last-12-months  the current month and the 11 before it
  --all             all history
  --since <date>    started on or after YYYY-MM-DD (local time)
  --until <date>    started on or before YYYY-MM-DD
  --monthly         with a year-long period (the year options, --all, --since/--until):
                    totals per tag and month instead of the sessions

Filters (report, summary, list)
  --tag <a,b>       sessions with this tag — the title before the first "|"
                    ("Webshop | Checkout" has tag "Webshop"); "untagged" for none
  --search <text>   title, project path or session id contains the text
  --title <text>    title contains the text (the title only, anywhere in it)
  --project <text>  project path contains the text
  --session <id>    session id starts with this (searches all history unless a
                    period is given)

Output
  --by <key>        group totals by {' | '.join(GROUPS)} (default tag;
                    with --monthly: tag | project)
  --csv, --json     machine-readable output (sessions; with "summary", the totals)
  --out <file>      write the output to a file instead of the terminal

Other
  --no-sync         read the ledger as it is, without scanning transcripts
  --ledger <file>   ledger location (default ~/.rls-claude-usage/ledger.json,
                    or RLS_CLAUDE_USAGE_LEDGER)
  --quiet           no output (for the hook)
  -h, --help        this text
'''

STRING_OPTIONS = ['tag', 'search', 'title', 'project', 'session', 'since', 'until', 'month', 'year', 'out', 'ledger']
FLAG_OPTIONS = ['this-month', 'last-month', 'this-year', 'last-year', 'last-12-months', 'all', 'monthly',
                'csv', 'json', 'no-sync', 'quiet']


class _Fail(Exception):
    pass


def fail(msg):
    raise _Fail(msg)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        fail(f'{message}\nRun "rls-claude-usage --help" for usage.')


def _parse(argv):
    p = _Parser(prog='rls-claude-usage', add_help=False, allow_abbrev=False)
    p.add_argument('positionals', nargs='*')
    for name in STRING_OPTIONS:
        p.add_argument('--' + name, dest=name)
    p.add_argument('--by', dest='by', default='tag')
    for name in FLAG_OPTIONS:
        p.add_argument('--' + name, dest=name, action='store_true', default=None)
    p.add_argument('-h', '--help', dest='help', action='store_true', default=None)
    return vars(p.parse_intermixed_args(argv))


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8', errors='replace', newline='\n')
        except (AttributeError, ValueError):
            pass
    try:
        return _run(argv) or 0
    except _Fail as e:
        print(f'rls-claude-usage: {e}', file=sys.stderr)
        return 1


def _run(argv):
    o = _parse(sys.argv[1:] if argv is None else argv)
    command, *rest = o['positionals'] or ['report']
    ledger_file = o['ledger'] or default_ledger_path()

    def emit(text):
        if o['quiet']:
            return
        text = text if text.endswith('\n') else text + '\n'
        if o['out']:
            write_text(o['out'], text)
            print(f"wrote {o['out']}", file=sys.stderr)
        else:
            sys.stdout.write(text)

    def open_ledger(sync=not o['no-sync']):
        try:
            ledger = load_ledger(ledger_file)
        except ValueError as e:
            fail(str(e))
        stats = None
        if sync:
            stats = sync_ledger(ledger, projects_dir())
            if stats['added'] or stats['updated'] or stats['gone'] or not os.path.exists(ledger_file):
                save_ledger(ledger_file, ledger)
        return ledger, stats

    def sync_note(stats):
        if not stats:
            return 'not synced (--no-sync)'
        parts = [f"{stats['added']} new", f"{stats['updated']} updated"]
        if stats['gone']:
            parts.append(f"{stats['gone']} transcripts deleted by Claude Code (kept in the ledger)")
        return ', '.join(parts)

    if o['help'] or command == 'help':
        sys.stdout.write(HELP)
        return 0

    for k in ('since', 'until'):
        if o[k] and not re.fullmatch(r'\d{4}-\d{2}-\d{2}', o[k]):
            fail(f'--{k} {o[k]}: expected YYYY-MM-DD')
    if o['by'] not in GROUPS:
        fail(f"--by {o['by']}: expected one of {', '.join(GROUPS)}")
    if o['csv'] and o['json']:
        fail('--csv and --json: pick one')
    try:
        period = resolve_period(o)
    except ValueError as e:
        fail(str(e))
    if o['monthly'] and not period['yearly']:
        fail('--monthly: needs a year-long period (--this-year, --last-year, --year, --last-12-months, --all, '
             f"--since/--until), not {period['label']}")
    if o['monthly'] and o['by'] not in ('tag', 'project'):
        fail(f"--monthly --by {o['by']}: expected tag or project")

    by = o['by']
    if command in ('report', 'summary', 'list'):
        ledger, stats = open_ledger()
        sessions = filter_sessions(ledger, {**o, 'since': period['since'], 'until': period['until']})
        header = f"Ledger {ledger_file} — {sync_note(stats)}\nPeriod {period['label']}"
        if o['monthly']:
            b = monthly_breakdown(sessions, by, (period['since'] or '')[:7] or None, (period['until'] or '')[:7] or None)
            if o['json']:
                emit(dumps(b['rows']))
            elif o['csv']:
                emit(monthly_csv(b))
            elif not sessions:
                emit(f'{header}\n\nNo sessions match.')
            else:
                emit(f'{header}\n\n{format_monthly(b)}' if command == 'report' else format_monthly(b))
        elif command == 'summary':
            groups = group_sessions(sessions, by)
            if o['json']:
                emit(dumps(groups))
            elif o['csv']:
                emit(groups_csv(groups, by))
            else:
                emit(format_groups(groups, by))
        elif o['json']:
            emit(to_json(sessions))
        elif o['csv']:
            emit(to_csv(sessions))
        elif command == 'list':
            emit(format_sessions(sessions))
        else:
            emit(f'{header}\n\n{format_sessions(sessions)}\n\n{format_groups(group_sessions(sessions, by), by)}'
                 if sessions else f'{header}\n\nNo sessions match.')
    elif command == 'sync':
        try:
            _, stats = open_ledger(sync=True)
            if not o['quiet']:
                print(f'{ledger_file}: {sync_note(stats)}')
        except Exception:
            if not o['quiet']:
                raise
            # The hook must never disturb Claude Code; the next sync catches up.
    elif command == 'retag':
        if len(rest) < 2 or not rest[0]:
            fail('usage: rls-claude-usage retag <session id> <tag>')
        prefix, tag = rest[0], rest[1]
        ledger, _ = open_ledger()
        hits = [r for r in ledger['sessions'].values() if r['id'].startswith(prefix)]
        if len(hits) != 1:
            fail(f'{prefix} matches {len(hits)} sessions — give more of the id' if hits
                 else f'no session {prefix} in the ledger')
        rec = hits[0]
        if tag.strip():
            rec['tagOverride'] = tag.strip()
        else:
            rec.pop('tagOverride', None)
        save_ledger(ledger_file, ledger)
        print(f"{rec['id'][:8]}  {rec.get('title') or '—'}  → tag {rec.get('tagOverride') or '(from the title)'}")
    elif command == 'install-hook':
        cmd = install_hook()
        print(f'SessionEnd hook in {settings_path()} (backup: settings.json.bak):\n  {cmd}')
    elif command == 'uninstall-hook':
        n = uninstall_hook()
        print(f'removed {n} hook(s) from {settings_path()}' if n else 'no rls-claude-usage hook installed')
    elif command == 'where':
        hooks = hook_status()
        hook = ('\n' + ' ' * 13).join(hooks) if hooks else 'not installed (run "rls-claude-usage install-hook")'
        print(f'ledger       {ledger_file}\ntranscripts  {projects_dir()}\nsettings     {settings_path()}\n'
              f'hook         {hook}')
    else:
        fail(f'unknown command "{command}"\nRun "rls-claude-usage --help" for usage.')
    return 0
