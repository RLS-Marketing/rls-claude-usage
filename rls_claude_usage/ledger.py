"""
The ledger: one JSON file that keeps every session's cost after Claude Code
has deleted the transcript. Entries are added and updated, never removed.

  ~/.rls-claude-usage/ledger.json   (RLS_CLAUDE_USAGE_LEDGER or --ledger to move it)
"""
import json
import os
from datetime import datetime, timezone

from .transcripts import find_sessions, fingerprint, read_session


def default_ledger_path():
    return (os.environ.get('RLS_CLAUDE_USAGE_LEDGER')
            or os.path.join(os.path.expanduser('~'), '.rls-claude-usage', 'ledger.json'))


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def _plain(v):
    """Whole floats as ints, so the JSON reads as before (2, not 2.0)."""
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_plain(x) for x in v]
    return v


def dumps(v):
    return json.dumps(_plain(v), indent=2, ensure_ascii=False)


def write_text(file, text):
    with open(file, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(text)


def load_ledger(file):
    if not os.path.exists(file):
        return {'version': 1, 'sessions': {}}
    with open(file, encoding='utf-8') as fh:
        ledger = json.load(fh)
    if not isinstance(ledger, dict) or ledger.get('version') != 1 or not isinstance(ledger.get('sessions'), dict):
        raise ValueError(f'{file} is not a rls-claude-usage ledger (version 1)')
    return ledger


def save_ledger(file, ledger):
    """Writes through a temporary file, so a crash or a concurrent hook never leaves half a ledger."""
    os.makedirs(os.path.dirname(os.path.abspath(file)), exist_ok=True)
    ledger['updated'] = now_iso()
    tmp = f'{file}.{os.getpid()}.tmp'
    write_text(tmp, dumps(ledger) + '\n')
    os.replace(tmp, file)


def sync_ledger(ledger, root):
    """
    Brings the ledger up to date with the transcripts under `root`.
    Re-reads only sessions whose files changed; marks entries whose transcript is gone.
    """
    stats = {'added': 0, 'updated': 0, 'unchanged': 0, 'gone': 0}
    now = now_iso()
    sessions = ledger['sessions']
    for s in find_sessions(root):
        prev = sessions.get(s['id'])
        try:
            fp = fingerprint(s)
        except OSError:
            continue  # deleted while we looked
        if prev and prev.get('fingerprint') == fp and prev.get('transcript') == 'present':
            stats['unchanged'] += 1
            continue
        try:
            rec = read_session(s)
        except OSError:
            continue
        if not rec:
            continue  # no API calls yet
        if prev and prev.get('tagOverride'):
            rec['tagOverride'] = prev['tagOverride']
        rec.update(transcript='present', fingerprint=fp, syncedAt=now)
        sessions[s['id']] = rec
        stats['updated' if prev else 'added'] += 1
    for rec in sessions.values():
        if rec.get('transcript') == 'present' and not os.path.exists(rec.get('file') or ''):
            rec['transcript'] = 'gone'
            rec['goneSince'] = now
            stats['gone'] += 1
    return stats


def tag_of(rec):
    """The project tag: the part of the title before the first "|" ("Webshop | Checkout" -> "Webshop")."""
    if rec.get('tagOverride'):
        return rec['tagOverride']
    title = rec.get('title') or ''
    i = title.find('|')
    tag = title[:i].strip() if i > 0 else ''
    return tag or None
