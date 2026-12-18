"""kitlib.landing.verdicts: the verdict queue on the scratch repository of tests/gate/fixtures.py
GateRepoCase."""
import contextlib
import json
import os
import threading
import time
import unittest
from unittest import mock

from kitlib.backlog import opener, plan_claim, policy
from kitlib.landing import verdicts as V
from kitlib.records import verdict_entry as VE
from tests.backlog.helpers import TODAY, live_store, priced
from tests.gate.fixtures import GateRepoCase
from tests.platforms import windows_only


def given(branch, tip, base='0' * 10, **over):
    """An entry as the coordinator states it."""
    e = {'branch': branch, 'tip': tip, 'verdict': 'LAND', 'risk': 'Low', 'reviewer': 'reviewer',
         'reviewer_model': 'opus', 'reviewer_id': 'agent-r1', 'author': 'Kit Test / worker',
         'range': '%s..%s' % (base, tip[:10]), 'session': 'coord-1', 'records': ['EX-1']}
    e.update(over)
    return e


class Check(unittest.TestCase):
    def test_a_reviewer_that_names_no_agent_type_is_refused(self):
        tip = 'a' * 40
        for reviewer in ('pm-kit:', ' / ', ':', ', ;', 'pm-kit: / other:'):
            for stored in (False, True):
                e = given('kit/a', tip, reviewer=reviewer)
                if stored:
                    e.update(queued_utc='2026-01-01T00:00:00Z', state=VE.QUEUED, last_result=None)
                with self.subTest(reviewer=reviewer, stored=stored):
                    self.assertIn('reviewer names no agent type', VE.check(e, stored=stored) or '')
        for reviewer in ('pm-kit:analyst', 'reviewer', 'pm-kit: / analyst'):
            with self.subTest(reviewer=reviewer):
                self.assertIsNone(VE.check(given('kit/a', tip, reviewer=reviewer), stored=False))


class SelfReviewWhy(unittest.TestCase):
    """A verdict of any risk the queueing coordinator reviewed itself is refused (verdicts.
    self_review_why); one by another reviewer is not."""

    def test_a_coordinator_self_review_of_any_risk_is_refused_with_the_instead_line(self):
        tip = 'a' * 40
        for risk in VE.RISKS:
            for over in ({'reviewer_id': 'coord-1'}, {'reviewer_id': ' Coord-1 '},
                         {'reviewer_id': 'agent-x / coord-1'},
                         {'session': ' Coord-1 ', 'reviewer_id': 'coord-1'},
                         {'reviewer': 'pm-kit:coordinator'}, {'reviewer': 'Coordinator'},
                         {'reviewer': 'kit-coordinator'}, {'reviewer': 'pm-kit:analyst / pm-kit:coordinator'},
                         {'reviewer': 'pm-kit:coordinator', 'reviewer_id': 'coord-1'}):
                with self.subTest(risk=risk, **over):
                    why = V.self_review_why(given('kit/a', tip, risk=risk, **over))
                    self.assertIn('a verdict needs a reviewer other than the coordinator', why or '')
                    self.assertEqual(why.splitlines()[-1], V.SELF_REVIEW_INSTEAD)
                    self.assertIn('--reviewer pm-kit:analyst --reviewer-id <its agent id>', why)

    def test_another_reviewer_stays_allowed(self):
        tip = 'a' * 40
        for risk in VE.RISKS:
            for over in ({}, {'reviewer': 'pm-kit:analyst', 'reviewer_id': 'agent-a7'},
                         {'reviewer_id': 'coord-10'}, {'reviewer': 'pm-kit:coordinators-helper'}):
                with self.subTest(risk=risk, **over):
                    self.assertIsNone(V.self_review_why(given('kit/a', tip, risk=risk, **over)))


class TwoReviewers(unittest.TestCase):
    """A review plus a separate architecture check (skill branch-review, step 3): one verdict names
    both ids and the one model they both ran on; reviewers on two models, or a SEND BACK from
    either, refuse it, and the refusal names only the reviewer to redo."""
    TIERS = ({'opus'}, {'haiku', 'sonnet'}, None)

    def setUp(self):
        p = mock.patch('kitlib.landing.verdicts.tier_models', return_value=self.TIERS)
        p.start()
        self.addCleanup(p.stop)
        self.entry = given('kit/a', 'a' * 40, risk='High', reviewer='pm-kit:analyst',
                           reviewer_id='agent-r1,agent-arch')

    def mismatch(self, models):
        return V.model_mismatch_why(self.entry, V.seen_models(self.entry, models.get))

    def test_both_on_the_verdicts_model_are_queued(self):
        self.assertIsNone(self.mismatch({'agent-r1': ['claude-opus-5-5'],
                                         'agent-arch': ['claude-opus-5-5']}))
        self.assertIsNone(V.tier_why(self.entry, True, lambda: self.TIERS))
        said = {'agent-r1': (True, 'LAND', ''), 'agent-arch': (True, 'LAND WITH FOLLOW-UP', '')}
        self.assertIsNone(V.reviewer_verdict_why(self.entry, V.seen_verdicts(self.entry, said.get)))

    def test_the_architecture_reviewer_on_another_model_is_named_alone(self):
        why = self.mismatch({'agent-r1': ['claude-opus-5-5'], 'agent-arch': ['claude-sonnet-5-5']})
        self.assertIn('the reviewer agent-arch ran on claude-sonnet-5-5', why or '')
        self.assertNotIn('agent-r1 ran', why)
        self.assertIn('dispatch a fresh analyst with model opus in place of the reviewer agent-arch '
                      '(one --reviewer-model covers every --reviewer-id)', why)

    def test_a_send_back_from_the_architecture_reviewer_refuses_it(self):
        said = {'agent-r1': (True, 'LAND', ''), 'agent-arch': (True, 'SEND BACK', '')}
        why = V.reviewer_verdict_why(self.entry, V.seen_verdicts(self.entry, said.get))
        self.assertIn('the reviewer agent-arch said SEND BACK', why or '')
        self.assertNotIn('agent-r1 said', why)


ALL_CODE = 'Checks: ' + ', '.join('%s PASS' % c for c in V.CODE_CHECKS)
ALL_DESIGN = 'Checks: ' + ', '.join('%s PASS' % c for c in V.DESIGN_CHECKS)


