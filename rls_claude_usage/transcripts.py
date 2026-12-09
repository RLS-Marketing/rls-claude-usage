"""
Reading Claude Code's local transcripts.

Claude Code writes one JSONL transcript per session under
<config dir>/projects/<cwd with separators turned into dashes>/<session>.jsonl,
and every subagent it spawned under <session>/subagents/*.jsonl. The config
dir is ~/.claude unless CLAUDE_CONFIG_DIR says otherwise. Transcripts are
deleted after `cleanupPeriodDays` (default 30), which is why the ledger exists.

Two cost figures per session:
  claude-code  the last `cost-state` record Claude Code writes into the
               transcript (`totalCostUSD`, what its own cost display shows).
               It also covers calls the transcript does not (side queries,
               compaction), so it is the one reported. A session that is still
               open may not have one yet.
  computed     summed from each assistant message's `message.usage` at list
               price (prices.py), subagents included. A message streamed as
               several records repeats its usage under one `message.id`,
               growing as it streams, so the last record per id counts. Used
               only until a `cost-state` exists; it runs a little under.
"""
import json
import math
import os

from .prices import usage_cost, usage_tokens


def config_dir():
    return os.environ.get('CLAUDE_CONFIG_DIR') or os.path.join(os.path.expanduser('~'), '.claude')


def projects_dir():
    return os.path.join(config_dir(), 'projects')


def find_sessions(root):
    """Every session transcript under `root`: {id, projectDir, file, subagentFiles}."""
    if not os.path.isdir(root):
        return []
    out = []
    for entry in os.scandir(root):
        if not entry.is_dir():
            continue
        project_dir = entry.path
        for f in os.listdir(project_dir):
            if not f.endswith('.jsonl'):
                continue
            sid = f[:-len('.jsonl')]
            sub_dir = os.path.join(project_dir, sid, 'subagents')
            subs = ([os.path.join(sub_dir, s) for s in os.listdir(sub_dir) if s.endswith('.jsonl')]
                    if os.path.isdir(sub_dir) else [])
            out.append({'id': sid, 'projectDir': project_dir, 'file': os.path.join(project_dir, f),
                        'subagentFiles': subs})
    return out


def fingerprint(session):
    """Changes whenever any of the session's files changes; lets a sync skip unchanged sessions."""
    parts = []
    for f in [session['file'], *session['subagentFiles']]:
        st = os.stat(f)
        parts.append(f'{st.st_size}:{round(st.st_mtime_ns / 1e6)}')
    return ','.join(parts)


def _loads(line):
    try:
        d = json.loads(line)
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def _read_file(file, acc):
    last = {}  # message id -> (model, usage, ts); the final streamed record wins
    with open(file, encoding='utf-8', errors='replace') as fh:
        text = fh.read()
    for line in text.split('\n'):
        if '"type":"cost-state"' in line:
            c = _loads(line)
            if c and isinstance(c.get('totalCostUSD'), (int, float)) and not isinstance(c['totalCostUSD'], bool):
                acc['costState'] = c
            continue
        if '"type":"custom-title"' in line:
            c = _loads(line)
            if c and c.get('customTitle') is not None:
                acc['title'] = c['customTitle']
            continue
        if not acc['cwd'] and '"cwd"' in line:
            c = _loads(line)
            if c:
                acc['cwd'] = c.get('cwd')
        if '"usage"' not in line:
            continue
        d = _loads(line)
        if not d:
            continue
        m = d.get('message')
        if (d.get('type') != 'assistant' or not isinstance(m, dict) or not isinstance(m.get('usage'), dict)
                or m.get('model') == '<synthetic>'):
            continue
        key = next((k for k in (m.get('id'), d.get('requestId'), d.get('uuid')) if k is not None), None)
        last[key] = (m.get('model'), m['usage'], d.get('timestamp'))
    usd = 0.0
    for model, u, ts in last.values():
        c = usage_cost(model, u)
        if c is None:
            acc['unpriced'].add(str(model))
        else:
            usd += c
        acc['calls'] += 1
        acc['tokens'] += usage_tokens(u)
        acc['models'].add(str(model))
        if isinstance(ts, str) and ts:
            if not acc['first'] or ts < acc['first']:
                acc['first'] = ts
            if not acc['last'] or ts > acc['last']:
                acc['last'] = ts
    return usd


def _round(usd):
    return math.floor(usd * 1e6 + 0.5) / 1e6


def read_session(session):
    """
    Cost and metadata of one session, or None when it made no API calls.
    Never returns transcript content: only the title, the working directory and numbers.
    """
    acc = {'title': None, 'cwd': None, 'costState': None, 'calls': 0, 'tokens': 0,
           'models': set(), 'unpriced': set(), 'first': None, 'last': None}
    main_usd = _read_file(session['file'], acc)
    subagent_usd = 0.0
    for f in session['subagentFiles']:
        main_state = acc['costState']
        subagent_usd += _read_file(f, acc)
        acc['costState'] = main_state  # only the main transcript's cost-state is the session total
    if not acc['first']:
        return None
    title = acc['title']
    if not title:
        try:
            with open(os.path.join(session['projectDir'], session['id'], 'custom-title.json'),
                      encoding='utf-8') as fh:
                title = json.load(fh).get('customTitle')
        except (OSError, ValueError, AttributeError):
            pass
    computed = main_usd + subagent_usd
    cs = acc['costState']
    return {
        'id': session['id'],
        'title': title or '',
        'project': acc['cwd'] or '',
        'first': acc['first'],
        'last': acc['last'],
        'usd': _round(cs['totalCostUSD'] if cs else computed),
        'source': 'claude-code' if cs else 'computed',
        'computedUsd': _round(computed),
        'subagentUsd': _round(subagent_usd),
        'subagents': len(session['subagentFiles']),
        'calls': acc['calls'],
        'tokens': acc['tokens'],
        'models': sorted(acc['models']),
        # Claude Code prices every model it ran, so unpriced models only matter for a computed figure.
        'unpricedModels': [] if cs else sorted(acc['unpriced']),
        'file': session['file'],
    }
