"""Codex's design review reader (hosts.codex.adapter.rollouts.agent_review, ADAPTER.agent_review): a
spawned kit-analyst thread's rollout, planted under a temp Codex home, read for its kit role and
final report; and through the guard's design-first, an approving Codex analyst report lets a source
write through while a flawed one is refused."""
import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

from hosts.codex.adapter import rollouts as R
from hosts.codex.adapter.host import ADAPTER
from kitlib.records import design_review as dr
from tests.guard import world as W
from tests.guard.claudehost import decide
from tests.guard.test_design_first import block
from tests.guard.world import event

try:
    from compression import zstd
except ImportError:
    zstd = None

TID = '01a0e473-c0c9-7c31-88b2-0f1276aa8352'
PARENT = '01a0e2bb-381d-70f1-ac44-6834d8938590'
NEEDS_ZSTD = unittest.skipIf(zstd is None, 'compression.zstd is Python 3.14+')


def meta(tid=TID, role='kit-analyst', source='subagent', spawn_role=None):
    payload = {'id': tid, 'thread_source': source}
    if role is not None:
        payload['agent_role'] = role
        payload['source'] = {'subagent': {'thread_spawn': {'parent_thread_id': PARENT,
                                                           'agent_role': spawn_role or role}}}
    return {'timestamp': '2026-12-02T08:00:00Z', 'type': 'session_meta', 'payload': payload}


def done(text):
    return {'type': 'event_msg', 'payload': {'type': 'task_complete', 'turn_id': 't',
                                             'last_agent_message': text}}


def lines(*reports, **kw):
    recs = [meta(**kw), {'type': 'response_item', 'payload': {'type': 'message', 'role': 'user'}}]
    recs += [done(r) for r in reports]
    return ''.join(json.dumps(r) + '\n' for r in recs)


def plant(home, text, tid=TID, zst=False, raw=None, day=('2026', '12', '02')):
    """The rollout of `tid` under `<home>/.codex/sessions/<day>`: `text`, compressed when `zst`, or
    the bytes `raw` as they are. Its path."""
    folder = os.path.join(home, '.codex', 'sessions', *day)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, 'rollout-2026-12-02T08-00-00-%s%s' % (tid, R.ZST if zst else R.PLAIN))
    data = raw if raw is not None else text.encode('utf-8')
    if zst and raw is None:
        data = zstd.compress(data)
    with open(path, 'wb') as f:
        f.write(data)
    return path