class ReportLines(unittest.TestCase):
    """The `Checks:`, `Done-when:` and `Design:` lines of a reviewer's final report, and the
    refusals add() makes from them, the follow-ups and a new source's design review."""

    def test_checks_of_reads_the_last_checks_line(self):
        cases = [
            ('Checks: scope PASS, tests FAIL; home N/A', {'scope': 'PASS', 'tests': 'FAIL',
                                                         'home': 'N/A'}),
            ('**Checks:** `scope pass`, done-when: fail', {'scope': 'PASS', 'done-when': 'FAIL'}),
            ('Checks: scope PASS\nChecks: tests PASS', {'tests': 'PASS'}),
            ('Checks: scope maybe, tests PASS', {'scope': 'maybe', 'tests': 'PASS'}),   # a bad state as written
            ('Checks: layering PASS (PASS conditional on 1, 2)', {'layering': 'PASS (PASS conditional on 1'}),
            ('Checks: Scope **PASS**, layering PASS.', {'scope': '**PASS', 'layering': 'PASS'}),
            ('Checks: reuse FAIL, reuse PASS', {'reuse': ('FAIL', 'PASS')}),        # an id given twice
            ('The checks: scope PASS', None),                          # not at the line start
            ('', None),
        ]
        for text, want in cases:
            self.assertEqual(V.checks_of(text), want, text)

    def test_unmet_and_design_lines(self):
        text = ('Done-when: X-1 (a) MET - test_a\nDone-when: X-1 (b) UNMET - no test\n'
                'Done-when: X-1 (c) met, not unmetered\n'
                'Done-when: X-1 (d) MET - was UNMET until the fix\n'
                'Done-when: X-MET-2 (a) UNMET - an id holding the word does not count\n'
                '- **Done-when:** my earlier UNMET item is now MET.\n'
                'Done-when: X-1 (unmet input refused) MET - test_e\n'
                'Done-when: X-1 (a) now holds (test_b) unmet before, met now\n'
                '- **Done-when:** X-2 (a) **UNMET** - no test\n'
                'done-when: x-3 (a) unmet\n'
                'Done-when: unmet - no id\n'    # the status lookbehind: else id `un`, status `met`
                'Done-when: X-1 (b): UNMET - colon after the item\n'
                'Done-when: X-1 — UNMET\n'
                'Done-when: X-1 (item (b) part) UNMET\n'
                'Done-when: EX-1: (a) UNMET\n'
                'Done-when: EX-1 - (a) UNMET\n')
        self.assertEqual(V.unmet_lines(text), [
            'Done-when: X-1 (b) UNMET - no test',
            'Done-when: X-MET-2 (a) UNMET - an id holding the word does not count',
            '- **Done-when:** X-2 (a) **UNMET** - no test',
            'done-when: x-3 (a) unmet',
            'Done-when: unmet - no id',
            'Done-when: X-1 (b): UNMET - colon after the item',
            'Done-when: X-1 — UNMET',
            'Done-when: X-1 (item (b) part) UNMET',
            'Done-when: EX-1: (a) UNMET',
            'Done-when: EX-1 - (a) UNMET'])
        for text, want in (('Design: APPROVE', 'APPROVE'), ('**Design:** revise', 'REVISE'),
                           ('Design: APPROVE\nDesign: maybe', None), ('', None)):
            self.assertEqual(V.design_of(text), want, text)

    def test_checks_why_needs_every_code_id(self):
        e = given('kit/a', 'a' * 40)
        self.assertIsNone(V.checks_why(e, {'r1': (True, 'LAND', ALL_CODE)}))
        self.assertIsNone(V.checks_why(e, {'r1': (False, None, None), 'r2': (True, 'unread', None)}))
        why = V.checks_why(e, {'r1': (True, 'LAND', 'Verdict: LAND')})
        self.assertIn('the reviewer r1 gave no Checks: line (its final report)', why)
        self.assertIsNone(V.checks_why(e, {'r1': (True, 'LAND', ALL_CODE.replace('copies PASS', 'copies FAIL'))}))
        for old, new, want in (
                (', layering PASS', '', 'layering missing'),
                ('layering PASS', 'layering N/A (tip 4e5d3b9003)',          # the kit's observed tail
                 "layering: state 'N/A (tip 4e5d3b9003)' is not PASS, FAIL or N/A"),
                ('layering PASS', 'layering PASS (PASS conditional on FIX-HERE 1, 2)',
                 "layering: state 'PASS (PASS conditional on FIX-HERE 1' is not PASS, FAIL or N/A"),
                ('scope PASS', 'scope FAIL, scope PASS', 'scope is given 2 times (FAIL, PASS)')):
            why = V.checks_why(e, {'r1': (True, 'LAND', ALL_CODE.replace(old, new))}) or ''
            self.assertIn("the reviewer r1's Checks: line has %s;" % want, why)
            self.assertIn('\nInstead: resume the reviewer r1', why)

    def test_done_when_why_refuses_a_plain_land_over_unmet(self):
        unmet = ALL_CODE + '\nDone-when: X-1 (b) UNMET - no test'
        failed = ALL_CODE.replace('done-when PASS', 'done-when FAIL')
        for report in (unmet, failed):
            why = V.done_when_why(given('kit/a', 'a' * 40, verdict='LAND'),
                                  {'r1': (True, 'LAND', report)})
            self.assertIn('--verdict LAND, but the reviewer r1', why or '')
            self.assertIn('\nInstead: queue it with --verdict "LAND WITH FOLLOW-UP" --follow-up <ID>',
                          why)
            self.assertIsNone(V.done_when_why(given('kit/a', 'a' * 40,
                                                    verdict='LAND WITH FOLLOW-UP'),
                                              {'r1': (True, 'LAND', report)}))

    def test_follow_up_why_needs_an_open_record(self):
        fu = given('kit/a', 'a' * 40, verdict='LAND WITH FOLLOW-UP', records=['EX-1'])
        self.assertIsNone(V.follow_up_why(fu, {'EX-9': ('parked', True, None)}))
        cases = [
            ({}, 'names no --follow-up'),
            ({'EX-9': (None, False, None)},
             '--follow-up EX-9 is no open record in the store (none of that id)'),
            ({'EX-9': ('closed', False, None)},
             '--follow-up EX-9 is no open record in the store (state: closed)'),
            ({'EX-1': ('open', True, None)},
             '--follow-up EX-1 is a record this branch carries (--record), and its landing does '
             'not release it'),
        ]
        for follow_ups, want in cases:
            why = V.follow_up_why(fu, follow_ups) or ''
            self.assertIn(want, why, follow_ups)
            self.assertIn('\nInstead: file the follow-up (backlog.py add)', why)
        land = given('kit/a', 'a' * 40, verdict='LAND')
        self.assertIsNone(V.follow_up_why(land, {}))
        self.assertIn('--follow-up goes with --verdict "LAND WITH FOLLOW-UP"',
                      V.follow_up_why(land, {'EX-9': ('open', True, None)}) or '')

    def test_follow_up_why_refuses_a_record_the_landing_closes(self):
        """The observed failure: the follow-up named the branch's own pulled record, and with no
        Part-of line its landing closed it, carried (--record) or not. A pulled record the landing
        releases, or another branch's, is a follow-up as before; so is a carried one it releases
        (a Part-of slice naming its own parent)."""
        for records in ([], ['EX-9']):
            fu = given('kit/a', 'a' * 40, verdict='LAND WITH FOLLOW-UP', records=records)
            why = V.follow_up_why(fu, {'EX-9': ('pulled', True, True)}) or ''
            self.assertIn('--follow-up EX-9 is a record this branch holds pulled, and its landing '
                          'closes it (no Part-of line in its commits above main, or a Closes: EX-9 '
                          'line); nothing was queued', why)
            self.assertIn('\nInstead: if no Closes: EX-9 line is on it and the branch lands one '
                          'part of EX-9, have its builder commit Part-of: EX-9, review the new tip '
                          'and queue that; else file the rest as a new record (backlog.py add) and '
                          'queue again with --follow-up <its ID>', why)
            self.assertIsNone(V.follow_up_why(fu, {'EX-9': ('pulled', True, False)}))
            self.assertIsNone(V.follow_up_why(fu, {'EX-9': ('pulled', True, False),
                                                   'EX-8': ('pulled', True, None)}))

    def test_design_said_judges_the_review(self):
        """design_said, publish_design's judge: one reviewer id, an analyst's final report naming the
        branch alone, its last Design: line APPROVE and every design check PASS. A Design-file line is
        read no more: it neither approves nor refuses."""
        approve = 'Branch: kit/b\n%s\nDesign: APPROVE' % ALL_DESIGN
        other = approve.replace('kit/b', 'kit/a')

        def said(report, rid='d1', kind='pm-kit:analyst', branch='kit/b'):
            return V.design_said(rid, (True, kind, report), branch)
        for text in (approve,
                     approve.replace('Branch: kit/b', '- **Branch:** `kit/b`'),
                     approve.replace('layering PASS', 'layering PASS.'),
                     approve + '\nDesign-file: C:/t/gone.md sha256:%s' % ('a' * 64),
                     # a repository's observed shape: list dashes, its Checks line above the Branch line
                     'Re-review: I approve it.\n- %s\n- Branch: kit/b\n- Design: APPROVE' % ALL_DESIGN,
                     approve + '\nBranch: kit/b'):
            self.assertIsNone(said(text), text)
        self.assertIsNone(said(approve, kind='analyst'))
        self.assertIsNone(said(approve.replace('kit/b', 'kit/b_'), branch='kit/b_'))
        cases = [
            ({'rid': None}, None, 'the reviewer must be one agent id, with no whitespace'),
            ({'rid': ''}, None, 'the reviewer must be one agent id'),
            ({'rid': 'd1 d2'}, None, 'the reviewer must be one agent id'),
            ({'rid': 'd' * (V.REVIEWER_ID_MAX + 1)}, None, 'the reviewer id is longer than 256 bytes'),
            ({}, V.NO_READER, 'this host has no design review reader'),
            ({}, None, 'd1 is not an agent id'),
            ({}, (False, None, None), 'no transcript of the agent d1'),
            ({}, (True, 'analyst', None), 'a transcript of the agent d1 cannot be read'),
            ({}, (True, 'pm-kit:senior-worker', approve), 'is of type pm-kit:senior-worker, not analyst'),
            ({}, (True, None, approve), 'is of type unknown'),
        ]
        for kw, answer, want in cases:
            why = V.design_said(kw.get('rid', 'd1'), answer, 'kit/b')
            self.assertIn(want, why or '', (kw, answer))
        alone = 'the final report of d1 does not name kit/b alone on its Branch: lines'
        for text, want in (
                (other, alone),
                (other + '\n' + approve, alone),
                (approve + '\n' + other.replace('APPROVE', 'REVISE'), alone),
                (approve.replace('Branch: kit/b\n', ''), alone),
                (approve.replace('kit/b', 'kit/B'), alone),
                (approve.replace('kit/b', 'kit/b and kit/a'), alone),
                (approve.replace('APPROVE', 'REVISE'), 'd1 said REVISE'),
                (approve.replace('Design: APPROVE', ''), 'gave no Design: line'),
                (approve.replace(ALL_DESIGN + '\n', ''), 'the design review d1 has no Checks: line'),
                (approve.replace('scope PASS', 'scope FAIL'), 'Checks: line has scope FAIL'),
                (approve.replace('size PASS', 'size N/A'), 'Checks: line has size N/A'),
                (approve.replace(', layering PASS', ''), 'Checks: line has layering missing'),
                # the observed tails: a repository's design review and the kit's code review
                (approve.replace('layering PASS', 'layering PASS (PASS conditional on FIX-HERE 1, 2)'),
                 "Checks: line has layering: state 'PASS (PASS conditional on FIX-HERE 1' is not PASS, FAIL or N/A"),
                (approve.replace('layering PASS', 'layering FAIL (was PASS)'),
                 "Checks: line has layering: state 'FAIL (was PASS)' is not PASS, FAIL or N/A"),
                (approve.replace('reuse PASS', 'reuse FAIL, reuse PASS'),
                 'Checks: line has reuse is given 2 times (FAIL, PASS)')):
            self.assertIn(want, said(text) or '', text)

    def test_names_branch_takes_one_branch_alone(self):
        for text in ('Branch: kit/b', 'Branch: kit/b\nx\nBranch: kit/b', '**Branch:** `kit/b`',
                     '- Branch: **kit/b**', '> `Branch: kit/b`', '__Branch:__ kit/b', 'branch:kit/b  ',
                     'x\nDesign: APPROVE\nBranch: kit/b'):
            self.assertTrue(V.names_branch(text, 'kit/b'), text)
        for text in ('Branch: kit/b\nBranch: kit/a', 'Branch: kit/a\nBranch: kit/b', 'Branch: kit/bb',
                     'Branch: kit/B', 'Branch: kit/b_', 'Branch: kit/b and kit/a', 'Branch:',
                     'My branch: kit/b', 'kit/b', '', None):
            self.assertFalse(V.names_branch(text, 'kit/b'), text)
        self.assertTrue(V.names_branch('Branch: kit/b_', 'kit/b_'))

    def test_approval_why_needs_an_approving_design_review(self):
        new = ['pkg/mod.py', 'pkg/old.py:Foo']
        self.assertIsNone(V.approval_why([], None))
        self.assertIsNone(V.approval_why(new, ('d1', None)))
        for approval, want in ((None, 'no design review was read'), ((None, 'd1 said REVISE'), 'd1 said REVISE')):
            why = V.approval_why(new, approval) or ''
            self.assertIn('the diff adds pkg/mod.py, pkg/old.py:Foo, but the branch has no approved design '
                          'review: %s; nothing was queued' % want, why)
            self.assertTrue(why.endswith(V.DESIGN_INSTEAD), why)
        for said in ('the `## Design` of the record the branch holds pulled', 'design_review_publish with record',
                     'a design that changed needs a fresh review'):
            self.assertIn(said, V.DESIGN_INSTEAD)
        self.assertNotIn('kit-design-review', V.DESIGN_INSTEAD)


