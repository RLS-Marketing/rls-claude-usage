"""End-to-end tests: throwaway transcripts in a temp folder, the CLI run as a subprocess.

    python -m unittest
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

USAGE = {'input_tokens': 1000, 'output_tokens': 1000, 'cache_read_input_tokens': 0, 'cache_creation_input_tokens': 0}
# opus-5-5: 1000 x $4/M + 1000 x $20/M = $0.024


def line(o):
    return json.dumps(o, separators=(',', ':')) + '\n'  # compact, like Claude Code writes it


def assistant(mid, ts, usage, model='claude-opus-5-5'):
    return line({'type': 'assistant', 'timestamp': ts, 'cwd': '/work/demo-repo',
                 'message': {'id': mid, 'model': model, 'usage': usage}})


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='rls-claude-usage-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.projects = os.path.join(self.tmp, 'claude', 'projects')
        self.ledger = os.path.join(self.tmp, 'ledger', 'ledger.json')
        self.env = {**os.environ, 'TZ': 'UTC', 'RLS_CLAUDE_USAGE_TODAY': '2026-10-20',
                    'CLAUDE_CONFIG_DIR': os.path.join(self.tmp, 'claude'), 'RLS_CLAUDE_USAGE_LEDGER': self.ledger}
        self.write_session('aaaa1111-0000', [
            line({'type': 'custom-title', 'customTitle': 'Old name'}),
            # streamed twice under one message id: only the last record counts
            assistant('m1', '2026-10-12T08:00:00Z', {**USAGE, 'output_tokens': 10}),
            assistant('m1', '2026-10-12T08:00:01Z', USAGE),
            line({'type': 'custom-title', 'customTitle': 'Webshop | Checkout'}),
        ])
        self.write_session('bbbb2222-0000', [
            assistant('m1', '2026-09-01T08:00:00Z', USAGE),
            line({'type': 'cost-state', 'totalCostUSD': 1.5}),
            line({'type': 'custom-title', 'customTitle': 'Sentry issues'}),
        ])
        self.write_session('cccc3333-0000', [
            assistant('m1', '2026-10-13T08:00:00Z', USAGE, 'claude-future-9'),
            line({'type': 'custom-title', 'customTitle': 'webshop | unpriced model'}),
        ])

    def write_session(self, sid, records, project='demo'):
        d = os.path.join(self.projects, project)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, f'{sid}.jsonl'), 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(''.join(records))

    def append(self, sid, text):
        with open(os.path.join(self.projects, 'demo', f'{sid}.jsonl'), 'a', encoding='utf-8', newline='\n') as fh:
            fh.write(text)

    def run_cli(self, *args, check=True):
        p = subprocess.run([sys.executable, '-m', 'rls_claude_usage', *args], cwd=ROOT, env=self.env,
                           capture_output=True, encoding='utf-8')
        if check and p.returncode:
            raise AssertionError(f'exit {p.returncode}: {p.stderr}')
        return p.stdout if check else p

    def fails(self, pattern, *args):
        p = self.run_cli(*args, check=False)
        self.assertEqual(p.returncode, 1)
        self.assertRegex(p.stderr, pattern)

    def json(self, *args):
        return json.loads(self.run_cli('list', '--json', *args))

    def ids(self, *args):
        return [s['id'][:4] for s in self.json(*args)]

    def test_cost_from_last_streamed_record_prefers_claude_code_figure(self):
        by_id = {s['id'][:4]: s for s in self.json('--all')}
        self.assertEqual(by_id['aaaa']['usd'], 0.024)
        self.assertEqual(by_id['aaaa']['source'], 'computed')
        self.assertEqual(by_id['bbbb']['usd'], 1.5)
        self.assertEqual(by_id['bbbb']['source'], 'claude-code')
        self.assertEqual(by_id['cccc']['unpricedModels'], ['claude-future-9'])
        self.assertEqual(by_id['cccc']['usd'], 0)

    def test_tag_is_title_before_bar_latest_rename_wins_case_insensitive(self):
        s = self.json('--all', '--tag', 'WEBSHOP')
        self.assertEqual([x['id'][:4] for x in s], ['cccc', 'aaaa'])
        self.assertEqual(s[1]['title'], 'Webshop | Checkout')
        self.assertEqual([x['tag'] for x in self.json('--all', '--tag', 'untagged')], [None])

    def test_summary_groups_by_tag_and_month(self):
        by_tag = json.loads(self.run_cli('summary', '--all', '--json'))
        self.assertEqual([[g['tag'], g['sessions']] for g in by_tag], [['(untagged)', 1], ['webshop', 2]])
        by_month = json.loads(self.run_cli('summary', '--all', '--by', 'month', '--json'))
        self.assertEqual([[g['month'], g['sessions']] for g in by_month], [['2026-09', 1], ['2026-10', 2]])

    def test_filters(self):
        self.assertEqual(self.ids('--all', '--search', 'sentry'), ['bbbb'])
        self.assertEqual(self.ids('--all', '--title', 'SENTRY'), ['bbbb'])
        self.assertEqual(self.json('--all', '--title', 'demo'), [], '--title ignores the project path')
        self.assertEqual(self.json('--all', '--title', 'aaaa'), [], '--title ignores the session id')
        self.assertEqual(self.ids('--since', '2026-10-13'), ['cccc'])
        self.assertEqual(self.ids('--until', '2026-09-30'), ['bbbb'])
        self.assertEqual(self.ids('--month', '2026-09'), ['bbbb'])
        self.assertEqual(self.ids('--session', 'aaaa'), ['aaaa'])

    def test_periods(self):
        self.write_session('dddd4444-0000', [assistant('m1', '2025-12-31T09:00:00Z', USAGE)])

        def ids(*args):
            return sorted(self.ids(*args))

        self.assertEqual(ids(), ['aaaa', 'cccc'], 'default: this month (2026-10)')
        self.assertEqual(ids('--this-month'), ['aaaa', 'cccc'])
        self.assertEqual(ids('--last-month'), ['bbbb'])
        self.assertEqual(ids('--month', '2025-12'), ['dddd'])
        self.assertEqual(ids('--this-year'), ['aaaa', 'bbbb', 'cccc'])
        self.assertEqual(ids('--last-year'), ['dddd'])
        self.assertEqual(ids('--year', '2025'), ['dddd'])
        self.assertEqual(ids('--last-12-months'), ['aaaa', 'bbbb', 'cccc', 'dddd'])
        self.assertEqual(ids('--all'), ['aaaa', 'bbbb', 'cccc', 'dddd'])
        self.assertEqual(ids('--session', 'dddd'), ['dddd'], 'an id lookup searches all history')
        self.assertRegex(self.run_cli('report'), r'Period 2026-10 \(this month\)')
        self.fails('pick one period', '--all', '--this-year')
        self.fails('pick one', '--all', '--since', '2026-01-01')

    def test_monthly(self):
        rows = json.loads(self.run_cli('summary', '--this-year', '--monthly', '--json'))
        self.assertEqual([[r['tag'], r['months']] for r in rows],
                         [['(untagged)', {'2026-09': 1.5}], ['webshop', {'2026-10': 0.024}]])
        out = self.run_cli('--this-year', '--monthly')
        self.assertRegex(out, re.compile(r'^tag\s+2026-01\s+.*2026-10\s+total$', re.M))
        self.assertNotIn('2026-11', out)
        self.assertRegex(out, re.compile(r'^webshop\s+(·\s+){9}0\.02\s+0\.02$', re.M))
        head = self.run_cli('summary', '--last-12-months', '--monthly', '--csv', '--by', 'project').split('\n')[0]
        self.assertRegex(head, r'^project,2025-11,.*,2026-10,total$')
        self.fails('needs a year-long period', '--last-month', '--monthly')
        self.fails('expected tag or project', '--all', '--monthly', '--by', 'day')

    def test_list_separates_days(self):
        self.write_session('dddd4444-0000', [assistant('m1', '2026-10-13T09:00:00Z', USAGE)])
        lines = [l for l in self.run_cli('list', '--all').split('\n') if re.match(r'^(\d{4}-|-+$)', l)]
        self.assertEqual(['---' if l.startswith('-') else l[:10] for l in lines],
                         ['2026-09-01', '---', '2026-10-12', '---', '2026-10-13', '2026-10-13'])

    def test_ledger_keeps_session_after_transcript_deleted(self):
        self.run_cli('sync')
        os.remove(os.path.join(self.projects, 'demo', 'bbbb2222-0000.jsonl'))
        self.assertIn('1 transcripts deleted by Claude Code', self.run_cli('report'))
        kept = self.json('--session', 'bbbb')
        self.assertEqual(kept[0]['usd'], 1.5)
        self.assertEqual(kept[0]['transcript'], 'gone')

    def test_changed_transcript_is_reread(self):
        self.run_cli('sync')
        self.assertIn('0 new, 0 updated', self.run_cli('sync'))
        self.append('aaaa1111-0000', line({'type': 'cost-state', 'totalCostUSD': 2}))
        self.assertIn('0 new, 1 updated', self.run_cli('sync'))
        self.assertEqual(self.json('--session', 'aaaa')[0]['source'], 'claude-code')

    def test_retag_survives_sync(self):
        self.run_cli('retag', 'bbbb', 'Website')
        self.append('bbbb2222-0000', line({'type': 'cost-state', 'totalCostUSD': 2}))
        self.assertEqual(self.json('--all', '--tag', 'website')[0]['usd'], 2)
        self.run_cli('retag', 'bbbb', '')
        self.assertIsNone(self.json('--session', 'bbbb')[0]['tag'])

    def test_subagents_add_to_session(self):
        sub = os.path.join(self.projects, 'demo', 'aaaa1111-0000', 'subagents')
        os.makedirs(sub)
        with open(os.path.join(sub, 'agent-1.jsonl'), 'w', encoding='utf-8') as fh:
            fh.write(assistant('s1', '2026-10-12T08:05:00Z', USAGE))
        s = self.json('--session', 'aaaa')[0]
        self.assertEqual(s['usd'], 0.048)
        self.assertEqual(s['subagentUsd'], 0.024)

    def test_csv(self):
        csv = self.run_cli('list', '--csv', '--session', 'aaaa')
        self.assertRegex(csv.split('\n')[1], r',Webshop,Webshop \| Checkout,')
        self.assertIn(',,Sentry issues,', self.run_cli('list', '--csv', '--session', 'bbbb'))
        self.assertEqual(len(self.run_cli('list', '--all', '--csv').strip().split('\n')), 4)

    def test_install_and_uninstall_hook_keep_other_settings(self):
        settings = os.path.join(self.tmp, 'claude', 'settings.json')
        old_node = 'node "C:/x/rls-claude-usage/bin/rls-claude-usage.mjs" sync --quiet'
        with open(settings, 'w', encoding='utf-8') as fh:
            json.dump({'model': 'opus', 'hooks': {'SessionEnd': [
                {'hooks': [{'type': 'command', 'command': 'other'}]},
                {'hooks': [{'type': 'command', 'command': old_node}]}]}}, fh)
        self.run_cli('install-hook')
        self.run_cli('install-hook')  # idempotent; replaces the old Node.js hook too

        def commands():
            with open(settings, encoding='utf-8') as fh:
                s = json.load(fh)
            return s, [h['command'] for g in s['hooks']['SessionEnd'] for h in g['hooks']]

        s, cmds = commands()
        self.assertEqual(len(cmds), 2)
        self.assertEqual(cmds[0], 'other')
        self.assertRegex(cmds[1], r'^".*python[^"]*" ".*rls_claude_usage/__main__\.py" sync --quiet$')
        self.assertEqual(s['model'], 'opus')
        self.run_cli('uninstall-hook')
        self.assertEqual(commands()[1], ['other'])

    def test_hook_command_runs_from_any_folder(self):
        self.run_cli('install-hook')
        hook = self.run_cli('where').split('hook         ')[1].strip()
        p = subprocess.run(hook.replace(' --quiet', ''), shell=True, cwd=self.tmp, env=self.env,
                           capture_output=True, encoding='utf-8')
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn('3 new', p.stdout)

    def test_sync_quiet_never_fails(self):
        os.makedirs(os.path.dirname(self.ledger))
        with open(self.ledger, 'w') as fh:
            fh.write('not json')
        self.assertEqual(self.run_cli('sync', '--quiet'), '')


if __name__ == '__main__':
    unittest.main()
