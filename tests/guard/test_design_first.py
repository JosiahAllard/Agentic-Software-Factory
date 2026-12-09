"""Design before source (docs/guard-rules.md `design-first`): in a linked worktree, a source write, to a new file or an
existing one, passes only when the pointer kit-design-review names an analyst whose final report approves the branch
and the design file's current hash (checks a-i). A pass is kept
in kit-design-pass, so a later write reads no transcript. A test or a doc write is not held, and neither is the
coordinator's own session. A branch that holds a design pull (`design:`) is held until it claims the scope, read from
the store on a pass-cache miss only; a branch whose record carries a design approval (`design_by`) is decided by the
record, not the pointer: it passes while the record's `## Design` is the text approved. Transcripts are planted under
the world's temp home and read by the Claude reader."""
import hashlib
import os
import shutil
import unittest
from unittest import mock

from hosts.claude.adapter import agent_models
from kitlib.guard import context
from kitlib.backlog import opener
from kitlib.guard.design_first import DESIGN_FIRST_INSTEAD, DESIGN_PULL_INSTEAD, DESIGN_RECORD_INSTEAD
from kitlib.landing import verdicts
from kitlib.records import design_review as dr
from tests.landing.test_reviewer_verdict import handback_turn, plant

from . import world as W
from .claudehost import decide
from .world import event

RULE = 'design-first'
AID = 'a1b2c3d4e5f60718a'                   # the analyst who reviewed the design
BUILDER = 'a0335183081908f5a'               # world.event's subagent id
ALL_PASS = ', '.join('%s PASS' % c for c in verdicts.DESIGN_CHECKS)


def block(branch='kit/wt', checks=ALL_PASS, file_line='', design='APPROVE'):
    return 'Branch: %s\nChecks: %s\n%s\nDesign: %s\n' % (branch, checks, file_line, design)