class FakeClock(object):
    """time.monotonic and time.sleep for the `with` of patched(): a sleep is recorded and moves
    the clock on at once, so a retry loop's tries and pauses are counted exactly."""

    def __init__(self):
        self.now, self.sleeps = 1000.0, []

    def monotonic(self):
        return self.now

    def sleep(self, s):
        self.sleeps.append(s)
        self.now += s

    def patched(self):
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(time, 'monotonic', self.monotonic))
        stack.enter_context(mock.patch.object(time, 'sleep', self.sleep))
        return stack


class QueueCase(GateRepoCase):
    def setUp(self):
        GateRepoCase.setUp(self)
        self.common = self.repo.common_dir()

    def more(self, wt, name, files):
        """Another commit on the worktree `wt`: its tip."""
        for rel, text in files.items():
            self.repo.write(rel, text, root=wt)
        return self.repo.commit('work on %s' % name, *files, cwd=wt)

    def folder_names(self):
        try:
            return sorted(os.listdir(VE.queue_dir(self.common)))
        except FileNotFoundError:
            return []


class Queue(QueueCase):
    def test_an_entry_is_fsynced_before_it_replaces_the_file(self):
        _, tip = self.branch('a', {'a.txt': 'a\n'})
        order = []
        real = os.replace
        with mock.patch.object(V.os, 'fsync', side_effect=lambda fd: order.append('fsync')), \
                mock.patch.object(V.os, 'replace',
                                  side_effect=lambda a, b: order.append('replace') or real(a, b)):
            path, stored = V.add(self.common, given('kit/a', tip))
        self.assertEqual(order[:2], ['fsync', 'replace'])
        self.assertEqual(V.entries(self.common), [stored])

    def test_add_list_drop_round_trip(self):
        _, tip = self.branch('a', {'a.txt': 'a\n'})
        path, stored = V.add(self.common, given('kit/a', tip))
        self.assertEqual(path, os.path.join(self.common, 'kit-verdicts', 'kit%2Fa.json'))
        self.assertEqual(stored['state'], VE.QUEUED)
        self.assertIsNone(stored['last_result'])
        self.assertRegex(stored['queued_utc'], VE.UTC_RE)
        self.assertEqual(V.entries(self.common), [stored])
        with open(path, encoding='utf-8') as f:
            self.assertEqual(json.load(f), stored)
        self.assertTrue(V.drop(self.common, 'kit/a'))
        self.assertEqual(V.entries(self.common), [])
        self.assertFalse(V.drop(self.common, 'kit/a'))

    def test_the_file_name_round_trips_a_branch_with_slashes(self):
        _, tip = self.branch('deep/x', {'x.txt': 'x\n'})
        path, _ = V.add(self.common, given('kit/deep/x', tip))
        self.assertEqual(os.path.basename(path), 'kit%2Fdeep%2Fx.json')
        self.assertEqual(VE.branch_of('kit%2Fdeep%2Fx.json'), 'kit/deep/x')
        self.assertEqual([e['branch'] for e in V.entries(self.common)], ['kit/deep/x'])
        self.assertEqual(VE.file_name('a%2Fb'), 'a%252Fb.json')       # '%' itself is encoded
        self.assertEqual(VE.branch_of('a%252Fb.json'), 'a%2Fb')
        self.assertIsNone(VE.branch_of('kit%2fdeep%2fx.json'))       # not a name file_name makes

    def test_design_approval_reads_the_records_alone(self):
        """A leftover kit-design-review file in the worktree's git dir approves nothing: the records the
        branch holds pulled decide (opener.branch_designs, then record_approval with no writer)."""
        wt, tip = self.branch('a', {'a.txt': 'a\n'})
        with open(os.path.join(self.common, 'worktrees', os.path.basename(wt), 'kit-design-review'), 'w',
                  encoding='utf-8') as f:
            f.write('d1\n')

        def approval(rows, why=None):
            with mock.patch.object(opener, 'branch_designs', return_value=(rows, why)) as read:
                got = V.design_approval(self.repo.root, 'kit/a')
            read.assert_called_once_with(self.repo.root, 'kit/a')
            return got
        self.assertIn('it holds no pulled record', approval([])[1])
        self.assertIn('no record it holds (FOO) carries an approved design', approval([('FOO', True, None, False)])[1])
        stale = approval([('FOO', False, 'd1', False)])
        self.assertIn('the `## Design` of FOO is not the design its review approved', stale[1])
        self.assertEqual(approval(None, 'bad json'), (None, 'the backlog store cannot be read: bad json'))
        self.assertEqual(approval([('FOO', False, 'd1', True)]), ('d1', None))
        new = ['a.py']
        _, stored = V.add(self.common, given('kit/a', tip), new=new, approval=approval([('FOO', False, 'd1', True)]))
        self.assertEqual(stored['tip'], tip)
        with self.assertRaises(V.ReviewerSaid) as cm:
            V.add(self.common, given('kit/a', tip), new=new, approval=stale)
        self.assertIn('is not the design its review approved', str(cm.exception))

    def test_add_refuses_a_tip_that_is_not_the_branch_head(self):
        self.branch('a', {'a.txt': 'a\n'})
        with self.assertRaises(V.TipMismatch) as cm:
            V.add(self.common, given('kit/a', self.main))
        self.assertIn('kit/a is at', str(cm.exception))
        with self.assertRaises(V.TipMismatch):
            V.add(self.common, given('kit/nosuch', self.main))
        self.assertEqual(self.folder_names(), [])

    def test_a_re_add_replaces_the_entry(self):
        wt, first = self.branch('a', {'a.txt': 'a\n'})
        V.add(self.common, given('kit/a', first))
        second = self.more(wt, 'a', {'a.txt': 'b\n'})
        V.add(self.common, given('kit/a', second, risk='Medium'))
        got = V.entries(self.common)
        self.assertEqual([(e['tip'], e['risk']) for e in got], [(second, 'Medium')])
        self.assertEqual(self.folder_names(), ['kit%2Fa.json'])

    def test_entries_are_oldest_first_and_the_branch_name_settles_a_tie(self):
        folder = VE.queue_dir(self.common)
        os.makedirs(folder)
        queued = [('kit/c', '2026-01-01T00:00:03Z'), ('kit/b', '2026-01-01T00:00:01Z'),
                  ('kit/d', '2026-01-01T00:00:02Z'), ('kit/a', '2026-01-01T00:00:01Z')]
        for branch, when in queued:
            with open(os.path.join(folder, VE.file_name(branch)), 'w', encoding='utf-8') as f:
                json.dump(dict(given(branch, 'a' * 40), queued_utc=when, state=VE.QUEUED,
                               last_result=None), f)
        want = ['kit/a', 'kit/b', 'kit/d', 'kit/c']          # a and b tie in time: name first
        self.assertEqual([e['branch'] for e in V.entries(self.common)], want)
        good, bad = V.scan(self.common)
        self.assertEqual(([e['branch'] for e in good], bad), (want, []))
        # the folder lists names in order, so the tie is shown again from reversed input
        self.assertEqual([e['branch'] for e in V.order(list(reversed(good)))], want)

    def test_a_malformed_entry_is_refused_and_nothing_written(self):
        _, tip = self.branch('a', {'a.txt': 'a\n'})
        bad = [given('kit/a', tip, reviewer_id=''),
               given('kit/a', tip, verdict='MAYBE'),
               given('kit/a', tip, risk='low'),
               given('kit/a', tip, range='main..kit/a'),
               given('kit/a', tip, range='abc..%s' % self.main[:10]),   # another commit reviewed
               given('kit/a', tip[:12]),
               given('kit/a', tip, state='queued'),                     # add sets it, not the caller
               given('refs/heads/kit/a', tip)]
        for missing in ('reviewer', 'reviewer_model', 'reviewer_id', 'author'):
            e = given('kit/a', tip)
            del e[missing]
            bad.append(e)
        for e in bad:
            with self.assertRaises(VE.BadEntry, msg=e):
                V.add(self.common, e)
        self.assertEqual(self.folder_names(), [])

    def test_a_self_review_of_any_risk_is_refused_and_nothing_written(self):
        _, tip = self.branch('a', {'a.txt': 'a\n'})
        for risk in VE.RISKS:
            for over in ({'reviewer_id': 'coord-1'}, {'reviewer': 'pm-kit:coordinator'}):
                with self.subTest(risk=risk, **over), self.assertRaises(V.SelfReview) as cm:
                    V.add(self.common, given('kit/a', tip, risk=risk, **over))
                self.assertIsInstance(cm.exception, VE.BadEntry)
        self.assertEqual(self.folder_names(), [])

    def test_a_windows_device_name_is_refused(self):
        for name in ('con', 'NUL', 'com1', 'aux.x'):
            with self.assertRaises(VE.BadEntry, msg=name):
                VE.file_name(name)

    def test_a_failed_replace_leaves_no_temp_file_and_the_old_entry(self):
        wt, first = self.branch('a', {'a.txt': 'a\n'})
        path, old = V.add(self.common, given('kit/a', first))
        second = self.more(wt, 'a', {'a.txt': 'b\n'})
        with mock.patch.object(V.os, 'replace', side_effect=OSError('replace refused')) as rep:
            with self.assertRaises(VE.VerdictError) as cm:
                V.add(self.common, given('kit/a', second))
        self.assertEqual(rep.call_count, 1)
        self.assertIn('replace refused', str(cm.exception))
        self.assertEqual(self.folder_names(), ['kit%2Fa.json'])        # no .tmp left
        self.assertEqual(V.entries(self.common), [old])

    def test_a_replace_held_open_is_tried_five_times_0_2_s_apart_then_a_verdict_error(self):
        # The equivalence test of _write's move onto kitlib.fs.replace: the loop it replaced
        # tried RETRIES (5) times, sleeping RETRY_SLEEP (0.2 s) between, then raised the
        # PermissionError (a VerdictError here). The clock is faked, so the count is exact.
        for fails, tries, written in ((2, 3, True), (4, 5, True), (5, 5, False), (9, 5, False)):
            with self.subTest(fails=fails):
                name = 'held%d' % fails
                _, tip = self.branch(name, {'%s.txt' % name: 'x\n'})
                real, calls, clock = os.replace, [], FakeClock()

                def flaky(a, b):
                    calls.append(b)
                    if len(calls) <= fails:
                        raise PermissionError('held open')
                    return real(a, b)
                with clock.patched(), mock.patch.object(V.os, 'replace', flaky):
                    if written:
                        V.add(self.common, given('kit/' + name, tip))
                    else:
                        with self.assertRaises(VE.VerdictError) as cm:
                            V.add(self.common, given('kit/' + name, tip))
                self.assertEqual(len(calls), tries)
                self.assertEqual(clock.sleeps, [0.2] * (tries - 1))
                queued = [e['branch'] for e in V.entries(self.common)]
                self.assertEqual('kit/' + name in queued, written)
                if not written:
                    self.assertIn('held open', str(cm.exception))
                self.assertEqual([n for n in self.folder_names() if n.endswith('.tmp')], [])

    def test_mark_failed_holds_until_a_re_add(self):
        _, tip = self.branch('a', {'a.txt': 'a\n'})
        V.add(self.common, given('kit/a', tip))
        self.assertFalse(V.mark_failed(self.common, 'kit/a', 'red', tip=self.main))
        self.assertTrue(V.mark_failed(self.common, 'kit/a', 'merged gate red: unit', tip=tip))
        [e] = V.entries(self.common)
        self.assertEqual((e['state'], e['last_result']), (VE.FAILED, 'merged gate red: unit'))
        V.add(self.common, given('kit/a', tip))
        [e] = V.entries(self.common)
        self.assertEqual((e['state'], e['last_result']), (VE.QUEUED, None))
        self.assertFalse(V.mark_failed(self.common, 'kit/nosuch', 'red'))

    def test_drop_with_a_tip_keeps_an_entry_queued_at_another_tip(self):
        wt, first = self.branch('a', {'a.txt': 'a\n'})
        V.add(self.common, given('kit/a', first))
        second = self.more(wt, 'a', {'a.txt': 'b\n'})
        V.add(self.common, given('kit/a', second))       # re-queued while the first was landing
        self.assertFalse(V.drop(self.common, 'kit/a', tip=first))
        self.assertEqual([e['tip'] for e in V.entries(self.common)], [second])
        self.assertTrue(V.drop(self.common, 'kit/a', tip=second))

    def unreadable_and_foreign(self):
        """The queue with kit/a's entry, an unreadable kit%2Fb.json and kit%2Fc.json holding
        kit/C's entry; kit/a's tip."""
        _, tip = self.branch('a', {'a.txt': 'a\n'})
        V.add(self.common, given('kit/a', tip))
        folder = VE.queue_dir(self.common)
        with open(os.path.join(folder, 'kit%2Fb.json'), 'w', encoding='utf-8') as f:
            f.write('{not json')
        with open(os.path.join(folder, 'kit%2Fc.json'), 'w', encoding='utf-8') as f:
            json.dump(dict(given('kit/C', tip), queued_utc=V.utc(), state='queued',
                           last_result=None), f)                       # another branch's entry
        return tip

    def test_a_file_that_is_not_an_entry_stops_entries_and_is_named(self):
        tip = self.unreadable_and_foreign()
        with self.assertRaises(VE.VerdictError) as cm:
            V.entries(self.common)
        self.assertIn('kit%2Fb.json', str(cm.exception))
        self.assertIn('tools/verdict.py drop kit/b', str(cm.exception))
        good, bad = V.scan(self.common)
        self.assertEqual([e['branch'] for e in good], ['kit/a'])
        self.assertEqual(sorted(os.path.basename(p) for p, _ in bad), ['kit%2Fb.json', 'kit%2Fc.json'])
        _, tip_b = self.branch('b', {'b.txt': 'b\n'})
        with self.assertRaises(VE.VerdictError) as cm:
            V.add(self.common, given('kit/b', tip_b))   # an unreadable entry is not replaced
        self.assertIs(type(cm.exception), VE.VerdictError)
        self.assertIn('not a verdict entry', str(cm.exception))
        self.assertTrue(V.drop(self.common, 'kit/b'))    # drop without a tip removes it
        with self.assertRaises(V.OtherBranch):
            V.drop(self.common, 'kit/c')                 # it holds kit/C's entry
        good, bad = V.scan(self.common)
        self.assertEqual(([e['branch'] for e in good], [os.path.basename(p) for p, _ in bad]),
                         (['kit/a'], ['kit%2Fc.json']))

    @windows_only('Windows paths compare without case')
    def test_drop_names_one_file_for_branches_differing_only_in_case(self):
        self.unreadable_and_foreign()
        with self.assertRaises(V.OtherBranch):
            V.drop(self.common, 'kit/B')                 # unreadable, and named for kit/b
        self.assertTrue(V.drop(self.common, 'kit/C'))    # kit%2Fc.json holds kit/C's entry
        self.assertTrue(V.drop(self.common, 'kit/b'))
        self.assertEqual([e['branch'] for e in V.entries(self.common)], ['kit/a'])

    @windows_only('Windows paths compare without case')
    def test_drop_refuses_a_branch_differing_only_in_case(self):
        _, tip = self.branch('a', {'a.txt': 'a\n'})
        V.add(self.common, given('kit/a', tip))
        for t in (None, tip):
            with self.assertRaises(VE.VerdictError, msg=t) as cm:
                V.drop(self.common, 'kit/A', tip=t)
            self.assertEqual(type(cm.exception).__name__, 'OtherBranch')
        self.assertEqual([e['branch'] for e in V.entries(self.common)], ['kit/a'])

    def test_a_temp_file_left_by_a_dead_write_is_named_and_kept(self):
        folder = VE.queue_dir(self.common)
        os.makedirs(folder)
        tmp = os.path.join(folder, '.kit%2Fa.json.0123abcd.tmp')
        with open(tmp, 'w', encoding='utf-8') as f:
            f.write('{')
        good, bad = V.scan(self.common)
        self.assertEqual((good, [p for p, _ in bad]), ([], [tmp]))
        self.assertIn('temp file', bad[0][1])
        with self.assertRaises(VE.VerdictError) as cm:
            V.entries(self.common)
        self.assertIn('remove it by hand', str(cm.exception))
        self.assertNotIn('tools/verdict.py drop', str(cm.exception))
        self.assertEqual(self.folder_names(), [os.path.basename(tmp)])

    def test_a_file_holding_another_branchs_entry_is_not_offered_to_drop(self):
        _, tip = self.branch('a', {'a.txt': 'a\n'})
        folder = VE.queue_dir(self.common)
        os.makedirs(folder)
        with open(os.path.join(folder, 'kit%2Fc.json'), 'w', encoding='utf-8') as f:
            json.dump(dict(given('kit/C', tip), queued_utc=V.utc(), state='queued',
                           last_result=None), f)
        with self.assertRaises(VE.VerdictError) as cm:
            V.entries(self.common)
        self.assertIn('kit%2Fc.json', str(cm.exception))
        self.assertIn('remove it by hand', str(cm.exception))
        self.assertNotIn('tools/verdict.py drop', str(cm.exception))   # drop would refuse it
        with self.assertRaises(VE.VerdictError):
            V.drop(self.common, 'kit/c')
        self.assertEqual(self.folder_names(), ['kit%2Fc.json'])

    def test_drop_says_so_when_the_queue_folder_cannot_be_listed(self):
        folder = VE.queue_dir(self.common)
        os.makedirs(folder)
        with open(os.path.join(folder, 'kit%2Fb.json'), 'w', encoding='utf-8') as f:
            f.write('{not json')
        real = os.listdir

        def listdir(p):
            if os.path.normcase(p) == os.path.normcase(folder):
                raise OSError('listing refused')
            return real(p)
        with mock.patch.object(V.os, 'listdir', side_effect=listdir):
            with self.assertRaises(VE.VerdictError) as cm:
                V.drop(self.common, 'kit/b')
        self.assertIn('listing refused', str(cm.exception))
        self.assertEqual(self.folder_names(), ['kit%2Fb.json'])

    def test_add_refuses_a_windows_device_name(self):
        _, tip = self.branch('a', {'a.txt': 'a\n'})
        for name in ('con', 'aux.x'):
            with self.assertRaises(VE.BadEntry, msg=name):
                V.add(self.common, given(name, tip))
        self.assertEqual(self.folder_names(), [])


