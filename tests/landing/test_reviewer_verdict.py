"""tools/verdict.py add reads the reviewer's final `Verdict:` line from its subagent transcript
(hosts.claude.adapter.agent_models.verdict, reached through ADAPTER.agent_verdict();
kitlib.landing.verdicts.seen_verdicts and reviewer_verdict_why) and refuses LAND over a SEND BACK,
on the scratch repository of tests/gate/fixtures.py GateRepoCase and transcripts planted under a
temp home: no real config folder is read. add reads the branch's design approval off its pulled
records (verdicts.design_approval); verdict.py design judges a planted review and publishes it there."""
import contextlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest import mock

from hosts.claude.adapter import agent_models as AM
from hosts.codex.adapter.host import ADAPTER as CODEX
from kitlib.backlog import record as RECORD
from kitlib.config import pmdata
from kitlib.host import registry
from kitlib.landing import queueing
from kitlib.landing import verdicts as V
from kitlib.records import verdict_entry as VE
from tests.backlog.helpers import priced
from tests.codex import test_code_review as native
from tests.gate.fixtures import GateRepoCase
from tests.landing import test_verdict_cli as VC
from tests.home import temp_home

RID = 'a13560c0143b859e7'           # the shape of every Claude subagent id
RID2 = 'a082f4af73b3c82f2'
MODEL = 'claude-opus-5-5'


def text_turn(text):
    return {'type': 'assistant', 'message': {'role': 'assistant', 'model': MODEL,
                                             'content': [{'type': 'text', 'text': text}]}}


def handback_turn(text):
    """The final report as Claude Code records it for a subagent: a SubagentHandback call."""
    return {'type': 'assistant', 'message': {'role': 'assistant', 'model': MODEL, 'content': [
        {'type': 'tool_use', 'id': 'toolu_1', 'name': 'SubagentHandback',
         'input': {'message': text}}]}}


def tool_turn():
    return {'type': 'assistant', 'message': {'role': 'assistant', 'model': MODEL, 'content': [
        {'type': 'tool_use', 'id': 'toolu_2', 'name': 'Read', 'input': {'file_path': 'x'}}]}}


CHECKS = 'Checks: ' + ', '.join('%s PASS' % c for c in V.CODE_CHECKS)
DESIGN = 'Branch: kit/b\nChecks: ' + ', '.join('%s PASS' % c for c in V.DESIGN_CHECKS) + '\nDesign: APPROVE'
ANALYST, BUILDER = 'pm-kit:analyst', 'pm-kit:senior-worker'


def write_turns(path, turns):
    with open(path, 'w', encoding='utf-8') as f:
        f.write(json.dumps({'type': 'user', 'message': {'role': 'user', 'content': 'review'}}) + '\n')
        for t in turns:
            f.write(json.dumps(t) + '\n')
    return path


def plant(home, rid, *turns, role=None):
    """The subagent transcript of `rid` under the config folder `<home>/.claude`, with a meta file
    when `role` is its type."""
    d = os.path.join(home, '.claude', 'projects', 'Q--repo', 'sess-1', 'subagents')
    os.makedirs(d, exist_ok=True)
    path = write_turns(os.path.join(d, 'agent-%s.jsonl' % rid), turns)
    if role is not None:
        with open(os.path.join(d, 'agent-%s.meta.json' % rid), 'w', encoding='utf-8') as f:
            json.dump({'agentType': role}, f)
    return path


def report(verdict, extra='', tip=''):
    """A final report; `tip` is the tip it names (verdicts.tip_why), none when ''."""
    return ('Reviewed %s.\nFindings, most severe first:\n1. none blocking\n%s\n%s\nVerdict: %s'
            % (tip, extra, CHECKS, verdict))