class Reader(unittest.TestCase):

    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home, True)

    def read(self, rid=TID, environ=None):
        return R.agent_review(rid, {} if environ is None else environ, self.home)

    def test_contract_rows_on_a_plain_rollout(self):
        self.assertIsNone(self.read('a1b2c3d4e5f60718a'))           # a Claude agent id
        self.assertIsNone(self.read(TID.upper()))
        self.assertEqual(self.read(), (False, None, None))
        plant(self.home, lines('first', 'Design: APPROVE'))
        self.assertEqual(self.read(' %s\n' % TID), (True, 'analyst', 'Design: APPROVE'))

    def test_unreadable_rollouts_fail_closed(self):
        rows = [
            ('a cut task_complete line', lines('Design: APPROVE') + '{"type":"event_msg","payload":{"type":"task_complete"'),
            ('no session_meta first', json.dumps(done('Design: APPROVE')) + '\n'),
            ('another thread\'s meta', lines('Design: APPROVE', tid=PARENT)),
            ('not UTF-8', None),
        ]
        for name, text in rows:
            with self.subTest(name):
                shutil.rmtree(os.path.join(self.home, '.codex'), True)
                plant(self.home, text, raw=b'\xff\xfe' if text is None else None)
                self.assertEqual(self.read(), (True, None, None))
        with self.subTest('two rollouts'):
            plant(self.home, lines('x'), day=('2026', '12', '01'))
            self.assertEqual(self.read(), (True, None, None))

    def test_a_cut_line_without_task_complete_is_not_read(self):
        plant(self.home, lines('Design: APPROVE') + '{"type":"response_item","payl')
        self.assertEqual(self.read(), (True, 'analyst', 'Design: APPROVE'))

    def test_no_report_reads_as_empty(self):
        plant(self.home, lines())
        self.assertEqual(self.read(), (True, 'analyst', ''))

    def test_the_type_needs_matching_spawn_provenance_and_a_kit_role(self):
        rows = [
            ('a root thread', dict(source='vscode')),
            ('no agent_role', dict(role=None)),
            ('a different spawn role', dict(spawn_role='kit-worker')),
            ('no kit role', dict(role='researcher')),
        ]
        for name, kw in rows:
            with self.subTest(name):
                shutil.rmtree(os.path.join(self.home, '.codex'), True)
                plant(self.home, lines('Design: APPROVE', **kw))
                self.assertEqual(self.read(), (True, None, 'Design: APPROVE'))

    def test_codex_home_in_the_environment_comes_before_home(self):
        other = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, other, True)
        plant(self.home, lines('from home'))
        plant(other, lines('from CODEX_HOME'))
        self.assertEqual(self.read(environ={'CODEX_HOME': os.path.join(other, '.codex')}),
                         (True, 'analyst', 'from CODEX_HOME'))

    def test_a_compressed_rollout_with_no_zstd_module_fails_closed(self):
        plant(self.home, None, zst=True, raw=b'(\xb5/\xfd any frame')
        # both: `compression` already holds `zstd` as an attribute once this file imported it, and a
        # from-import takes that attribute without looking at sys.modules['compression.zstd']
        with mock.patch.dict(sys.modules, {'compression': None, 'compression.zstd': None}):
            self.assertEqual(self.read(), (True, None, None))

    @NEEDS_ZSTD
    def test_a_compressed_rollout_reads_and_a_partial_frame_fails_closed(self):
        path = plant(self.home, lines('Design: APPROVE'), zst=True)
        self.assertEqual(self.read(), (True, 'analyst', 'Design: APPROVE'))
        with open(path, 'rb') as f:
            data = f.read()
        with open(path, 'wb') as f:
            f.write(data[:len(data) // 2])
        self.assertEqual(self.read(), (True, None, None))


class DesignFirstOnCodex(unittest.TestCase):
    """The record's Done when: an approving Codex analyst report passes design-first, a flawed one is
    refused, read through ADAPTER.agent_review."""

    def setUp(self):
        self.w = W.World()
        self.addCleanup(self.w.cleanup)
        self.git_dir = os.path.join(self.w.main, '.git', 'worktrees', 'wt')
        self.w.approve_wt = False
        os.makedirs(self.git_dir)
        os.makedirs(os.path.join(self.w.wt, 'pkg'))
        self.design = os.path.join(self.w.temp, 'design.md')
        with open(self.design, 'wb') as f:
            f.write(b'# the design\n')
        self.sha = hashlib.sha256(b'# the design\n').hexdigest()
        with open(os.path.join(self.git_dir, dr.POINTER), 'w', encoding='utf-8') as f:
            f.write(TID + '\n')

    def write(self, report, **kw):
        shutil.rmtree(os.path.join(self.w.home, '.codex'), True)
        plant(self.w.home, lines(report, **kw))
        ctx = self.w.ctx(environ={})
        ctx.review = ADAPTER.agent_review
        return decide(event('Write', {'file_path': os.path.join(self.w.wt, 'pkg', 'new.py'), 'content': 'x'},
                            self.w.wt, True), ctx)

    def test_an_approving_codex_analyst_passes_and_a_flawed_report_is_refused(self):
        line = 'Design-file: %s sha256:%s' % (self.design, self.sha)
        rows = [
            ('REVISE', block(file_line=line, design='REVISE'), {}),
            ('a non-analyst role', block(file_line=line), dict(role='kit-worker')),
            ('a hand-started thread', block(file_line=line), dict(source='vscode')),
        ]
        for name, report, kw in rows:
            with self.subTest(name):
                d = self.write(report, **kw)
                self.assertIsNotNone(d)
                self.assertEqual((d.verdict, d.rule), ('deny', 'design-first'), d.reason)
                self.assertIsNone(dr.read_pass(self.git_dir))
        d = self.write(block(file_line=line))
        self.assertIsNone(d, d and d.reason)
        self.assertEqual(dr.read_pass(self.git_dir)['reviewer'], TID)


if __name__ == '__main__':
    unittest.main()