class Expire(QueueCase):
    """expire(): an entry whose tip is in main as fetched, or whose branch is gone, is dropped;
    a live one, and any whose fate git cannot tell, is kept."""

    def queued(self, name):
        wt, tip = self.branch(name, {'%s.txt' % name: name + '\n'})
        return wt, V.add(self.common, given('kit/%s' % name, tip))[1]

    def land(self, tip):
        """Push `tip` as the remote's main and fetch it: origin/main as fetched holds it."""
        self.repo.git('push', '-q', 'origin', '%s:refs/heads/main' % tip)
        self.repo.git('fetch', '-q', 'origin')
        return self.repo.git('rev-parse', 'refs/remotes/origin/main')

    def gone(self, wt, branch):
        self.repo.git('worktree', 'remove', '--force', wt)
        self.repo.git('branch', '-D', branch)

    def test_a_landed_entry_is_dropped_and_a_live_one_kept(self):
        _, landed = self.queued('a')
        _, live = self.queued('b')
        main = self.land(landed['tip'])
        gone = V.expire(self.common, V.entries(self.common), main)
        self.assertEqual([(e['branch'], why.split(':')[0]) for e, why in gone],
                         [('kit/a', 'landed')])
        self.assertEqual(V.entries(self.common), [live])

    def test_an_entry_whose_branch_is_gone_is_superseded(self):
        wt, _ = self.queued('a')
        self.gone(wt, 'kit/a')
        gone = V.expire(self.common, V.entries(self.common), self.main)
        self.assertEqual([(e['branch'], why) for e, why in gone],
                         [('kit/a', 'superseded: there is no branch kit/a')])
        self.assertEqual(self.folder_names(), [])

    def test_a_moved_branch_keeps_its_entry_for_a_carry(self):
        wt, e = self.queued('a')
        self.more(wt, 'a', {'a.txt': 'moved\n'})
        self.assertEqual(V.expire(self.common, V.entries(self.common), self.main), [])
        self.assertEqual(V.entries(self.common), [e])

    def test_nothing_is_dropped_when_ancestry_cannot_be_told(self):
        wt, e = self.queued('a')
        self.gone(wt, 'kit/a')              # gone, yet kept: its tip's fate in main is unknown
        for main in (None, ''):
            self.assertEqual(V.expire(self.common, [e], main), [], main)
        with mock.patch.object(V.refs, 'is_ancestor', return_value=(None, 'git gave no answer')):
            self.assertEqual(V.expire(self.common, [e], self.main), [])
        self.assertEqual(V.entries(self.common), [e])

    def test_a_branch_git_cannot_read_keeps_its_entry(self):
        _, e = self.queued('a')
        with mock.patch.object(V.refs, 'ref_commit', return_value=(None, 'no answer')):
            self.assertEqual(V.expire(self.common, [e], self.main), [])
        self.assertEqual(V.entries(self.common), [e])

    def test_an_entry_re_added_at_another_tip_meanwhile_is_kept(self):
        wt, first = self.queued('a')
        second = self.more(wt, 'a', {'a.txt': 'b\n'})
        again = V.add(self.common, given('kit/a', second))[1]
        main = self.land(first['tip'])      # the old tip landed; the re-added one did not
        self.assertEqual(V.expire(self.common, [first], main), [])
        self.assertEqual(V.entries(self.common), [again])