class ReviewerVerdict(GateRepoCase):
    run_tool = VC.VerdictCli.run_tool
    add_args = VC.VerdictCli.add_args

    def setUp(self):
        VC.VerdictCli.setUp(self)
        self.home = temp_home(self, prefix='kit-reviewer-verdict-')
        env = mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': os.path.join(self.home, '.claude')})
        env.start()
        self.addCleanup(env.stop)
        for name in ('PM_KIT_HOST',) + registry.union('session_env'):
            os.environ.pop(name, None)
        tree = mock.patch.object(registry, 'ancestor_images', return_value=['python.exe', 'explorer.exe'])
        tree.start()
        self.addCleanup(tree.stop)

    def add(self, **over):
        a = {'--risk': 'High', '--reviewer': 'pm-kit:analyst', '--reviewer-id': RID,
             '--reviewer-model': 'opus'}
        a.update(over)
        return self.run_tool(*self.add_args(**a))

    def assert_refused(self, **over):
        before = V.scan(self.repo.common_dir())
        code, out, err = self.add(**over)
        self.assertEqual(code, 2, (out, err))
        self.assertTrue(out.startswith('REFUSED: '), out)
        self.assertNotIn('QUEUED', out)
        self.assertEqual(V.scan(self.repo.common_dir()), before)
        return out

    def test_land_over_a_send_back_is_refused(self):
        """The observed gap: the coordinator queued LAND over its reviewer's SEND BACK."""
        plant(self.home, RID, tool_turn(), handback_turn(report('SEND BACK')))
        for verdict in ('LAND', 'LAND WITH FOLLOW-UP'):
            out = self.assert_refused(**{'--verdict': verdict})
            self.assertIn('the reviewer %s said SEND BACK (its final Verdict: line)' % RID, out)
            self.assertIn('\nInstead: dispatch a fresh review of the tip %s' % self.tip, out)
        self.assertEqual(V.scan(self.repo.common_dir()), ([], []))

    def test_land_is_queued_and_the_reviewer_verdict_printed(self):
        plant(self.home, RID, handback_turn(report('LAND', tip=self.tip)))
        code, out, err = self.add()
        self.assertEqual(code, 0, (out, err))
        self.assertEqual(out.strip().splitlines(),
                         ['reviewer %s said LAND at %s' % (RID, self.tip),
                          'QUEUED kit/a %s' % self.tip])

    def test_a_report_that_does_not_name_the_tip_is_refused(self):
        """The observed gap: LAND queued under a reviewer's id at a tip it never reviewed."""
        tip10 = self.tip[:10]
        for named in ('', self.main, self.tip[:7], 'ab' + tip10):  # none, older, short, mid-run
            plant(self.home, RID, handback_turn(report('LAND', tip=named)))
            out = self.assert_refused()
            self.assertIn("the reviewer %s's final report does not name the tip %s; nothing was "
                          'queued\nInstead: resume reviewer %s to review %s; its report must name '
                          'the tip' % (RID, tip10, RID, self.tip), out, named)
        for named in (tip10, self.tip.upper(), '%s..%s' % (self.main[:10], tip10)):
            plant(self.home, RID, handback_turn(report('LAND', tip=named)))
            self.assertEqual(self.add()[0], 0, named)

    def test_a_markdown_line_in_a_text_report_is_read(self):
        plant(self.home, RID, text_turn('Review of %s.\n\n%s\n**Verdict:** land with follow-up\n'
                                  % (self.tip, CHECKS)))
        with self.backlog({'EX-9': 'open'}):
            code, out, err = self.add(**{'--verdict': 'LAND WITH FOLLOW-UP', '--follow-up': 'EX-9'})
        self.assertEqual(code, 0, (out, err))
        self.assertIn('reviewer %s said LAND WITH FOLLOW-UP at %s\n' % (RID, self.tip), out)

    def test_a_transcript_with_no_verdict_line_is_refused(self):
        plant(self.home, RID, handback_turn('Findings: none.'))
        out = self.assert_refused()
        self.assertIn('the reviewer %s gave no final Verdict: line' % RID, out)
        self.assertIn('\nInstead: resume the reviewer %s (SendMessage to its id), ask for its final '
                      'Verdict: line, then queue again' % RID, out)

    def test_only_the_final_turn_counts(self):
        # an earlier turn's line is not the final verdict ...
        plant(self.home, RID, handback_turn(report('SEND BACK')),
                   text_turn('Re-read %s: fixed.\n%s\nVerdict: LAND' % (self.tip, CHECKS)))
        self.assertEqual(self.add()[0], 0)
        # ... and a resumed reviewer appends its new final turn to the same transcript (inference)
        plant(self.home, RID, handback_turn(report('LAND')), tool_turn(), handback_turn('Still open.'))
        self.assertIn('gave no final Verdict: line', self.assert_refused())
        plant(self.home, RID, handback_turn('No line yet.'), handback_turn(report('SEND BACK')))
        self.assertIn('said SEND BACK', self.assert_refused())

    def test_one_of_two_reviewers_sending_back_is_refused(self):
        plant(self.home, RID, handback_turn(report('LAND')))
        plant(self.home, RID2, handback_turn(report('SEND BACK')))
        out = self.assert_refused(**{'--reviewer-id': '%s/%s' % (RID, RID2)})
        self.assertIn('the reviewer %s said SEND BACK' % RID2, out)
        self.assertNotIn('reviewer %s said' % RID, out)

    def test_no_transcript_queues_with_a_note(self):
        code, out, err = self.add()
        self.assertEqual(code, 0, (out, err))
        self.assertIn('NOTE: the reviewer\'s verdict is not checked: no transcript found for the '
                      'reviewer id %s' % RID, out)
        self.assertNotIn(' said ', out)

    def test_a_host_with_no_reader_skips_the_check(self):
        plant(self.home, RID, handback_turn(report('SEND BACK')))
        with mock.patch.object(self.tool._host, 'adapter_module', return_value=SimpleNamespace(ADAPTER=object())):
            code, out, err = self.add()
            self.assertEqual((code, out.strip()), (0, 'QUEUED kit/a %s' % self.tip), err)

    def strict_add(self, **over):
        args = {'--reviewer-id': native.CHILD, '--reviewer-model': native.MODEL, '--risk': 'Low'}
        return self.add(**dict(args, **over))

    def open_follow_up(self):
        pmdata.write(self.repo.common_dir(), 'pmdata', 'private', self.main)
        pm = self.repo.worktree('pm', branch='pmdata')
        self.repo.write('.kit.json', json.dumps({'backlog': {'store': 'kit/backlog'}}), root=pm)
        self.repo.write('kit/backlog/EX-9.md', priced('EX-9', state='open')['EX-9'], root=pm)
        self.repo.commit('open follow-up', '.kit.json', 'kit/backlog/EX-9.md', cwd=pm)

    def test_strict_conditional_spacing_preserves_the_required_follow_up(self):
        self.open_follow_up()
        env = {'PM_KIT_HOST': 'codex', 'CODEX_HOME': self.home}
        with mock.patch.dict(os.environ, env):
            for decision in ('LAND WITH FOLLOW\t  UP', 'LAND  WITH FOLLOW-UP'):
                native.plant(self.home, native.records(report=report(decision, tip=self.tip)))
                got = self.strict_add(**{'--verdict': 'LAND WITH FOLLOW-UP', '--follow-up': 'EX-9'})
                self.assertEqual(got[0], 0, got)
                queued = Path(VE.entry_path(self.repo.common_dir(), 'kit/a'))
                before = queued.read_bytes()
                got = self.strict_add(**{'--verdict': 'LAND'})
                self.assertEqual(got[0], 2, got)
                self.assertIn('said LAND WITH FOLLOW-UP', got[1])
                self.assertEqual(queued.read_bytes(), before)

    def test_strict_final_report_checks_preserve_queue_bytes(self):
        good = report('LAND', tip=self.tip)
        env = {'PM_KIT_HOST': 'codex', 'CODEX_HOME': self.home}
        with mock.patch.dict(os.environ, env):
            native.plant(self.home, native.records(report=good))
            got = self.strict_add()
            self.assertEqual(got[0], 0, got)
            queued = Path(VE.entry_path(self.repo.common_dir(), 'kit/a'))
            before = queued.read_bytes()
            for body in ('Design: APPROVE', 'Research complete.', good + '\nVerdict: undecided',
                         good + '\nVerdict: LAND or SEND BACK'):
                with self.subTest(body=body):
                    native.plant(self.home, native.records(report=body))
                    self.assertIsNone(V.report_verdict(body))
                    _, said = V.strict_evidence({'reviewer_id': native.CHILD, 'reviewer': 'kit-analyst',
                                                 'verdict': 'LAND'}, CODEX.agent_code_review())
                    self.assertEqual(said[native.CHILD], (True, None, body))
                    got = self.strict_add()
                    self.assertEqual(got[0], 2, got)
                    self.assertIn('gave no final Verdict:', got[1])
                    self.assertEqual(queued.read_bytes(), before)
            for body, reason in [(report('SEND BACK', tip=self.tip), 'said SEND BACK'),
                                 (report('LAND', tip=self.main), 'does not name the tip'),
                                 (good.replace(CHECKS, ''), 'no Checks:'),
                                 (good.replace(CHECKS, 'Checks: tests PASS'), "Checks: line has scope missing, done-when missing"),
                                 (report('LAND', 'Done-when: UNMET', self.tip), 'UNMET')]:
                with self.subTest(reason=reason):
                    native.plant(self.home, native.records(report=body))
                    got = self.strict_add()
                    self.assertEqual(got[0], 2, got)
                    self.assertIn(reason, got[1])
                    self.assertEqual(queued.read_bytes(), before)

    def test_strict_decisions_must_agree_exactly_in_both_directions(self):
        second = '00000000-0000-4000-8000-000000000005'
        conditional = 'LAND WITH FOLLOW-UP'
        def put(child, decision):
            native.plant(self.home, native.records(child=child, report=report(decision, tip=self.tip)), child)
        env = {'PM_KIT_HOST': 'codex', 'CODEX_HOME': self.home}
        path = Path(VE.entry_path(self.repo.common_dir(), 'kit/a'))
        self.open_follow_up()
        with mock.patch.dict(os.environ, env):
            put(native.CHILD, conditional)
            got = self.strict_add()
            self.assertEqual(got[0], 2, got)
            self.assertIn('reviewer %s said %s' % (native.CHILD, conditional), got[1])
            self.assertFalse(path.exists())
            got = self.strict_add(**{'--verdict': conditional, '--follow-up': 'EX-9'})
            self.assertEqual(got[0], 0, got)
            before = path.read_bytes()
            put(second, 'LAND')
            ids = native.CHILD + ',' + second
            for named, decision, follow, reason in [
                    (ids, 'LAND', None, 'said LAND WITH FOLLOW-UP'),
                    (ids, conditional, 'EX-9', 'reviewer %s said LAND' % second),
                    (second, conditional, 'EX-9', 'reviewer %s said LAND' % second),
                    (native.CHILD, conditional, 'EX-99', 'no open record'),
                    (native.CHILD, conditional, None, 'follow-up')]:
                with self.subTest(named=named, decision=decision, follow=follow):
                    got = self.strict_add(**{'--reviewer-id': named, '--verdict': decision, '--follow-up': follow})
                    self.assertEqual(got[0], 2, got)
                    self.assertIn(reason, got[1])
                    self.assertEqual(path.read_bytes(), before)

    def test_explicit_host_load_failure_cannot_use_absent_reader_policy(self):
        with mock.patch.dict(os.environ, {'PM_KIT_HOST': 'codex'}):
            for target, name, fault in [(self.tool._host, 'adapter_module', ImportError('missing adapter')),
                                        (CODEX, 'agent_code_review', ImportError('missing reader')),
                                        (CODEX, 'agent_code_review', registry.RegistryError('missing registry'))]:
                with self.subTest(name=name, fault=fault), mock.patch.object(target, name, side_effect=fault):
                    got = self.strict_add()
                    self.assertEqual(got[0], 1, got)
                    self.assertIn('NOT DONE:', got[1])
                    self.assertIn(str(fault), got[1])
                    self.assertFalse(Path(VE.entry_path(self.repo.common_dir(), 'kit/a')).exists())

    def test_explicit_host_load_failure_leaves_a_malformed_entry_usage(self):
        """The adapter loads when a reader is asked, so a broken explicit host does not hide the
        entry's own USAGE (queueing.host_readers: no reader is asked for a malformed entry)."""
        with mock.patch.dict(os.environ, {'PM_KIT_HOST': 'codex'}), \
                mock.patch.object(self.tool._host, 'adapter_module', side_effect=ImportError('missing adapter')):
            code, out, err = self.strict_add(**{'--range': 'not-a-range'})
        self.assertEqual(code, 2, (out, err))
        self.assertIn('USAGE: range is <base>..<tip>', err)
        self.assertNotIn('missing adapter', out + err)
        self.assertFalse(Path(VE.entry_path(self.repo.common_dir(), 'kit/a')).exists())

    def test_registry_failure_before_eager_import_returns_not_done(self):
        self.assertEqual(self.add()[0], 0)
        queued = Path(VE.entry_path(self.repo.common_dir(), 'kit/a'))
        before = queued.read_bytes()
        root = Path(__file__).resolve().parents[2]
        child = """\
import runpy, sys
from pathlib import Path
sys.path.insert(0, sys.argv.pop(1))
from kitlib.host import registry
registry.PATH = sys.argv.pop(1)
assert not {'verdict', 'tools.verdict', 'kitlib.landing.verdicts', 'kitlib.host.agentname'} & sys.modules.keys()
entry = str(Path(sys.path[0], 'tools', 'verdict.py'))
sys.argv[0] = entry
runpy.run_path(entry, run_name='__main__')
"""
        result = subprocess.run([sys.executable, '-I', '-B', '-c', child, str(root),
                                 str(Path(self.home, 'missing-registry.json')), *self.add_args(),
                                 '-C', self.repo.root], cwd=self.home, timeout=30, capture_output=True,
                                text=True, env=dict(os.environ, PM_KIT_HOST='codex'))
        self.assertEqual(result.returncode, 1, result)
        self.assertIn('NOT DONE:', result.stdout)
        self.assertIn('missing-registry.json', result.stdout)
        self.assertNotIn('Traceback', result.stderr)
        self.assertEqual(queued.read_bytes(), before)

    def test_a_transcript_that_cannot_be_read_is_refused(self):
        """Fail closed: a transcript found but unreadable may be the newest, so it is not skipped.
        A folder where the transcript file should be makes open() raise an OSError."""
        d = os.path.join(self.home, '.claude', 'projects', 'Q--repo', 'sess-1', 'subagents')
        os.makedirs(os.path.join(d, 'agent-%s.jsonl' % RID))
        self.assertEqual(AM.verdict(RID, home=self.home), (True, 'unread', None))
        out = self.assert_refused()
        self.assertIn('a transcript of the reviewer %s was found but cannot be read' % RID, out)
        self.assertIn('\nInstead: run verdict.py add again once the transcript can be read, or resume '
                      'the reviewer %s (SendMessage to its id) and ask for its final Verdict: line '
                      'again' % RID, out)
        self.assertNotIn(' said ', out)

    def test_a_transcript_whose_time_cannot_be_read_is_refused(self):
        plant(self.home, RID, handback_turn(report('LAND')))
        with mock.patch.object(AM.os.path, 'getmtime', side_effect=OSError('denied')):
            self.assertEqual(AM.verdict(RID, home=self.home), (True, 'unread', None))

    def test_the_newest_transcript_wins(self):
        """Two config folders (two accounts) both hold a transcript of the id: the one last
        written gives the verdict, whichever folder is listed first."""
        paths = []
        for cfg in ('.claude', '.claude-account1'):
            d = os.path.join(self.home, cfg, 'projects', 'Q--repo', 'sess-1', 'subagents')
            os.makedirs(d, exist_ok=True)
            paths.append(os.path.join(d, 'agent-%s.jsonl' % RID))

        def write(path, verdict, when):
            with open(path, 'w', encoding='utf-8') as f:
                f.write(json.dumps(handback_turn(report(verdict))) + '\n')
            os.utime(path, (when, when))

        first, second = paths          # CLAUDE_CONFIG_DIR's folder is listed first
        for old, new in ((first, second), (second, first)):
            write(old, 'LAND', 1700000000)
            write(new, 'SEND BACK', 1700000600)
            self.assertEqual(AM.verdict(RID, home=self.home)[:2], (True, 'SEND BACK'), new)
            write(old, 'SEND BACK', 1700000000)
            write(new, 'LAND', 1700000600)
            self.assertEqual(AM.verdict(RID, home=self.home), (True, 'LAND', report('LAND')), new)

    def test_a_low_coordinator_review_under_an_agent_id_is_refused(self):
        """The classifier's case: a coordinator's own Low review queued under an agent id is still
        its own, so verdict.py refuses it on any host, before its transcript is weighed."""
        plant(self.home, 'a' + '0' * 16, handback_turn(report('LAND', tip=self.tip)))
        for env in ({}, {'PM_KIT_HOST': 'codex'}):
            with mock.patch.dict(os.environ, env):
                out = self.assert_refused(**{'--risk': 'Low', '--reviewer': 'pm-kit:coordinator',
                                             '--reviewer-id': 'a' + '0' * 16})
            self.assertTrue(out.startswith('REFUSED: a verdict needs a reviewer other than the '
                                           'coordinator queueing it'), out)
            self.assertEqual(out.strip().splitlines()[-1], V.SELF_REVIEW_INSTEAD)

    def test_a_session_name_is_not_looked_up(self):
        code, out, _ = self.add(**{'--reviewer-id': 'demo-coordinator-b7-r1'})
        self.assertEqual((code, out.strip()), (0, 'QUEUED kit/a %s' % self.tip))

    def backlog(self, states):
        """verdict.py add's backlog store read (queueing.follow_up_states), as `states` ({id:
        state}; an id missing: no record)."""
        return mock.patch.object(queueing, 'follow_up_states',
                                 side_effect=lambda root, ids, branch, tip, main: {
                                     i: (states.get(i), states.get(i) in RECORD.STATES, False)
                                     for i in ids})

    def test_a_report_with_no_full_checks_line_is_refused(self):
        plant(self.home, RID, handback_turn('Findings at %s: none.\nVerdict: LAND' % self.tip))
        out = self.assert_refused()
        self.assertIn('the reviewer %s gave no Checks: line (its final report)' % RID, out)
        self.assertIn('\nInstead: resume the reviewer %s (SendMessage to its id) and ask it to give '
                      'its full final lines again: each Done-when: line, the Checks: line' % RID,
                      out)
        self.assertIn('and the Verdict: line', out)
        plant(self.home, RID, handback_turn(report('LAND', tip=self.tip).replace(', copies PASS', '')))
        self.assertIn("the reviewer %s's Checks: line has copies missing" % RID, self.assert_refused())

    def test_a_plain_land_over_an_unmet_done_when_is_refused(self):
        unmet = 'Done-when: EX-1 (c) UNMET - no test names it'
        plant(self.home, RID, handback_turn(report('LAND WITH FOLLOW-UP', unmet, self.tip)))
        out = self.assert_refused(**{'--verdict': 'LAND'})
        self.assertIn('--verdict LAND, but the reviewer %s reports %s' % (RID, unmet), out)
        self.assertIn('\nInstead: queue it with --verdict "LAND WITH FOLLOW-UP" --follow-up <ID>', out)
        with self.backlog({'EX-9': 'pulled'}):
            code, out, err = self.add(**{'--verdict': 'LAND WITH FOLLOW-UP', '--follow-up': 'EX-9'})
        self.assertEqual(code, 0, (out, err))

    def test_land_with_follow_up_needs_an_open_follow_up(self):
        """The CLI wiring; verdicts.follow_up_why's cases are test_verdicts'."""
        plant(self.home, RID, handback_turn(report('LAND WITH FOLLOW-UP', tip=self.tip)))
        with self.backlog({'EX-9': 'open'}):
            out = self.assert_refused(**{'--verdict': 'LAND WITH FOLLOW-UP',
                                         '--follow-up': 'EX-CLOSED'})
        self.assertIn('--follow-up EX-CLOSED is no open record in the store', out)

    def test_a_store_that_cannot_be_read_is_not_done(self):
        """opener.follow_up_states's `why` is NOT DONE (exit 1), not a refusal."""
        plant(self.home, RID, handback_turn(report('LAND WITH FOLLOW-UP')))
        with mock.patch('kitlib.backlog.opener.follow_up_states',
                        return_value=(None, 'the PM data worktree cannot be read')) as got:
            code, out, err = self.add(**{'--verdict': 'LAND WITH FOLLOW-UP', '--follow-up': 'EX-9'})
        self.assertEqual(code, 1, (out, err))
        self.assertIn('NOT DONE', out + err)
        self.assertIn('the --follow-up records cannot be checked: the PM data worktree cannot be '
                      'read; nothing was queued', out + err)
        self.assertEqual(got.call_args[0][1], ['EX-9'])
        self.assertEqual(queueing.follow_up_states('/r', [], 'kit/a', self.tip, None), {})

    def test_a_follow_up_the_landing_closes_is_refused(self):
        """The CLI wiring: the read gets --branch, the reviewed --tip and main as fetched;
        verdicts.follow_up_why's cases are test_verdicts', the read's test_follow_up_states'."""
        plant(self.home, RID, handback_turn(report('LAND WITH FOLLOW-UP', tip=self.tip)))
        with mock.patch('kitlib.backlog.opener.follow_up_states',
                        return_value=({'EX-9': ('pulled', True, True)}, None)) as got:
            out = self.assert_refused(**{'--verdict': 'LAND WITH FOLLOW-UP',
                                         '--follow-up': 'EX-9'})
        self.assertIn('--follow-up EX-9 is a record this branch holds pulled, and its landing '
                      'closes it', out)
        self.assertIn('\nInstead: if no Closes: EX-9 line is on it and the branch lands one part '
                      'of EX-9', out)
        self.assertEqual(got.call_args[0][1:],
                         (['EX-9'], 'kit/a', self.tip, queueing.main_as_fetched(self.repo.root)[0]))

    def new_class_branch(self):
        wt, tip = self.branch('b', {'pkg/mod.py': 'class Fresh:\n    pass\n',
                                    'tests/test_mod.py': 'class TestFresh:\n    pass\n'})
        return wt, tip, {'--branch': 'kit/b', '--tip': tip,
                         '--range': '%s..%s' % (self.main[:10], tip[:10])}

    def test_a_new_source_needs_an_approved_design_review(self):
        """add reads the approval off the records the branch holds pulled (verdicts.design_approval,
        its cases test_verdicts'): a leftover kit-design-review file naming an approving analyst in the
        git dir approves nothing."""
        wt, tip, over = self.new_class_branch()
        plant(self.home, RID, handback_turn(report('LAND', tip=tip)))
        plant(self.home, RID2, handback_turn(DESIGN), role=ANALYST)
        gd = self.repo.git('rev-parse', '--absolute-git-dir', cwd=wt).strip()
        with open(os.path.join(gd, 'kit-design-review'), 'w', encoding='utf-8') as f:
            f.write(RID2 + '\n')
        lead = 'the diff adds pkg/mod.py, pkg/mod.py:Fresh, but the branch has no approved design review: '

        def add(rows, refused=True):
            with mock.patch('kitlib.backlog.opener.branch_designs', return_value=(rows, None)) as read:
                got = self.assert_refused(**over) if refused else self.add(**over)
            self.assertEqual(read.call_args[0][1], 'kit/b')
            return got
        out = add([])
        self.assertIn(lead + 'it holds no pulled record', out)
        self.assertTrue(out.strip().endswith(V.DESIGN_INSTEAD), out)
        self.assertIn(lead + 'the `## Design` of FOO is not the design its review approved',
                      add([('FOO', False, RID2, False)]))
        code, out, err = add([('FOO', False, RID2, True)], refused=False)
        self.assertEqual((code, out.strip().splitlines()[-1]), (0, 'QUEUED kit/b %s' % tip), err)

    def design(self, wt, *args):
        """`(code, stdout, stderr)` of `verdict.py design -C <wt>` with `args` (run_tool's -C is the main checkout)."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = self.tool.main(['design', '-C', wt] + list(args))
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def test_design_needs_its_words_and_writes_nothing_on_a_review_that_does_not_approve(self):
        """`verdict.py design` publishes onto the record alone (verdicts.publish_design, its record write in
        tests/landing/test_verdicts.py RecordApproval): without --record or --review it is usage, and a review
        that does not approve, or names another branch too, is REFUSED (exit 2) with nothing written."""
        wt = self.new_class_branch()[0]
        gd = self.repo.git('rev-parse', '--absolute-git-dir', cwd=wt).strip()
        before = sorted(os.listdir(gd))
        for args in (('--review', RID), ('--record', 'FOO'), ('--no-such', 'x')):
            with self.subTest(args=args):
                code, out, err = self.design(wt, *args)
                self.assertEqual(code, 2, (out, err))
                self.assertIn('USAGE:', err)
        for name, report, why in (('two branches', DESIGN + '\nBranch: kit/other', 'does not name kit/b alone'),
                                  ('revise', DESIGN.replace('APPROVE', 'REVISE'), 'said REVISE')):
            with self.subTest(name):
                plant(self.home, RID, handback_turn(report), role=ANALYST)
                code, out, err = self.design(wt, '--record', 'FOO', '--review', RID)
                self.assertEqual(code, 2, (out, err))
                self.assertTrue(out.startswith('REFUSED: not published: '), out)
                self.assertIn(why, out)
                self.assertIn('nothing was written', out)
                self.assertTrue(out.strip().endswith(V.DESIGN_INSTEAD), out)
                self.assertEqual(sorted(os.listdir(gd)), before)
        self.assertEqual(V.entries(self.repo.common_dir()), [])

    def test_new_sources_leaves_out_tests_renames_and_moved_classes(self):
        body = 'class Fresh:\n' + ''.join('    x%d = %d\n' % (i, i) for i in range(12))
        wt, t1 = self.branch('c', {'pkg/mod.py': body, 'notes.txt': 'x\n'})
        self.assertEqual(queueing.new_sources(self.repo.root, '%s..%s' % (self.main, t1)),
                         ['pkg/mod.py', 'pkg/mod.py:Fresh'])
        os.makedirs(os.path.join(wt, 'lib'))
        self.repo.git('mv', 'pkg/mod.py', 'lib/mod.py', cwd=wt)
        self.repo.write('lib/mod.py', body + '\n\nclass Second:\n    pass\n', root=wt)
        t2 = self.repo.commit('move', 'lib/mod.py', cwd=wt)
        self.assertEqual(queueing.new_sources(self.repo.root, '%s..%s' % (t1, t2)),
                         ['lib/mod.py:Second'])
        # diff.noprefix changes nothing (the prefixes are given), and a path holding a space,
        # which git ends with a tab on its ---/+++ lines, is read whole
        self.repo.git('config', 'diff.noprefix', 'true')
        self.repo.write('lib/my mod.py', 'class Spaced:\n    pass\n', root=wt)
        t3 = self.repo.commit('spaced', 'lib/my mod.py', cwd=wt)
        self.assertEqual(queueing.new_sources(self.repo.root, '%s..%s' % (t2, t3)),
                         ['lib/my mod.py', 'lib/my mod.py:Spaced'])
        with self.assertRaises(VE.VerdictError):
            queueing.new_sources(self.repo.root, 'nosuch..%s' % t2)

    def test_new_sources_leaves_out_what_a_sync_merge_brought_from_main(self):
        """The observed refusal: a range from the pre-sync tip counted main's files as added."""
        wt, t1 = self.branch('s', {'pkg/own.py': 'class Own:\n    pass\n'})
        self.repo.write('pkg/from_main.py', 'class FromMain:\n    pass\n')
        landed = self.repo.commit('main moves', 'pkg/from_main.py')
        self.repo.git('push', '-q', 'origin', 'main')
        self.repo.git('merge', '-q', '--no-edit', landed, cwd=wt)
        t2 = self.repo.git('rev-parse', 'HEAD', cwd=wt).strip()
        rng = '%s..%s' % (t1, t2)
        self.assertEqual(queueing.new_sources(self.repo.root, rng), [])
        # the branch's own file is still new
        self.assertEqual(queueing.new_sources(self.repo.root, '%s..%s' % (self.main, t2)),
                         ['pkg/own.py', 'pkg/own.py:Own'])
        # main unreadable keeps today's answer: nothing is loosened
        with mock.patch.object(queueing, 'main_as_fetched', return_value=(None, 'no ref')):
            self.assertEqual(queueing.new_sources(self.repo.root, rng),
                             ['pkg/from_main.py', 'pkg/from_main.py:FromMain'])
        # a class main adds to a file that already exists is left out the same way
        self.repo.write('pkg/from_main.py', 'class FromMain:\n    pass\n\n\nclass Later:\n    pass\n')
        landed = self.repo.commit('main adds a class', 'pkg/from_main.py')
        self.repo.git('push', '-q', 'origin', 'main')
        self.repo.git('merge', '-q', '--no-edit', landed, cwd=wt)
        t3 = self.repo.git('rev-parse', 'HEAD', cwd=wt).strip()
        rng = '%s..%s' % (t2, t3)
        self.assertEqual(queueing.new_sources(self.repo.root, rng), [])
        with mock.patch.object(queueing, 'main_as_fetched', return_value=(None, 'no ref')):
            self.assertEqual(queueing.new_sources(self.repo.root, rng), ['pkg/from_main.py:Later'])