class DesignFirst(unittest.TestCase):

    def setUp(self):
        self.w = W.World()
        self.addCleanup(self.w.cleanup)
        self.git_dir = os.path.join(self.w.main, '.git', 'worktrees', 'wt')
        self.w.approve_wt = False               # the world's worktree comes approved
        os.makedirs(self.git_dir)
        os.makedirs(os.path.join(self.w.wt, 'pkg'))
        with open(os.path.join(self.w.wt, 'pkg', 'old.py'), 'w', encoding='utf-8') as f:
            f.write('x = 1\n')
        self.design = os.path.join(self.w.temp, 'design.md')
        self.write_design('# the design\n')
        self.calls = []
        self.instead = DESIGN_FIRST_INSTEAD % os.path.join(self.git_dir, dr.POINTER).replace('\\', '/')

    def write_design(self, text):
        with open(self.design, 'w', encoding='utf-8') as f:
            f.write(text)
        with open(self.design, 'rb') as f:
            self.sha = hashlib.sha256(f.read()).hexdigest()

    def file_line(self, path=None, sha=None):
        return 'Design-file: %s sha256:%s' % (path or self.design, sha or self.sha)

    def review(self, rid=AID, text=None, role='pm-kit:analyst'):
        """The analyst `rid`'s transcript, its final report `text` (default: an approving block for kit/wt)."""
        plant(self.w.home, rid, handback_turn(text if text is not None else block(file_line=self.file_line())),
              role=role)

    def point(self, text=AID):
        with open(os.path.join(self.git_dir, dr.POINTER), 'w', encoding='utf-8') as f:
            f.write(text)

    def reader(self):
        def read(rid, environ=None, home=None):
            self.calls.append(rid)
            return agent_models.agent_review(rid, environ, home)
        return read

    def write(self, *parts, env=None, sub=True, review=True):
        ev = event('Write', {'file_path': os.path.join(self.w.wt, *parts), 'content': 'x'}, self.w.wt, sub)
        ctx = self.w.ctx(environ=env or {})
        if review:
            ctx.review = self.reader
        return decide(ev, ctx)

    def refused(self, d):
        self.assertIsNotNone(d)
        self.assertEqual((d.verdict, d.rule, d.instead), ('deny', RULE, self.instead), d.reason)

    def passed(self, d):
        self.assertIsNone(d, d and d.reason)

    def test_an_approving_review_lets_a_source_write_through(self):
        for parts in (('pkg', 'new.py'), ('pkg', 'old.py')):
            self.refused(self.write(*parts))
        self.review()
        self.point(' %s\n' % AID)
        for parts in (('pkg', 'new.py'), ('pkg', 'old.py')):
            self.passed(self.write(*parts))
        self.assertEqual(dr.read_pass(self.git_dir),
                         {'reviewer': AID, 'branch': 'kit/wt', 'file': self.design, 'sha256': self.sha})

    def test_a_detached_head_is_refused_though_its_branch_has_an_approval(self):
        W.World.approve(self.git_dir, 'kit/wt')
        self.passed(self.write('pkg', 'new.py'))
        self.w.git.current_branch = lambda cwd: ('', None)
        self.refused(self.write('pkg', 'new.py'))
        del self.w.git.current_branch

    def test_each_flaw_blocks_the_write(self):
        session = '9f1c2a3b-0000-4000-8000-000000000001'
        unc = '\\\\server\\share\\design.md'
        rows = [
            ('a FAIL check', AID, block(checks=ALL_PASS.replace('scope PASS', 'scope FAIL'),
                                         file_line=self.file_line()), 'pm-kit:analyst'),
            ('an N/A check', AID, block(checks=ALL_PASS.replace('size PASS', 'size N/A'),
                                         file_line=self.file_line()), 'pm-kit:analyst'),
            ('a missing id', AID, block(checks=ALL_PASS.replace(', layering PASS', ''),
                                         file_line=self.file_line()), 'pm-kit:analyst'),
            ('REVISE', AID, block(file_line=self.file_line(), design='REVISE'), 'pm-kit:analyst'),
            ('a wrong-branch block', AID, block(branch='kit/other', file_line=self.file_line()), 'pm-kit:analyst'),
            ('two blocks', AID, block(file_line=self.file_line()) * 2, 'pm-kit:analyst'),
            ('a stale hash', AID, block(file_line=self.file_line(sha='0' * 64)), 'pm-kit:analyst'),
            ('a gone design file', AID, block(file_line=self.file_line(os.path.join(self.w.temp, 'gone.md'))),
             'pm-kit:analyst'),
            ('a relative path', AID, block(file_line=self.file_line('design.md')), 'pm-kit:analyst'),
            ('a UNC path', AID, block(file_line=self.file_line(unc)), 'pm-kit:analyst'),
            ('no Design-file line', AID, block(), 'pm-kit:analyst'),
            ('a UUID session id (the coordinator)', session, None, None),
            ('the builder\'s own id', BUILDER, block(file_line=self.file_line()), 'pm-kit:analyst'),
            ('a non-analyst type', AID, block(file_line=self.file_line()), 'pm-kit:senior-worker'),
            ('no meta file', AID, block(file_line=self.file_line()), None),
            ('no transcript', 'a9999999999999999', None, None),
            ('a missing pointer', None, None, None),
            ('an empty pointer', ' \n', None, None),
            ('two tokens', '%s %s' % (AID, AID), None, None),
        ]
        for name, rid, text, role in rows:
            with self.subTest(name):
                self.reset()
                if text is not None:
                    self.review(rid, text, role)
                if rid is not None:
                    self.point(rid)
                self.refused(self.write('pkg', 'new.py'))
                self.assertIsNone(dr.read_pass(self.git_dir))
        with self.subTest('unreadable'):
            self.reset()
            os.makedirs(os.path.join(self.w.home, '.claude', 'projects', 'Q--repo', 'sess-1', 'subagents',
                                     'agent-%s.jsonl' % AID))
            self.point()
            self.refused(self.write('pkg', 'new.py'))
        with self.subTest('no review reader'):
            self.reset()
            self.review()
            self.point()
            d = self.write('pkg', 'new.py', review=False)
            self.refused(d)
            self.assertIn('no design review reader', d.reason)

    def reset(self):
        for p in (os.path.join(self.w.home, '.claude'), os.path.join(self.git_dir, dr.POINTER),
                  os.path.join(self.git_dir, dr.PASS_FILE)):
            if os.path.isdir(p):
                shutil.rmtree(p)
            elif os.path.exists(p):
                os.remove(p)

    def test_one_reader_call_per_reviewer_and_design_hash(self):
        self.review()
        self.point()
        for _ in range(3):
            self.passed(self.write('pkg', 'new.py'))
        self.assertEqual(self.calls, [AID])
        self.write_design('# the design, edited\n')
        self.refused(self.write('pkg', 'new.py'))
        self.assertEqual(self.calls, [AID, AID])
        other = 'a2222222222222222'
        self.review(other, block(file_line=self.file_line()))
        self.point(other)
        self.passed(self.write('pkg', 'new.py'))
        self.passed(self.write('pkg', 'new.py'))
        self.assertEqual(self.calls, [AID, AID, other])

    def test_a_pass_record_that_does_not_match_is_judged_afresh(self):
        self.review()
        self.point()
        for name, over in (('another reviewer', {'reviewer': 'a2222222222222222'}),
                           ('another branch', {'branch': 'kit/other'}), ('another hash', {'sha256': '0' * 64})):
            with self.subTest(name):
                self.calls[:] = []
                record = {'reviewer': AID, 'branch': 'kit/wt', 'file': self.design, 'sha256': self.sha}
                record.update(over)
                dr.write_pass(self.git_dir, *(record[k] for k in dr.PASS_KEYS))
                self.passed(self.write('pkg', 'new.py'))
                self.assertEqual(self.calls, [AID])

    def test_a_matching_pass_record_does_not_pass_its_own_reviewer(self):
        dr.write_pass(self.git_dir, BUILDER, 'kit/wt', self.design, self.sha)
        self.point(BUILDER)
        self.refused(self.write('pkg', 'new.py'))

    def test_a_design_pull_holds_source_until_the_branch_claims_it(self):
        self.review()
        self.point()
        seen = []

        def pulls(root, branch):
            seen.append((root, branch))
            return self.held
        with mock.patch.object(opener, 'branch_designs', pulls):
            self.held = ([('FOO', True, None, False)], None)
            d = self.write('pkg', 'new.py')
            self.assertEqual((d.verdict, d.rule, d.instead), ('deny', RULE, DESIGN_PULL_INSTEAD % 'FOO'), d.reason)
            self.assertIn('holds FOO as a design pull', d.reason)
            self.assertEqual(seen, [(self.w.wt, 'kit/wt')])
            self.assertIsNone(dr.read_pass(self.git_dir))
            self.passed(self.write('tests', 'test_new.py'))
            self.held = (None, 'the store cannot be read')      # the pointer's judgement still decides
            self.passed(self.write('pkg', 'new.py'))
            self.assertIsNotNone(dr.read_pass(self.git_dir))
            self.held = ([('FOO', True, None, False)], None)
            self.passed(self.write('pkg', 'new.py'))            # a cached pass reads no store (a known limit)
            self.assertEqual(len(seen), 2)
            os.remove(os.path.join(self.git_dir, dr.PASS_FILE))
            self.held = ([], None)
            self.passed(self.write('pkg', 'new.py'))

    def designs(self, rows):
        """opener.branch_designs mocked to give `rows` for the world's worktree and branch."""
        def read(root, branch):
            self.assertEqual((root, branch), (self.w.wt, 'kit/wt'))
            return rows, None
        return mock.patch.object(opener, 'branch_designs', read)

    def test_a_record_approval_passes_with_no_pointer_and_writes_no_pass(self):
        with self.designs([('FOO', False, AID, True), ('BAR', False, AID, True)]):
            self.passed(self.write('pkg', 'new.py'))
        self.assertEqual(self.calls, [])
        self.assertIsNone(dr.read_pass(self.git_dir))

    def record_refused(self, d, rid):
        """Refused by the record `rid`'s approval, sent to publish onto it again, never to the pointer."""
        self.assertIsNotNone(d)
        self.assertEqual((d.verdict, d.rule, d.instead), ('deny', RULE, DESIGN_RECORD_INSTEAD % ((rid,) * 3)),
                         d.reason)
        self.assertEqual(self.calls, [])
        self.assertIsNone(dr.read_pass(self.git_dir))

    def test_a_stale_design_section_is_refused_though_the_pointer_approves(self):
        self.review()
        self.point()
        with self.designs([('BAR', False, AID, True), ('FOO', False, AID, False)]):
            d = self.write('pkg', 'new.py')
        self.record_refused(d, 'FOO')
        self.assertIn('the `## Design` of FOO is not the design its review approved', d.reason)

    def test_a_record_approved_by_the_writing_agent_is_refused(self):
        """check (e) of the pointer path: no agent approves its own design."""
        self.review()
        self.point()
        with self.designs([('BAR', False, AID, True), ('FOO', False, BUILDER, True)]):
            d = self.write('pkg', 'new.py')
        self.record_refused(d, 'FOO')
        self.assertIn('the design review of FOO (`design_by`) is %s, the agent writing' % BUILDER, d.reason)

    def test_with_no_approval_on_the_record_the_pointer_decides(self):
        """A regression guard: a held record with no `design_by` leaves the pointer's judgement as it was."""
        with self.designs([]):
            self.refused(self.write('pkg', 'new.py'))
            self.review()
            self.point()
            self.passed(self.write('pkg', 'new.py'))
        self.assertEqual(self.calls, [AID])

    def test_a_test_or_a_doc_is_written_before_it(self):
        for parts in (('tests', 'test_new.py'), ('pkg', 'test_old.py'), ('src', 'test', 'X.java'),
                      ('README.md',), ('docs', 'guide.txt')):
            self.passed(self.write(*parts))

    def test_interpreter_code_is_not_judged_a_write_of_its_folder_but_real_writes_are(self):
        t, wt, kit = W.fwd(self.w.temp), W.fwd(self.w.wt), W.fwd(self.w.kit_dir)
        wait = ('cd %s && for i in $(seq 1 55); do [ -f %s/mod2.log ] && grep -qE "BUILD (SUCCESSFUL|FAILED)" %s/mod2.log '
                '&& break; python -c "import time;time.sleep(10)"; done; grep -E "FAILED|BUILD|tests completed" '
                '%s/mod1.log %s/mod2.log' % (wt, t, t, t, t))
        passes = [W.bash(c, self.w.wt, sub=True) for c in (
            wait, 'python -c "import time;time.sleep(10)"', 'python - <<EOF\nprint(1)\nEOF', 'node -e "1"', 'ruby -e 1',
            'perl -e 1', 'ls | xargs python -c "print(1)"', 'python %s/gen.py' % t, 'bash %s/wait.sh' % t)]
        passes += [W.ps("python %s/gen.py ''" % t, self.w.wt, sub=True),
                   W.ps("Start-Process python -ArgumentList '%s/gen.py' -WorkingDirectory '%s'" % (t, wt), self.w.main,
                        sub=True),
                   W.ps("python %s/tools/backlog.py -C '%s' show x -m ''" % (kit, wt), self.w.main, sub=True)]
        for ev in passes:
            with self.subTest(ev['tool_input']['command']):
                self.passed(decide(ev, self.w.ctx()))
        for c in ('echo x > pkg.py', 'tar -xf %s/a.tar' % t, 'ls | xargs sed -i s/a/b/',
                  'ls | xargs perl -pi -e s/a/b/', 'ls | xargs ruby -i -e 1', 'ls | xargs node -e 1'):
            with self.subTest(c):
                self.refused(decide(W.bash(c, self.w.wt, sub=True), self.w.ctx()))

    def test_a_coordinator_session_passes_and_a_topic_session_is_held(self):
        self.passed(self.write('pkg', 'new.py', env={context.ROLE_ENV: 'coordinator'}, sub=False))
        self.refused(self.write('pkg', 'new.py', env={context.ROLE_ENV: 'topic'}, sub=False))

    def test_a_doc_path_that_links_out_of_the_worktree_is_source(self):
        os.makedirs(os.path.join(self.w.wt, 'docs'))
        try:
            import _winapi
            _winapi.CreateJunction(self.w.temp, os.path.join(self.w.wt, 'docs', 'ext'))
        except (ImportError, AttributeError, OSError):
            try:
                os.symlink(self.w.temp, os.path.join(self.w.wt, 'docs', 'ext'), target_is_directory=True)
            except (OSError, NotImplementedError) as e:
                self.skipTest('no junction or symlink: %s' % e)
        self.refused(self.write('docs', 'ext', 'x.md'))


if __name__ == '__main__':
    unittest.main()