class Lock(QueueCase):
    def race(self, call):
        """Queue kit/a at its first tip, move it, then run call(first) with an add of the new tip
        started between call's read of the entry and its write. The read waits (no timing) until
        the add either finds the queue locked or has finished, and records what the add had done
        then. `(first, second, (blocked, finished, tip on disk) at that moment, queue after)`."""
        wt, first = self.branch('a', {'a.txt': 'a\n'})
        path, _ = V.add(self.common, given('kit/a', first))
        second = self.more(wt, 'a', {'a.txt': 'b\n'})
        real_load, real_clear = V._load, getattr(V, '_clear_stale', lambda p: None)
        racer, failed, seen = [], [], []
        blocked, finished, moved = threading.Event(), threading.Event(), threading.Event()

        def add_second():
            try:
                V.add(self.common, given('kit/a', second))
            except Exception as e:                       # seen by the assertion below
                failed.append(e)
            finally:
                finished.set()
                moved.set()

        def clear(lock):                                 # the add found the lock held
            blocked.set()
            moved.set()
            return real_clear(lock)

        def load(path_, branch):
            got = real_load(path_, branch)
            if not racer:
                racer.append(threading.Thread(target=add_second))
                racer[0].start()
                moved.wait(60)                           # a hang guard, not a timing assumption
                with open(path, encoding='utf-8') as f:
                    seen.append((blocked.is_set(), finished.is_set(), json.load(f)['tip']))
            return got
        with mock.patch.object(V, '_load', side_effect=load), \
                mock.patch.object(V, '_clear_stale', side_effect=clear, create=True):
            self.assertTrue(call(first))
        racer[0].join(60)
        self.assertEqual(failed, [])
        return first, second, seen[0], V.entries(self.common)

    def assert_add_waited(self, first, second, seen, queue):
        self.assertEqual(seen, (True, False, first))     # blocked on the lock, nothing written
        self.assertEqual([(e['tip'], e['state']) for e in queue], [(second, VE.QUEUED)])

    def test_an_add_racing_a_drop_survives(self):
        self.assert_add_waited(*self.race(lambda first: V.drop(self.common, 'kit/a', tip=first)))

    def test_an_add_racing_mark_failed_survives(self):
        self.assert_add_waited(*self.race(
            lambda first: V.mark_failed(self.common, 'kit/a', 'red', tip=first)))

    def test_a_lasting_permission_error_on_the_lock_refuses_after_the_wait_naming_it(self):
        _, tip = self.branch('a', {'a.txt': 'a\n'})
        err = PermissionError('denied by test')
        with mock.patch.object(V, 'LOCK_WAIT_S', 0.3, create=True), \
                mock.patch.object(V.os, 'open', side_effect=err) as opened:
            with self.assertRaises(VE.VerdictError) as cm:
                V.add(self.common, given('kit/a', tip))
        self.assertGreater(opened.call_count, 1)         # retried, as a lock being removed is
        self.assertIn(str(err), str(cm.exception))
        self.assertNotIn('locked for', str(cm.exception))
        self.assertEqual(self.folder_names(), [])

    def test_another_os_error_on_the_lock_refuses_at_once_naming_it(self):
        _, tip = self.branch('a', {'a.txt': 'a\n'})
        err = OSError('disk said no')
        with mock.patch.object(V, 'LOCK_WAIT_S', 0.3, create=True), \
                mock.patch.object(V.os, 'open', side_effect=err) as opened:
            with self.assertRaises(VE.VerdictError) as cm:
                V.add(self.common, given('kit/a', tip))
        self.assertEqual(opened.call_count, 1)
        self.assertIn(str(err), str(cm.exception))
        self.assertEqual(self.folder_names(), [])

    def test_a_permission_error_on_the_lock_that_clears_is_waited_out(self):
        _, tip = self.branch('a', {'a.txt': 'a\n'})
        real, denied = os.open, []

        def open_(path, *a, **k):
            if os.path.basename(path) == '.queue.lock' and not denied:
                denied.append(path)
                raise PermissionError('delete pending, by test')
            return real(path, *a, **k)
        with mock.patch.object(V.os, 'open', side_effect=open_):
            V.add(self.common, given('kit/a', tip))
        self.assertEqual(len(denied), 1)
        self.assertEqual([(e['tip'], e['state']) for e in V.entries(self.common)],
                         [(tip, VE.QUEUED)])
        self.assertEqual(self.folder_names(), ['kit%2Fa.json'])

    def test_a_lock_removal_held_open_is_tried_five_times_0_2_s_apart_then_left(self):
        # The equivalence test of _locked's lock removal onto kitlib.fs.replace.remove: the loop
        # it replaced tried RETRIES (5) times, sleeping RETRY_SLEEP (0.2 s) between, and a lock
        # it could not remove was left to the stale-lock rule; the add itself stands either way.
        folder = VE.queue_dir(self.common)
        lock = os.path.join(folder, V.LOCK_NAME)
        for fails, tries, removed in ((2, 3, True), (4, 5, True), (5, 5, False), (9, 5, False)):
            with self.subTest(fails=fails):
                name = 'unlock%d' % fails
                _, tip = self.branch(name, {'%s.txt' % name: 'x\n'})
                real, calls, clock = os.remove, [], FakeClock()

                def flaky(path):
                    if os.path.basename(path) == V.LOCK_NAME:
                        calls.append(path)
                        if len(calls) <= fails:
                            raise PermissionError('held open')
                    return real(path)
                with clock.patched(), mock.patch.object(V.os, 'remove', flaky):
                    V.add(self.common, given('kit/' + name, tip))
                left = os.path.exists(lock)
                if left:
                    os.remove(lock)              # as the stale-lock rule would, later
                self.assertEqual(len(calls), tries)
                self.assertEqual(clock.sleeps, [0.2] * (tries - 1))
                self.assertEqual(left, not removed)
                self.assertIn('kit/' + name, [e['branch'] for e in V.entries(self.common)])

    def test_a_held_lock_is_waited_for_and_a_stale_one_removed(self):
        _, tip = self.branch('a', {'a.txt': 'a\n'})
        folder = VE.queue_dir(self.common)
        os.makedirs(folder)
        lock = os.path.join(folder, '.queue.lock')
        with open(lock, 'w', encoding='utf-8') as f:
            f.write('pid 1\n')
        with mock.patch.object(V, 'LOCK_WAIT_S', 0.3, create=True):
            with self.assertRaises(VE.VerdictError) as cm:
                V.add(self.common, given('kit/a', tip))
        self.assertIn('locked', str(cm.exception))
        self.assertEqual(self.folder_names(), ['.queue.lock'])
        old = time.time() - 3600
        os.utime(lock, (old, old))
        V.add(self.common, given('kit/a', tip))
        self.assertEqual(self.folder_names(), ['kit%2Fa.json'])     # the lock is gone after


