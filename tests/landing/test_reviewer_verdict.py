"""tools/verdict.py add reads the reviewer's final `Verdict:` line from its subagent transcript
(hosts.claude.adapter.agent_models.verdict, reached through ADAPTER.agent_verdict();
kitlib.landing.verdicts.seen_verdicts and reviewer_verdict_why) and refuses LAND over a SEND BACK,
on the scratch repository of tests/gate/fixtures.py GateRepoCase and transcripts planted under a
temp home: no real config folder is read. tools/verdict.py design tells who runs it from the same
planted transcripts, the process tree stubbed."""
import datetime
import json
import os
import re
import shutil
import unittest
from unittest import mock

from hosts.claude.adapter import agent_models as AM
from kitlib import platform
from kitlib.backlog import record as RECORD
from kitlib.host import registry
from kitlib.landing import verdicts as V
from kitlib.records import verdict_entry as VE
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


def call_turn(command, cwd='', tool='Bash', age=0, key='command', tid='toolu_9'):
    """A pending tool call as Claude Code records it, stamped `age` seconds ago."""
    when = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=age)
    return {'type': 'assistant', 'cwd': cwd, 'timestamp': when.strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z',
            'message': {'role': 'assistant', 'model': MODEL, 'content': [
                {'type': 'tool_use', 'id': tid, 'name': tool, 'input': {key: command}}]}}


