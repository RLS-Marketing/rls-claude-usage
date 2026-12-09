"""
The SessionEnd hook in Claude Code's user settings, so every session lands in
the ledger when it ends, even in a month the tool is never run by hand.
"""
import json
import os
import shutil
import sys

from .ledger import write_text
from .transcripts import config_dir

# The Python hook runs ".../rls_claude_usage/__main__.py"; the old Node.js one ".../rls-claude-usage.mjs".
MARKS = ('rls_claude_usage', 'rls-claude-usage')


def settings_path():
    return os.path.join(config_dir(), 'settings.json')


def _hook_command():
    # Forward slashes work in both cmd and Git Bash, which Claude Code uses on Windows.
    main = os.path.realpath(os.path.join(os.path.dirname(__file__), '__main__.py')).replace('\\', '/')
    python = os.path.realpath(sys.executable).replace('\\', '/')
    return f'"{python}" "{main}" sync --quiet'


def _ours(h):
    return isinstance(h, dict) and isinstance(h.get('command'), str) and any(m in h['command'] for m in MARKS)


def _load(file):
    if not os.path.exists(file):
        return {}
    with open(file, encoding='utf-8') as fh:
        return json.load(fh)


def _save(file, settings):
    if os.path.exists(file):
        shutil.copyfile(file, file + '.bak')
    os.makedirs(os.path.dirname(file), exist_ok=True)
    write_text(file, json.dumps(settings, indent=2, ensure_ascii=False) + '\n')


def _strip(settings):
    """Drops our hook entries; returns how many there were."""
    hooks = settings.get('hooks')
    if not isinstance(hooks, dict) or 'SessionEnd' not in hooks:
        return 0
    removed = 0
    groups = hooks['SessionEnd'] or []
    for g in groups:
        before = g.get('hooks') or []
        g['hooks'] = [h for h in before if not _ours(h)]
        removed += len(before) - len(g['hooks'])
    hooks['SessionEnd'] = [g for g in groups if g['hooks']]
    if not hooks['SessionEnd']:
        del hooks['SessionEnd']
    if not hooks:
        del settings['hooks']
    return removed


def install_hook():
    """Installs (or re-points) the hook at this installation; returns the command."""
    file = settings_path()
    settings = _load(file)
    _strip(settings)
    command = _hook_command()
    settings.setdefault('hooks', {}).setdefault('SessionEnd', []).append(
        {'hooks': [{'type': 'command', 'command': command}]})
    _save(file, settings)
    return command


def uninstall_hook():
    file = settings_path()
    if not os.path.exists(file):
        return 0
    settings = _load(file)
    removed = _strip(settings)
    if removed:
        _save(file, settings)
    return removed


def hook_status():
    hooks = _load(settings_path()).get('hooks') or {}
    return [h['command'] for g in (hooks.get('SessionEnd') or []) for h in (g.get('hooks') or []) if _ours(h)]