class RecordApproval(unittest.TestCase):
    """A design approval on the record (docs/backlog.md "Design pulls"): publish_design judges the review
    (design_said), then writes `design_by` and `design_sha` (the backlog write `design-approve`) and nothing
    else; design_approval reads the record. A real two-store layout (tests/backlog/helpers.py live_store); the
    role check is stubbed, its `design-approve` row being the owner's (tests/backlog/test_roles.py holds it)."""
    BRANCH, AID = 'kit/x', 'a1b2c3d4e5f60718a'
    DESIGN = '### The design\nIt changes `pkg/a.py`.'
    APPROVE = 'Branch: %s\n%s\nDesign: APPROVE' % (BRANCH, ALL_DESIGN)

    def layout(self, **over):
        fields = dict(state='pulled', pulled_at=TODAY, pulled_by=self.BRANCH, scope='pkg/**', **over)
        body = 'Why.\n\n## Design\n\n%s\n\n## Files\n\n- `pkg/a.py`' % self.DESIGN
        self.repo, _pm, self.wt = live_store(self, priced('FOO', body=body, **fields), self.BRANCH)
        self.git_dir = os.path.join(self.repo.common_dir(), 'worktrees', os.path.basename(self.wt))

    def reader(self, report=APPROVE):
        """A reader whose analyst AID gave `report`."""
        return {self.AID: (True, 'pm-kit:analyst', report)}.get

    def rows(self):
        return opener.branch_designs(self.wt, self.BRANCH)[0]

    def publish(self, reader, record='FOO', rid=AID):
        with mock.patch.object(policy, 'check', return_value=[]):
            return V.publish_design(self.wt, record, rid, reader, environ={}, via='cli')

    def test_design_approval_reads_the_record(self):
        sha = plan_claim.design_sha(self.DESIGN)
        for over, approved, said in (({'design_by': 'd1', 'design_sha': sha}, 'd1', None),
                                     ({'design_by': 'd1', 'design_sha': '0' * 64}, None,
                                      'the `## Design` of FOO is not the design its review approved'),
                                     ({}, None, 'no record it holds (FOO) carries an approved design')):
            with self.subTest(over=over):
                self.layout(**over)
                got, why = V.design_approval(self.repo.root, self.BRANCH)
                self.assertEqual(got, approved)
                if said:
                    self.assertIn(said, why)

    def test_publish_writes_the_record_and_nothing_in_the_git_dir(self):
        self.layout()
        before = sorted(os.listdir(self.git_dir))
        lines, why = self.publish(self.reader())
        self.assertIsNone(why)
        self.assertEqual(self.rows(), [('FOO', False, self.AID, True)])
        self.assertTrue(any(l.startswith('APPROVED FOO') for l in lines), lines)
        self.assertEqual(lines[-1], 'published the design review %s onto FOO (branch %s)' % (self.AID, self.BRANCH))
        self.assertEqual(sorted(os.listdir(self.git_dir)), before)
        self.assertEqual(V.design_approval(self.repo.root, self.BRANCH), (self.AID, None))

    def test_publish_refuses_and_writes_nothing(self):
        """No record named, a review the judge refuses, or a reviewer id that is none: refused before
        any write."""
        self.layout()
        approve = self.reader()
        for kw, said in (({'record': None}, 'a design review is published onto the record the branch holds: name it'),
                         ({'record': ''}, 'name it'),
                         ({'reader': self.reader(self.APPROVE.replace('APPROVE', 'REVISE'))},
                          'not published: the design review %s said REVISE' % self.AID),
                         ({'reader': self.reader(self.APPROVE + '\nBranch: kit/other')},
                          'does not name %s alone' % self.BRANCH),
                         ({'reader': None}, 'not published: this host has no design review reader'),
                         ({'rid': 'a b'}, 'not published: the reviewer must be one agent id')):
            with self.subTest(kw=kw):
                lines, why = self.publish(**dict({'reader': approve}, **kw))
                self.assertIsNone(lines)
                self.assertIn(said, why)
                self.assertEqual(self.rows(), [('FOO', False, None, False)])

    def test_the_cheap_close_refuses_a_republish_onto_a_changed_design(self):
        """The record names AID as its reviewer of another text: AID's approval again is refused and the
        record keeps what it had."""
        self.layout(design_by=self.AID, design_sha='0' * 64)
        lines, why = self.publish(self.reader())
        self.assertIsNone(lines)
        self.assertIn('not published: the approval of FOO was not written: the `## Design` of `FOO` changed since '
                      '%s approved it: a changed design needs a fresh review' % self.AID, why)
        self.assertEqual(self.rows(), [('FOO', False, self.AID, False)])


if __name__ == '__main__':
    unittest.main()