def result_turn(text='done', tid='toolu_9'):
    return {'type': 'user', 'message': {'role': 'user', 'content': [
        {'type': 'tool_result', 'tool_use_id': tid, 'content': text}]}}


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

    def plant_main(self, *turns):
        """The transcript of the main session itself."""
        d = os.path.join(self.home, '.claude', 'projects', 'Q--repo')
        os.makedirs(d, exist_ok=True)
        return write_turns(os.path.join(d, 'sess-1.jsonl'), turns)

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
        with mock.patch.dict(os.environ, {'PM_KIT_HOST': 'codex'}):
            self.assertIsNone(self.tool.verdict_reader())
            code, out, err = self.add()
            self.assertEqual((code, out.strip()), (0, 'QUEUED kit/a %s' % self.tip), err)
        self.assertIs(self.tool.verdict_reader(), AM.verdict)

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
        """verdict.py's backlog store read, as `states` ({id: state}; an id missing: no record)."""
        return mock.patch.object(self.tool, 'follow_up_states',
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
        self.assertIn("the reviewer %s's Checks: line lacks copies" % RID, self.assert_refused())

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
        self.assertEqual(self.tool.follow_up_states('/r', [], 'kit/a', self.tip, None), {})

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
        self.assertIn('\nInstead: if the branch lands one part of EX-9', out)
        self.assertEqual(got.call_args[0][1:],
                         (['EX-9'], 'kit/a', self.tip, self.tool.main_as_fetched(self.repo.root)[0]))

    def new_class_branch(self):
        wt, tip = self.branch('b', {'pkg/mod.py': 'class Fresh:\n    pass\n',
                                    'tests/test_mod.py': 'class TestFresh:\n    pass\n'})
        return wt, tip, {'--branch': 'kit/b', '--tip': tip,
                         '--range': '%s..%s' % (self.main[:10], tip[:10])}

    def design(self, rid, session='coord-1'):
        return self.run_tool('design', '--branch', 'kit/b', '--design-reviewer-id', rid, '--session', session)

    def command(self, branch='kit/b', rest=None, before=''):
        """The shell line of a `verdict.py design` call; `rest` in place of its -C."""
        rest = '-C "%s"' % self.repo.root.replace('\\', '/') if rest is None else rest
        return '%spython "Q:/kit/tools/verdict.py" design --branch %s %s' % (before, branch, rest)

    def own_call(self, branch='kit/b'):
        """verdict.py design with no reviewer named, run in session sess-1."""
        with mock.patch.dict(os.environ, {'CLAUDE_CODE_SESSION_ID': 'sess-1'}):
            return self.run_tool('design', '--branch', branch)

    def assert_no_approval(self, got, want, branch='kit/b'):
        code, out, err = got
        self.assertEqual(code, 2, (out, err))
        self.assertTrue(out.startswith('REFUSED: '), out)
        self.assertIn(want, out)
        self.assertIn('nothing was recorded', out)
        self.assertTrue(out.strip().endswith(V.DESIGN_INSTEAD), out)
        self.assertIsNone(V.read_design(self.repo.root, branch))

    def assert_recorded(self, got, rid=RID):
        code, out, err = got
        self.assertEqual((code, out.strip()), (0, 'DESIGN APPROVED kit/b by %s' % rid), err)
        stored = V.read_design(self.repo.root, 'kit/b')
        self.assertEqual((stored['design_reviewer_id'], stored['session']), (rid, 'sess-1'))

    def test_the_design_reviewer_records_its_own_approval(self):
        """Each row an analyst's call right after its blocks: the plain form, a two-block report run
        for the branch approved, a folder the line changes to first, and PowerShell."""
        wt = self.new_class_branch()[0].replace('\\', '/')
        two = 'Branch: kit/a\n' + DESIGN.split('\n', 1)[1].replace('APPROVE', 'REVISE') + '\n\n' + DESIGN
        for text, call in (
                (DESIGN, call_turn(self.command())),
                (two, call_turn(self.command())),
                (DESIGN, call_turn(self.command(rest='', before='cd "%s" && ' % wt))),
                (DESIGN, call_turn(self.command(rest='', before='Set-Location "%s"; ' % wt), tool='PowerShell')),
                (DESIGN, call_turn(self.command().replace('Q:/kit/', '$KIT/'))),
                (DESIGN, call_turn('& python Q:\\kit\\tools\\verdict.py design `\n--branch=kit/b', wt, 'PowerShell')),
                (DESIGN, call_turn(self.command(rest='').replace('--branch', '--bran'), wt))):
            with self.subTest(call=call):
                plant(self.home, RID, text_turn(text), call, role=ANALYST)
                self.assert_recorded(self.own_call())
                os.remove(V.design_path(self.repo.root, 'kit/b'))

    def test_the_coordinators_call_in_the_reviewers_name_is_refused(self):
        """In its own session, and by naming an approving analyst from inside its session."""
        self.new_class_branch()
        self.plant_main(text_turn(DESIGN), call_turn(self.command()))
        self.assert_no_approval(self.own_call(), "it is the main session's call; only the design reviewer")
        plant(self.home, RID, handback_turn(DESIGN), role=ANALYST)
        with mock.patch.dict(os.environ, {'CLAUDE_CODE_SESSION_ID': 'sess-1'}):
            self.assert_no_approval(self.design(RID, 'sess-1'), 'it runs in an agent session')

    def test_the_builders_call_is_refused(self):
        self.new_class_branch()
        plant(self.home, RID, text_turn(DESIGN), call_turn(self.command()), role=BUILDER)
        self.assert_no_approval(self.own_call(), 'it is the call of %s, an agent of type %s' % (RID, BUILDER))
        plant(self.home, RID2, handback_turn(DESIGN), role=ANALYST)
        with mock.patch.dict(os.environ, {'CLAUDE_CODE_SESSION_ID': 'sess-1'}):
            self.assert_no_approval(self.design(RID2), 'it runs in an agent session')

    def test_another_agent_or_an_unapproved_reviewer_is_refused(self):
        """Each row: the refusal's words, then the turns planted as agents' transcripts ((id, role,
        turns)) or the main session's (role MAIN), each on its own."""
        MAIN = 'main'
        unseen = "no call the tool can read in this session's transcripts makes it"
        wt = self.new_class_branch()[0].replace('\\', '/')
        at = self.command()
        checks = DESIGN.split('\n')[1]
        a_revise = 'Branch: kit/a\n%s\nDesign: REVISE\n' % checks

        def said(text):
            return [(RID, ANALYST, (text_turn(text), call_turn(at)))]

        def made(call, *more):
            return [(RID, ANALYST, (text_turn(DESIGN), call) + more)]
        none = 'has no Branch: block for kit/b'
        rows = [
            ('REVISE', 'said REVISE', said(DESIGN.replace('APPROVE', 'REVISE'))),
            ('a check missing', 'line lacks layering', said(DESIGN.replace(', layering PASS', ''))),
            ('no Design: line', 'gave no Design: line', said('Branch: kit/b\n' + checks)),
            ('no Checks: line', 'line lacks home', said('Branch: kit/b\nDesign: APPROVE')),
            ('no Branch: line', none, said(DESIGN.split('\n', 1)[1])),
            ('another branch only', none, said(DESIGN.replace('kit/b', 'kit/a'))),
            ('its block after another, no lines of its own', 'gave no Design: line',
             said(DESIGN.replace('kit/b', 'kit/a') + '\nBranch: kit/b')),
            ('two blocks for it', 'has 2 blocks for kit/b', said(DESIGN + '\n' + DESIGN)),
            ('nothing said', none, [(RID, ANALYST, (call_turn(at),))]),
            ('text after the blocks', none, [
                (RID, ANALYST, (text_turn(DESIGN), text_turn('Recording it now.'), call_turn(at)))]),
            ('no meta file', 'an agent of type unknown', [(RID, None, (text_turn(DESIGN), call_turn(at)))]),
            ('another agent', 'an agent of type pm-kit:helper',
             [(RID, 'pm-kit:helper', (text_turn(DESIGN), call_turn(at)))]),
            ('two agents calling', '2 pending calls', made(call_turn(at)) + [
                (RID2, BUILDER, (call_turn(at),))]),
            ('an agent and the main session', '2 pending calls', made(call_turn(at)) + [
                ('sess-1', MAIN, (call_turn(at),))]),
            ('two calls in one', '2 pending calls', made(call_turn(at), call_turn(at, tid='toolu_10'))),
            ('kit/bb', unseen, made(call_turn(self.command('kit/bb')))),
            ('kit/B', unseen, made(call_turn(self.command('kit/B')))),
            ('another repository', unseen, made(call_turn(self.command(
                rest='-C "%s"' % self.repo.remote.replace('\\', '/')), wt))),
            ('another subcommand', unseen, made(call_turn(at.replace(' design ', ' carry ')))),
            ('another script', unseen, made(call_turn(at.replace('verdict.py', 'other.py')))),
            ('a word the text does not show', unseen, made(call_turn(self.command(rest='-C "$WT"'), wt))),
            ('-h', unseen, made(call_turn(at + ' -h'))),
            ('a folder that cannot be told', unseen, made(call_turn(self.command(before='cd "$WT" && '), wt))),
            ('a cd that may have failed', unseen, made(call_turn(self.command(before='cd no-such-dir; '), wt))),
            ('already answered', unseen, made(call_turn(at), result_turn())),
            ('in the background', unseen, made(call_turn(at), result_turn('Command running in background'))),
            ('stale', unseen, made(call_turn(at, age=AM.RECENT_S + 60))),
            ('stale, in a live main transcript', unseen, [
                ('sess-1', MAIN, (call_turn(at, age=AM.RECENT_S + 60), text_turn('on')))]),
            ('no stamp', unseen, made(dict(call_turn(at), timestamp=None))),
            ('an Agent prompt quoting it', unseen, made(call_turn(at, tool='Agent', key='prompt'))),
            ('another tool with a command', unseen, made(call_turn(at, tool='Monitor'))),
            ('before the tail', unseen, made(call_turn(at), tool_turn(), text_turn('x' * 9000))),
        ]
        top = os.path.join(self.home, '.claude', 'projects', 'Q--repo')
        for name, want, planted in rows:
            with self.subTest(name):
                shutil.rmtree(top, ignore_errors=True)
                for rid, role, turns in planted:
                    self.plant_main(*turns) if role == MAIN else plant(self.home, rid, *turns, role=role)
                with mock.patch.object(AM, 'TAIL_BYTES', 8000 if name == 'before the tail' else AM.TAIL_BYTES):
                    self.assert_no_approval(self.own_call(), want)
        with self.subTest('kit/a of a two-block report'):
            shutil.rmtree(top)
            plant(self.home, RID, text_turn(a_revise + DESIGN), call_turn(self.command('kit/a')), role=ANALYST)
            self.assert_no_approval(self.own_call('kit/a'), 'said REVISE', 'kit/a')
        approving = (text_turn(DESIGN), call_turn(at))
        with self.subTest('a transcript long unwritten'):
            os.utime(plant(self.home, RID, *approving, role=ANALYST), (1700000000, 1700000000))
            self.assert_no_approval(self.own_call(), unseen)
        with self.subTest('another session, and none'):
            plant(self.home, RID, *approving, role=ANALYST)
            for env in ({'CLAUDE_CODE_SESSION_ID': 'sess-2'}, {}):
                with mock.patch.dict(os.environ, env):
                    self.assert_no_approval(self.run_tool('design', '--branch', 'kit/b'), unseen)
        with self.subTest('no config folder named'), mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': ''}):
            self.assert_no_approval(self.own_call(), unseen)
        with self.subTest('a host with no pending-call reader'), mock.patch.dict(os.environ, {'PM_KIT_HOST': 'codex'}):
            self.assert_no_approval(self.own_call(), 'this host cannot tell who runs it')
        with self.subTest('its report cannot be read'), mock.patch.object(AM, 'file_final_report', return_value=None):
            self.assert_no_approval(self.own_call(), 'cannot be read')
        self.assert_recorded(self.own_call())           # what the rows above change is all that refused them

    def test_the_owners_named_form_is_refused_under_any_agent_host(self):
        """registry.hostless_caller, alone and through the CLI: the owner's plain terminal alone records."""
        image = lambda name: name + ('.exe' if platform.NAME == 'windows' else '')
        clean = [image('python'), image('pwsh')]

        def unreadable():
            raise OSError('no snapshot')
        self.new_class_branch()
        plant(self.home, RID, handback_turn(DESIGN), role=ANALYST)
        rows = [(tree, {}, want) for tree, want in (
            (unreadable, "could not be read (OSError), so it is not taken as the owner's"),
            (lambda: clean + [image('node')], 'it runs under %s, a ' % image('node')),
            (lambda: [image('CODEX')] + clean, 'it runs under %s, a ' % image('codex')))]
        rows += [(lambda: clean, {name: 'x'}, 'it runs in an agent session (%s is set)' % name)
                 for name in registry.union('session_env')]
        self.assertEqual(len(rows), 5)
        for tree, env, want in rows:
            with self.subTest(want=want, env=env):
                self.assertIn(want, registry.hostless_caller(tree, environ=env) or '')
                with mock.patch.object(registry, 'ancestor_images', tree), mock.patch.dict(os.environ, env), \
                        mock.patch.object(self.tool, 'verdict_reader') as read:
                    self.assert_no_approval(self.design(RID), want)
                read.assert_not_called()
        self.assertIn('could not be read', registry.hostless_caller(lambda: clean, os.path.join(self.home, 'no.json'), {}))
        self.assertIsNone(registry.hostless_caller(lambda: clean, environ={}))
        with mock.patch.object(registry, 'ancestor_images', lambda: clean):
            code, out, err = self.design(RID, 'sess-1')
        self.assert_recorded((code, out, err))

    def test_the_owners_form_is_judged_on_the_branchs_own_block(self):
        self.new_class_branch()
        plant(self.home, RID, handback_turn(DESIGN.replace('kit/b', 'kit/a')))
        self.assert_no_approval(self.design(RID), 'has no Branch: block for kit/b')

    def test_the_reviewer_and_session_are_given_together(self):
        self.new_class_branch()
        for half in (('--design-reviewer-id', RID), ('--session', 'coord-1')):
            code, out, err = self.run_tool('design', '--branch', 'kit/b', *half)
            self.assertEqual((code, out), (2, ''), half)
            self.assertIn('USAGE: --design-reviewer-id and --session are given together', err)

    def test_a_new_source_needs_an_approved_design_review(self):
        wt, tip, over = self.new_class_branch()
        plant(self.home, RID, handback_turn(report('LAND', tip=tip)))
        out = self.assert_refused(**over)
        self.assertIn('the diff adds pkg/mod.py, pkg/mod.py:Fresh, but no design approval is recorded', out)
        self.assertTrue(out.strip().endswith(V.DESIGN_INSTEAD), out)
        plant(self.home, RID2, handback_turn(DESIGN.replace('APPROVE', 'REVISE')))
        code, out, _ = self.design(RID2)
        self.assertEqual(code, 2, out)
        self.assertIn('REFUSED: the design reviewer %s said REVISE' % RID2, out)
        self.assertIsNone(V.read_design(wt, 'kit/b'))
        with open(os.path.join(self.repo.git('rev-parse', '--absolute-git-dir', cwd=wt).strip(),
                               V.DESIGN_FILE), 'w', encoding='utf-8') as f:   # the coordinator's own, by hand
            json.dump({'branch': 'kit/b', 'design_reviewer_id': 'coord-1', 'session': 'coord-1',
                       'approved_utc': '2026-01-01T00:00:00Z'}, f)
        self.assertEqual(V.read_design(wt, 'kit/b')['design_reviewer_id'], 'coord-1')
        self.assertIn("the coordinator's own (coord-1)", self.assert_refused(**over))
        plant(self.home, RID2, handback_turn(DESIGN))
        code, out, err = self.design(RID2)
        self.assertEqual((code, out.strip().splitlines()[-1]), (0, 'DESIGN APPROVED kit/b by %s' % RID2), err)
        code, out, err = self.add(**over)
        self.assertEqual((code, out.strip().splitlines()[-1]), (0, 'QUEUED kit/b %s' % tip), err)

    def test_a_design_review_with_no_transcript_or_reader_is_recorded_with_a_note(self):
        wt, _, _ = self.new_class_branch()
        code, out, err = self.design(RID2)
        self.assertEqual(code, 0, (out, err))
        self.assertIn('NOTE: the design review is not checked: no transcript found for the design '
                      'reviewer id %s' % RID2, out)
        with mock.patch.dict(os.environ, {'PM_KIT_HOST': 'codex'}):
            code, out, err = self.design(RID2)
            self.assertEqual(code, 0, (out, err))
            self.assertIn('NOTE: the design review is not checked: this host has no transcript '
                          'reader', out)
        self.assertEqual(V.read_design(wt, 'kit/b')['design_reviewer_id'], RID2)
        code, out, _ = self.run_tool('design', '--branch', 'kit/nosuch', '--design-reviewer-id', RID,
                                     '--session', 'coord-1')
        self.assertEqual(code, 1, out)
        self.assertIn('NOT DONE: no linked worktree has kit/nosuch checked out', out)

    def test_the_coordinators_own_design_approval_is_refused_on_any_host(self):
        """The classifier's case: `design --design-reviewer-id <the session>` is refused by the tool
        itself, so a host with no reader and no classifier (Codex) refuses it too."""
        wt, _, _ = self.new_class_branch()
        for env in ({}, {'PM_KIT_HOST': 'codex'}):
            for rid in ('coord-1', ' Coord-1 '):
                with mock.patch.dict(os.environ, env):
                    code, out, err = self.design(rid)
                self.assertEqual(code, 2, (env, rid, out, err))
                self.assertTrue(out.startswith("REFUSED: the design reviewer %s is the session "
                                               "recording it, the coordinator's own approval; "
                                               'nothing was recorded' % rid.strip()), out)
                self.assertTrue(out.strip().endswith(V.DESIGN_INSTEAD), out)
                self.assertNotIn('NOTE:', out)
                self.assertIsNone(V.read_design(wt, 'kit/b'))

    def test_new_sources_leaves_out_tests_renames_and_moved_classes(self):
        body = 'class Fresh:\n' + ''.join('    x%d = %d\n' % (i, i) for i in range(12))
        wt, t1 = self.branch('c', {'pkg/mod.py': body, 'notes.txt': 'x\n'})
        self.assertEqual(self.tool.new_sources(self.repo.root, '%s..%s' % (self.main, t1)),
                         ['pkg/mod.py', 'pkg/mod.py:Fresh'])
        os.makedirs(os.path.join(wt, 'lib'))
        self.repo.git('mv', 'pkg/mod.py', 'lib/mod.py', cwd=wt)
        self.repo.write('lib/mod.py', body + '\n\nclass Second:\n    pass\n', root=wt)
        t2 = self.repo.commit('move', 'lib/mod.py', cwd=wt)
        self.assertEqual(self.tool.new_sources(self.repo.root, '%s..%s' % (t1, t2)),
                         ['lib/mod.py:Second'])
        # diff.noprefix changes nothing (the prefixes are given), and a path holding a space,
        # which git ends with a tab on its ---/+++ lines, is read whole
        self.repo.git('config', 'diff.noprefix', 'true')
        self.repo.write('lib/my mod.py', 'class Spaced:\n    pass\n', root=wt)
        t3 = self.repo.commit('spaced', 'lib/my mod.py', cwd=wt)
        self.assertEqual(self.tool.new_sources(self.repo.root, '%s..%s' % (t2, t3)),
                         ['lib/my mod.py', 'lib/my mod.py:Spaced'])
        with self.assertRaises(VE.VerdictError):
            self.tool.new_sources(self.repo.root, 'nosuch..%s' % t2)

    def test_new_sources_leaves_out_what_a_sync_merge_brought_from_main(self):
        """The observed refusal: a range from the pre-sync tip counted main's files as added."""
        wt, t1 = self.branch('s', {'pkg/own.py': 'class Own:\n    pass\n'})
        self.repo.write('pkg/from_main.py', 'class FromMain:\n    pass\n')
        landed = self.repo.commit('main moves', 'pkg/from_main.py')
        self.repo.git('push', '-q', 'origin', 'main')
        self.repo.git('merge', '-q', '--no-edit', landed, cwd=wt)
        t2 = self.repo.git('rev-parse', 'HEAD', cwd=wt).strip()
        rng = '%s..%s' % (t1, t2)
        self.assertEqual(self.tool.new_sources(self.repo.root, rng), [])
        # the branch's own file is still new
        self.assertEqual(self.tool.new_sources(self.repo.root, '%s..%s' % (self.main, t2)),
                         ['pkg/own.py', 'pkg/own.py:Own'])
        # main unreadable keeps today's answer: nothing is loosened
        with mock.patch.object(self.tool, 'main_as_fetched', return_value=(None, 'no ref')):
            self.assertEqual(self.tool.new_sources(self.repo.root, rng),
                             ['pkg/from_main.py', 'pkg/from_main.py:FromMain'])
        # a class main adds to a file that already exists is left out the same way
        self.repo.write('pkg/from_main.py', 'class FromMain:\n    pass\n\n\nclass Later:\n    pass\n')
        landed = self.repo.commit('main adds a class', 'pkg/from_main.py')
        self.repo.git('push', '-q', 'origin', 'main')
        self.repo.git('merge', '-q', '--no-edit', landed, cwd=wt)
        t3 = self.repo.git('rev-parse', 'HEAD', cwd=wt).strip()
        rng = '%s..%s' % (t2, t3)
        self.assertEqual(self.tool.new_sources(self.repo.root, rng), [])
        with mock.patch.object(self.tool, 'main_as_fetched', return_value=(None, 'no ref')):
            self.assertEqual(self.tool.new_sources(self.repo.root, rng), ['pkg/from_main.py:Later'])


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