class SkillIds(unittest.TestCase):
    """The ids skill specialty-review gives are the ones verdict.py add checks."""

    def test_the_skill_lists_both_constants_in_order(self):
        from kitlib.gate import steps
        path = os.path.join(os.path.dirname(steps.KIT_TOOLS), 'content', 'skills',
                            'specialty-review', 'SKILL.md')
        with open(path, encoding='utf-8') as f:
            text = f.read()
        design, code = text.split('## Code review', 1)
        ids = lambda part: re.findall(r'^\d+\. \*\*[^*]+\*\* \(`([a-z-]+)`\)', part, re.M)
        self.assertEqual(tuple(ids(design)), V.DESIGN_CHECKS)
        listed = ids(code) + list(re.findall(r'as `(\w+)`, `(\w+)`, `(\w+)` and `(\w+)`', code)[0])
        self.assertEqual(sorted(listed), sorted(V.CODE_CHECKS))
        for part, want in ((design, V.DESIGN_CHECKS), (text.split('## Report', 1)[1], V.CODE_CHECKS)):
            line = re.search(r'`(Checks: [^`]+)`', part).group(1)     # the line template
            self.assertEqual(tuple(V.checks_of(line)), want)


class ReadVerdict(unittest.TestCase):
    def test_spaced_truncated_and_lookalike_decisions_read_the_same_on_both_hosts(self):
        home = temp_home(self, prefix='kit-verdict-spacing-')
        conditional = 'LAND WITH FOLLOW-UP'
        for text, want in (
                ('Verdict: LAND  WITH FOLLOW-UP', conditional),
                ('**Verdict:** land\twith\tfolLow up', conditional),
                ('Verdict: land with  followup', conditional),
                ('Verdict: `land with follow  up`', conditional),
                ('Verdict: LAND W\u0130TH FOLLOW-UP', conditional),    # a look-alike never downgrades
                ('Verdict: LAND WITH', None),
                ('Verdict: LAND WITH unknown condition', None),
                ('Verdict: LAND (with follow-up EX-1)', None),
                ('Verdict: LAND, with follow-up', None),
                ('Verdict: LAND + follow-up', None),
                ('Verdict: LAND (two nits)', 'LAND'),
                ('Verdict: LAND if a test passes', 'LAND'),
                ('Verdict: send\tback', 'SEND BACK'),
                ('**Verdict:** `send back` - two defects', 'SEND BACK'),
                ('Verdict: SEND BAC\u212a', 'SEND BACK'),
                ('Verdict: SEND', None),
                ('Verdict: LAND\nVerdict: LAND  WITH FOLLOW-UP or SEND BACK', None),
                ('Verdict: LAND  WITH FOLLOW-UP\nVerdict: pending', None)):
            with self.subTest(text=text):
                native.plant(home, native.records(report=text))
                self.assertEqual(CODEX.agent_verdict()(native.CHILD, {'CODEX_HOME': home}),
                                 (True, want, text))
                self.assertEqual(AM.report_verdict(text), want)

    def test_the_last_anchored_line_of_the_final_report(self):
        cases = [
            ('Verdict: LAND', 'LAND'),
            ('Verdict: LAND WITH FOLLOW-UP', 'LAND WITH FOLLOW-UP'),
            ('verdict: send back - two defects', 'SEND BACK'),
            ('- **Verdict**: LAND', 'LAND'),
            ('Verdict: SEND BACK\nlater text\nVerdict: LAND', 'LAND'),
            ('The verdict: LAND is wrong here', None),      # not anchored at the line start
            ('Verdict: maybe', None),
            ('Verdict: LANDED', None),
            ('`Verdict: SEND BACK`', 'SEND BACK'),          # backticks around the line ...
            ('Verdict: `LAND`', 'LAND'),                    # ... or around the verdict
            ('**Verdict:** `LAND WITH FOLLOW-UP`', 'LAND WITH FOLLOW-UP'),
            ('`Verdict`: send back', 'SEND BACK'),
            ('Verdict: LAND or SEND BACK', None),            # two verdicts named: neither is read
            ('Verdict: `LAND` / `SEND BACK`', None),
            ('Verdict: LAND\nVerdict: LAND or SEND BACK', None),   # an earlier line never stands in
            ('Verdict: SEND BACK\nVerdict: pending', None),
            ('', None),
        ]
        for text, want in cases:
            self.assertEqual(AM.report_verdict(text), want, text)


if __name__ == '__main__':
    unittest.main()
