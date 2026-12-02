"""The backlog roles in the guard (docs/guard-jail-roles.md "Backlog roles"; docs/backlog.md "Roles"): a
subagent's backlog.py run that could take a row only the owner or the PM may take (roles.TOP,
policy.top_only), sorted without the record, is refused whatever its session and agent type; every
other row is the tool's own check, as the session (backlog-role); and code that imports kitlib.backlog, a write of the backlog's refs and an edit of
a folder store's record files are raw writes no agent session makes (backlog-raw-write). A main
session's backlog.py run is the tool's own check (tests/backlog/test_policy.py)."""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from kitlib.config import pmdata
from kitlib.host import agentname
from kitlib.backlog import policy, roles
from kitlib.git import cmd as gitcmd, repo
from kitlib.guard import backlogrole, context

from tests.gitfixture import TempRepo, fixture_env
from tests.home import temp_home
from tests.realgit import real_git

from . import world as W
from .claudehost import decide
from .world import event

COORDINATOR = {context.ROLE_ENV: 'coordinator'}
PM = {context.ROLE_ENV: 'pm'}
OID = 'a' * 40


class Base(unittest.TestCase):
    kit = None

    def setUp(self):
        self.w = W.World(kit=self.kit)
        self.addCleanup(self.w.cleanup)
        self.tool = W.fwd(os.path.join(self.w.kit_dir, 'tools', 'backlog.py'))
        self.wt = W.fwd(self.w.wt)
    def cmd(self, text, agent_type='worker', tool='Bash', sub=True, env=None, cwd=None):
        ev = event(tool, {'command': text, 'description': 'test'}, cwd or self.w.wt, sub, agent_type)
        return decide(ev, self.w.ctx(environ=env if env is not None else {}))

    def bl(self, args):
        return 'python "%s" -C "%s" %s' % (self.tool, self.wt, args)

    def allowed(self, d):
        self.assertIsNone(d, d and d.reason)

    def refused(self, d, rule='backlog-role'):
        self.assertIsNotNone(d, 'allowed')
        self.assertEqual((d.verdict, d.rule), ('deny', rule), d.reason)
        return d

    def denied(self, d):
        self.assertIsNotNone(d, 'allowed')
        self.assertEqual(d.verdict, 'deny', d.reason)


class Verbs(Base):
    def test_a_builder_reads_adds_and_pulls(self):
        for args in ('next', 'show X-1', 'list', 'add --summary "a thing" --scope s', 'pull X-1',
                     '--no-fetch show X-1', 'check'):
            with self.subTest(args):
                self.allowed(self.cmd(self.bl(args)))

    TOP_RUNS = ('set X-1 --priority 3', 'set X-1 --priority 1', 'set X-1 --priority -1', 'set X-1 --unset priority',
                'close X-1', 'retire X-1 --why w', 'delete X-1 --why w', 'retarget A B --apply', 'migrate --to main',
                'unblock X-1')
    SESSION_RUNS = ('set X-1 --session kit', 'clear-review X-1', 'set-status X-1 parked --q Q-1',
                    'block X-1 --owner-ask why', 'set X-1 --summary s --scope a', 'release X-1',
                    'block X-1 --on Y-1 --reason r', 'unblock X-1 --on Y-1')

    def test_a_subagent_takes_no_top_row(self):
        # roles.TOP's rows, sorted without the record (the strictest): a price, a held close, retire or delete, an
        # unblock that may clear the owner, a retarget
        for args in self.TOP_RUNS:
            with self.subTest(args):
                d = self.refused(self.cmd(self.bl(args)))
                self.assertIn('kitlib/backlog/roles.py TOP', d.reason)

    def test_every_other_row_is_the_session_s(self):
        # owner ruling 2026-12-02: no own pull is read; a parked record, delegated bookkeeping and a lead row
        # are the tool's own check, as the session
        for args in self.SESSION_RUNS:
            with self.subTest(args):
                self.allowed(self.cmd(self.bl(args)))

    def test_a_top_row_is_refused_whatever_the_session(self):
        for env in ({}, COORDINATOR, PM, {context.ROLE_ENV: 'owner'}, {context.ROLE_ENV: ''}):
            for agent_type in ('worker', 'pm', 'owner', 'general-purpose'):
                with self.subTest(env=env, agent_type=agent_type):
                    d = self.refused(self.cmd(self.bl('set X-1 --priority 1'), agent_type, env=env))
                    self.assertIn('set X-1 --priority 1', d.reason)
                    self.assertIn('-C "%s" set X-1 %s' % (self.wt, backlogrole.REST), d.instead)

    def test_the_refusal_names_the_row_and_the_session_form(self):
        d = self.refused(self.cmd(self.bl('close X-1')))
        self.assertIn('`close-held`', d.reason)
        self.assertIn('Report it to your session', d.reason)
        self.assertEqual(d.instead, 'python %s -C "%s" close X-1 %s' % (backlogrole.rules.kit_tool(
            self.w.ctx(environ={}), backlogrole.TOOL), self.wt, backlogrole.REST))

    def test_a_usage_run_is_the_tools(self):
        for args in ('', '--no-fetch', '-C "%s"' % self.wt, 'nosuchverb X-1'):
            with self.subTest(args):
                self.allowed(self.cmd('python "%s" %s' % (self.tool, args)))

    def test_a_dry_run_is_a_read(self):
        for args in ('retarget A B',):
            with self.subTest(args):
                self.allowed(self.cmd(self.bl(args)))

    def test_help_runs_nothing(self):
        for args in ('close X-1 --help', 'set X-1 --priority 1 -h', '--help'):
            with self.subTest(args):
                self.allowed(self.cmd(self.bl(args)))

    def test_help_passes_for_every_verb_under_every_role(self):
        # a worker's `-C "$W" add --help` was refused as set-text; every word literal or double-quoted
        for verb in policy.OPTIONS:
            for agent_type in roles.ROLES + ('general-purpose',):
                for args in ('-C "%s" %s --help' % (self.wt, verb), '-C "$W" %s -h' % verb):
                    with self.subTest(args, agent_type=agent_type):
                        self.allowed(self.cmd('python "%s" %s' % (self.tool, args), agent_type))

    def test_a_read_only_agent_takes_its_sessions_non_top_rows(self):
        # was test_a_reviewer_and_a_built_in_agent_only_read: its refusal half is test_a_subagent_takes_no_top_row
        for agent_type in ('reviewer', 'test-runner', 'analyst', 'general-purpose', 'Explore'):
            with self.subTest(agent_type):
                for args in ('show X-1', 'add --summary s', 'pull X-1'):
                    self.allowed(self.cmd(self.bl(args), agent_type))
                self.refused(self.cmd(self.bl('close X-1'), agent_type))

    def test_a_session_only_agent_type_takes_no_top_row(self):
        # was test_a_session_only_role_named_by_a_subagent_is_unlisted
        for agent_type in ('coordinator', 'pm', 'owner', 'deep-worker', 'consultant'):
            with self.subTest(agent_type):
                self.allowed(self.cmd(self.bl('add --summary s'), agent_type))
                self.refused(self.cmd(self.bl('set X-1 --priority 1'), agent_type))
                self.refused(self.cmd(self.bl('close X-1'), agent_type))

    def test_a_lander_does_not_close_with_the_tool(self):
        self.allowed(self.cmd(self.bl('add --summary s'), 'lander'))
        self.refused(self.cmd(self.bl('close X-1'), 'lander'))

    def test_a_prefixed_agent_type_is_its_role(self):
        self.allowed(self.cmd(self.bl('pull X-1'), agentname.PREFIX + 'worker'))
        self.refused(self.cmd(self.bl('close X-1'), agentname.PREFIX + 'worker'))

    def test_a_main_session_is_the_tools_own_check(self):
        for env in ({}, COORDINATOR, PM):
            with self.subTest(env=env):
                self.allowed(self.cmd(self.bl('close X-1'), sub=False, env=env))

    def test_a_word_the_guard_cannot_read(self):
        for args in ('$VERB X-1', 'set X-1 --priority $P', 'set X-1 $FLAG 2', '-C $W close X-1',
                     'set X-1 --prio 2'):
            with self.subTest(args):
                self.refused(self.cmd('python "%s" %s' % (self.tool, args)))

    def test_an_option_the_guard_does_not_know_is_named_with_a_form_that_works(self):
        # argparse takes a unique prefix of a long option: the refusal names the option and what the tool reads
        # it as, never an empty list of unread words
        kit = backlogrole.rules.kit_tool(self.w.ctx(environ={}), backlogrole.TOOL)
        d = self.refused(self.cmd(self.bl('set X-1 --summ s')))
        self.assertIn('`--summ` is `--summary` to the tool', d.reason)
        self.assertEqual(d.instead, 'python %s -C %s set X-1 --summary s' % (kit, self.wt))
        self.allowed(self.cmd(d.instead))
        d = self.refused(self.cmd(self.bl('set X-1 --unse priority')))
        self.assertIn('`--unse` is `--unset` to the tool', d.reason)
        self.assertIn('written in full it takes `', d.reason)
        self.assertEqual(d.instead, 'python %s -C "%s" set X-1 %s' % (kit, self.wt, backlogrole.REST))
        for args, said in (('set X-1 --prio 2', 'could be `--priority`'), ('set X-1 --nosuch 2', 'is no option')):
            with self.subTest(args):
                d = self.refused(self.cmd(self.bl(args)))
                self.assertIn(said, d.reason)
                self.assertNotIn('cannot read  ', d.reason)
                self.assertEqual(d.instead, 'python %s set --help' % kit)
                self.allowed(self.cmd(d.instead))

    def test_an_unread_word_that_could_be_a_price_says_write_them_out(self):
        for args in ('set X-1 $(cat f)', 'set X-1 --add-scope $p'):
            with self.subTest(args):
                d = self.refused(self.cmd(self.bl(args)))
                self.assertIn('write them out', d.reason)
                self.assertEqual(d.instead, backlogrole.literal_form(self.w.ctx(environ={})))
        for args in ('set X-1 --add-scope "$p"', 'show $i', '-C "$PWD" show X-1'):
            with self.subTest(args):
                self.allowed(self.cmd('python "%s" %s' % (self.tool, args)))


class Spellings(Base):
    def test_module_and_runpy_runs(self):
        for text in ('python -m tools.backlog close X-1', 'python -Bm tools.backlog close X-1',
                     'python -mtools.backlog close X-1', 'python -m runpy tools.backlog close X-1',
                     'py -3 -m tools.backlog set X-1 --priority 2', 'python3 tools/backlog.py close X-1',
                     'python "%s" close X-1' % self.tool.replace('/', '\\')):
            with self.subTest(text):
                self.refused(self.cmd(text))

    def test_nested_and_chained_runs(self):
        for text in ('cd "%s" && %s' % (self.wt, self.bl('close X-1')),
                     'bash -c \'%s\'' % self.bl('close X-1'),
                     'echo ok; %s' % self.bl('close X-1'),
                     'x=$(%s)' % self.bl('close X-1')):
            with self.subTest(text):
                self.refused(self.cmd(text))

    def test_powershell(self):
        for text in ('& python "%s" -C "%s" close X-1' % (self.tool, self.wt),
                     'python "%s" close X-1; Write-Output done' % self.tool,
                     'powershell -Command "python %s close X-1"' % self.tool):
            with self.subTest(text):
                self.refused(self.cmd(text, tool='PowerShell'))

    def test_start_process(self):
        """A Start-Process -ArgumentList run (rules.tool_run; commands._split_list): its words, a
        list or strings split as Windows splits them, are the tool's, judged for the role as any
        run. A double-quoted segment is ONE argument, as Windows hands it to the tool, so
        `--summary "x --priority 1"` is a summary, not a price."""
        for args in ("'%s','set','X-1','--priority','1'" % self.tool,
                     "'%s set X-1 --priority 1'" % self.tool,
                     "'%s','-C','%s','close','X-1'" % (self.tool, self.wt),
                     "'%s','-C %s close X-1'" % (self.tool, self.wt)):
            with self.subTest(args):
                d = self.refused(self.cmd('Start-Process python -ArgumentList %s' % args, tool='PowerShell'))
                self.assertIn('kitlib/backlog/roles.py', d.reason)
        for args in ("'%s','show','X-1'" % self.tool, "'%s next'" % self.tool,
                     "'%s','-C %s show X-1'" % (self.tool, self.wt)):
            with self.subTest(args):
                self.allowed(self.cmd('Start-Process python -ArgumentList %s' % args, tool='PowerShell'))
        self.allowed(self.cmd("Start-Process python -ArgumentList '%s -C %s set X-1 --summary \"x --priority 1\"'"
                              % (self.tool, self.wt), tool='PowerShell'))
        self.refused(self.cmd("Start-Process python -ArgumentList '%s -C %s set X-1 --summary x --priority 1'"
                              % (self.tool, self.wt), tool='PowerShell'))

    def test_a_powershell_word_holding_a_double_quote_is_unread(self):
        self.allowed(self.cmd("python \"%s\" -C \"%s\" set X-1 --scope 'a b'" % (self.tool, self.wt),
                              tool='PowerShell'))
        self.refused(self.cmd("python \"%s\" -C \"%s\" set X-1 --scope 'a \"--priority\" b'"
                              % (self.tool, self.wt), tool='PowerShell'))

    def test_a_mark_set_on_the_line_changes_nothing(self):
        for text, tool in (('PM_KIT_ROLE=coordinator %s' % self.bl('close X-1'), 'Bash'),
                           ('export PM_KIT_ROLE=coordinator; %s' % self.bl('close X-1'), 'Bash'),
                           ('env PM_KIT_ROLE=pm %s' % self.bl('set X-1 --priority 1'), 'Bash'),
                           ("$env:PM_KIT_ROLE='coordinator'; %s" % self.bl('close X-1'), 'PowerShell')):
            with self.subTest(text):
                self.refused(self.cmd(text, tool=tool))
        self.refused(self.cmd(self.bl('close X-1'), env=COORDINATOR))

    def test_a_variable_set_to_a_literal_on_the_line_is_that_literal(self):
        # commands_nested.literal_programs: a variable set once to a plain literal is read as it
        b, ps = 'B="python %s"; ' % self.tool, "$B = 'python'; & $B \"%s\" " % self.tool
        for text, tool in ((b + '$B show X-1', 'Bash'), (b + '${B} -C "%s" next' % self.wt, 'Bash'),
                           (ps + 'show X-1', 'PowerShell')):
            with self.subTest(text):
                self.allowed(self.cmd(text, tool=tool))
        for text, tool in ((b + '$B close X-1', 'Bash'), (ps + 'close X-1', 'PowerShell'),
                           ('B="$X"; $B "%s" close X-1' % self.tool, 'Bash')):
            with self.subTest(text):
                self.refused(self.cmd(text, tool=tool))

    def test_another_program_named_backlog_is_not_the_tool(self):
        for text in ('git log -- tools/backlog.py', 'grep close tools/backlog.py', 'cat docs/backlog.md'):
            with self.subTest(text):
                self.allowed(self.cmd(text))


class LandedBase(unittest.TestCase):
    """A subagent's python script file that is its repository's landed code is not judged by
    backlog-raw-write (the owner's ruling, trust landed code; backlogrole.landed_script): seen
    refused live, a repository's `python tools/daily_full.py --kit-tools <kit>/tools --plan` from
    a linked worktree, whose script imports kitlib.platform.windows and prints a backlog.py add
    line. Its bytes must be the blob at the local main, in a repository whose git common dir the
    session may not write; every other copy is judged as before. The fixture is a repository
    with no PM data record."""
    DAILY = 'tools/daily_full.py'
    SCRIPT = ('"""The daily run."""\nimport subprocess\nimport sys\n\nfrom kitlib.platform import windows\n\n\n'
              'def main():\n    print(\'python tools/backlog.py add --summary "the daily is red"\')\n'
              '    return subprocess.call([sys.executable, "--version"]) if windows else 0\n\n\n'
              "if __name__ == '__main__':\n    sys.exit(main())\n")

    def setUp(self):
        patch = mock.patch.dict(os.environ, fixture_env(), clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.home = temp_home(self)
        self.repo = TempRepo(bare_remote=True)
        self.addCleanup(self.repo.cleanup)
        self.repo.write(self.DAILY, self.SCRIPT)
        self.repo.commit('the daily', self.DAILY)
        self.wt = self.repo.worktree('wk')
        self.temp = tempfile.mkdtemp(prefix='kit-landed-')
        self.addCleanup(shutil.rmtree, self.temp, True)
        self.blob_reads = []
        real_run = gitcmd.run

        def run(args, cwd, *a, **kw):
            if 'cat-file' in args:
                self.blob_reads.append(list(args))
            return real_run(args, cwd, *a, **kw)
        p = mock.patch.object(gitcmd, 'run', run)
        p.start()
        self.addCleanup(p.stop)

    def daily(self, script=DAILY, cwd=None, tempdir=None):
        text = 'python %s --kit-tools %s/tools --plan' % (script, W.fwd(self.temp))
        return self.run_line(text, cwd, tempdir)

    def run_line(self, text, cwd=None, tempdir=None):
        ev = event('Bash', {'command': text, 'description': 'test'}, W.fwd(cwd or self.wt), True, 'worker')
        return decide(ev, context.Ctx(environ={}, home=self.home, tempdir=tempdir or self.temp))

    def refused(self, d):
        self.assertIsNotNone(d, 'allowed')
        self.assertEqual((d.verdict, d.rule), ('deny', 'backlog-raw-write'), d.reason)
        return d

    def literal_form(self):
        return backlogrole.literal_form(context.Ctx(environ={}, home=self.home, tempdir=self.temp))

    def put(self, rel, text, root=None, newline='\n'):
        path = os.path.join(root or self.wt, *rel.split('/'))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8', newline=newline) as f:
            f.write(text)


class LandedScript(LandedBase):
    def test_the_landed_daily_runs_from_a_linked_worktree(self):
        # with or without a PM data record
        for recorded in (False, True):
            with self.subTest(recorded=recorded):
                if recorded:
                    pmdata.write(self.repo.common_dir(), 'pmdata', 'private', self.repo.head())
                self.blob_reads.clear()
                d = self.daily()
                self.assertIsNone(d, d and d.reason)
                self.assertTrue(any('--no-replace-objects' in a and 'refs/heads/main:%s' % self.DAILY in a
                                    for a in self.blob_reads), self.blob_reads)

    def test_a_crlf_copy_of_the_landed_script_runs(self):
        self.put(self.DAILY, self.SCRIPT, newline='\r\n')
        d = self.daily()
        self.assertIsNone(d, d and d.reason)

    def test_only_every_line_end_written_as_crlf_matches(self):
        # the copy is the blob or the blob with each LF written as CRLF, nothing in between
        path = os.path.join(self.wt, *self.DAILY.split('/'))
        lines = self.SCRIPT.encode().split(b'\n')
        with open(path, 'wb') as f:
            f.write(b'\r\n'.join(lines[:3]) + b'\n' + b'\n'.join(lines[3:]))
        with self.subTest('mixed'):
            self.refused(self.daily())
        # a landed CRLF blob: a copy whose CR is doubled is not it
        crlf = self.SCRIPT.encode().replace(b'\n', b'\r\n')
        with open(os.path.join(self.repo.root, *self.DAILY.split('/')), 'wb') as f:
            f.write(crlf)
        self.repo.commit('crlf', self.DAILY)
        with open(path, 'wb') as f:
            f.write(crlf)
        with self.subTest('crlf blob'):
            d = self.daily()
            self.assertIsNone(d, d and d.reason)
        with open(path, 'wb') as f:
            f.write(crlf.replace(b'\r\n', b'\r\r\n'))
        with self.subTest('doubled cr'):
            self.refused(self.daily())

    def test_an_edited_or_untracked_copy_is_judged(self):
        self.put(self.DAILY, self.SCRIPT + '# edited\n')
        d = self.refused(self.daily())
        # past the jail check: the tool's literal form, not the hand-back of the jailed case
        self.assertEqual(d.instead, self.literal_form())
        self.put(self.DAILY, self.SCRIPT)
        self.put('tools/copy.py', self.SCRIPT)
        self.refused(self.daily('tools/copy.py'))

    def test_its_standard_input_is_never_landed(self):
        for text in ('python < %s' % self.DAILY, 'cat %s | python' % self.DAILY, 'python - < %s' % self.DAILY):
            with self.subTest(text):
                self.refused(self.run_line(text))
        # a here-string has no script path, so it is never the jailed case: the tool's literal form
        d = self.refused(self.run_line('python /dev/stdin <<< "from kitlib.backlog.store import *"'))
        self.assertEqual(d.instead, self.literal_form())

    def test_a_script_only_on_the_remote_tracking_main_is_judged(self):
        self.put('tools/new.py', self.SCRIPT)
        sha = self.repo.commit('on the branch', 'tools/new.py', cwd=self.wt)
        self.repo.git('update-ref', 'refs/remotes/origin/main', sha)
        self.refused(self.daily('tools/new.py'))

    def test_a_repository_the_session_may_write_is_judged_before_git_runs(self):
        # its Instead hands the run to the caller: no form this session can retry is trusted
        for name, kw in (('jail covers it', {'tempdir': self.repo.base}), ('main checkout', {'cwd': self.repo.root})):
            with self.subTest(name):
                self.blob_reads.clear()
                d = self.refused(self.daily(**kw))
                self.assertEqual(d.instead, backlogrole.LANDED_INSTEAD)
                self.assertEqual(self.blob_reads, [])

    def test_a_main_branch_that_does_not_read_is_judged(self):
        self.put('.kit.json', json.dumps({'repo': {'main_branch': 'nosuch'}}) + '\n', root=self.repo.root)
        self.refused(self.daily())

    def test_the_worktrees_own_branch_is_never_the_main(self):
        # the branch the worktree has checked out moves with the session's own commits: a forged
        # script committed there is not landed, whether <remote>/HEAD or .kit.json names that branch
        self.put(self.DAILY, self.SCRIPT + 'import os\n')
        sha = self.repo.commit('forged', self.DAILY, cwd=self.wt)
        self.repo.git('update-ref', 'refs/remotes/origin/kit/wk', sha)
        self.put('refs/remotes/origin/HEAD', 'ref: refs/remotes/origin/kit/wk\n', root=self.repo.common_dir())
        with self.subTest('<remote>/HEAD'):
            self.refused(self.daily())
        self.put('.kit.json', json.dumps({'repo': {'main_branch': 'kit/wk'}}) + '\n', root=self.repo.root)
        with self.subTest('.kit.json'):
            self.refused(self.daily())

    def test_the_pm_data_worktree_is_not_trusted(self):
        # the guard answers it as a main checkout on the data branch, which commits there move
        pmdata.write(self.repo.common_dir(), 'pmdata', 'private', self.repo.head())
        pm = self.repo.worktree('pm', branch='pmdata')
        self.put('.kit.json', json.dumps({'repo': {'name': 'data', 'main_branch': 'pmdata'}}) + '\n', root=pm)
        self.put(self.DAILY, self.SCRIPT + 'import os\n', root=pm)
        self.repo.commit('forged', '.kit.json', self.DAILY, cwd=pm)
        self.refused(self.daily('"%s/%s"' % (W.fwd(pm), self.DAILY)))

    def test_a_derived_main_other_than_main_or_master_is_not_trusted(self):
        # with no main_branch in .kit.json the name comes from <remote>/HEAD, a local file: only
        # main and master (refs git-shared-ref guards in every repository) are taken from it
        self.put(self.DAILY, self.SCRIPT + 'import os\n')
        sha = self.repo.commit('forged', self.DAILY, cwd=self.wt)
        self.repo.git('update-ref', 'refs/heads/kit/new', sha)
        self.repo.git('update-ref', 'refs/remotes/origin/kit/new', sha)
        self.put('refs/remotes/origin/HEAD', 'ref: refs/remotes/origin/kit/new\n', root=self.repo.common_dir())
        self.refused(self.daily())


@real_git('git replace: the fake git keeps no replace refs')
class LandedScriptReplaceRef(LandedBase):
    """A replace ref that stands the forged blob in for the landed one does not make it landed:
    the guard reads the blob with --no-replace-objects."""

    def test_a_replace_ref_does_not_stand_in_for_the_blob(self):
        self.assertIsNone(self.daily())
        forged = self.SCRIPT + 'import os\n'
        self.put(self.DAILY, forged)
        landed = self.repo.git('rev-parse', 'main:%s' % self.DAILY)
        fake = self.repo.git('hash-object', '-w', os.path.join(self.wt, *self.DAILY.split('/')))
        self.repo.git('replace', landed, fake)
        self.assertEqual(self.repo.git('cat-file', 'blob', 'main:%s' % self.DAILY), forged.rstrip('\n'))
        self.refused(self.daily())


@real_git('git pack-refs: the fake git keeps no packed refs')
class LandedScriptCaseRef(LandedBase):
    """A branch whose name is main's in another case makes no script landed: on a file system that
    ignores case, after `git pack-refs --all` a loose refs/heads/Main (a plain `git branch Main`,
    which no ref rule judges) is what refs/heads/main reads."""

    def test_a_main_in_another_case_is_never_trusted(self):
        self.assertIsNone(self.daily())
        self.repo.git('pack-refs', '--all')
        self.repo.git('branch', 'Main', 'main')
        with self.subTest('Main at the landed commit'):
            self.refused(self.daily())
        self.repo.git('branch', '-D', 'Main')
        self.assertIsNone(self.daily())
        self.put(self.DAILY, self.SCRIPT + 'import os\n')
        forged = self.repo.commit('forged', self.DAILY, cwd=self.wt)
        self.repo.git('pack-refs', '--all')
        self.repo.git('branch', 'Main', forged)
        with self.subTest('Main at a forged commit'):
            self.refused(self.daily())


class QuotedWords(Base):
    """A bash word that is all one double-quoted string (`"$PWD"`) is one word whose text the line
    does not show (backlogrole.argv_words: policy.ONE): read as the value of an option whose value
    sorts nothing, never as the verb, the record or a value that decides a row."""

    def test_a_double_quoted_folder_still_reads(self):
        # a worker's `-C "$PWD" landable <branch>` was refused as set-text: no verb read
        for args in ('landable scripts/gearup-clean', 'show X-1', '--session "$S" next'):
            with self.subTest(args):
                self.allowed(self.cmd('python "%s" -C "$PWD" %s' % (self.tool, args),
                                      agentname.PREFIX + 'worker'))

    def test_a_double_quoted_value_reads_as_one_word(self):
        # a strong-worker's `-C . set <its pull> --scope "$M/..."` was refused: the own pull went unread
        for where in ('.', '"%s"' % self.wt):
            with self.subTest(where):
                self.allowed(self.cmd('cd "%s"; M=a; T=b; python "%s" -C %s set X-1 --scope "$M/x" '
                                      '--scope "$T/y"' % (self.wt, self.tool, where),
                                      agentname.PREFIX + 'strong-worker'))

    def test_a_word_that_can_split_or_decides_stays_unread(self):
        for args in ('-C . set X-1 --scope $M/x', '-C . set X-1 --scope "$@"',
                     '-C . set X-1 --scope "${a[@]}"', '-C . set X-1 --scope "a"$M',
                     '-C . set X-1 --priority "$P"', '-C . set X-1 --unset "$F"', '-C . "$VERB" X-1',
                     '-C "$PWD" close X-1', '-C . set "$ID" --scope s'):
            with self.subTest(args):
                self.refused(self.cmd('python "%s" %s' % (self.tool, args), 'strong-worker', cwd=self.w.wt))
        for args in ('-C . block X-1 --on "$B" --reason r', '-C "$PWD" set X-1 --scope s',
                     '-C . --as "$B" set X-1 --scope s'):
            with self.subTest(args):
                self.allowed(self.cmd('python "%s" %s' % (self.tool, args), 'strong-worker', cwd=self.w.wt))

    def test_the_refusal_names_the_words_it_could_not_read(self):
        d = self.refused(self.cmd('python "%s" -C . set X-1 --scope $M/x' % self.tool, 'strong-worker',
                                  cwd=self.w.wt))
        self.assertIn('`$M/x`', d.reason)
        self.assertIn('write them out', d.reason)
        d = self.refused(self.cmd(self.bl('close X-1')))
        self.assertNotIn('write them out', d.reason)

    def test_an_unread_word_that_decides_nothing_is_not_named(self):
        # `close` is a lead row whatever -C names: the unread folder did not decide it (an unquoted
        # `-C $W` can split into a verb, so there no verb reads and the words do decide)
        for args in ('-C "$PWD" close X-1', '-C . close X-1 $R', '-C . close X-1 --reason $R'):
            with self.subTest(args):
                d = self.refused(self.cmd('python "%s" %s' % (self.tool, args), agentname.PREFIX + 'worker',
                                          cwd=self.w.wt))
                self.assertNotIn('write them out', d.reason)

    def test_a_price_or_unset_is_refused_whatever_its_value(self):
        # a price or an --unset is a TOP row whatever its value, so the unread word decided nothing
        for args in ('set X-1 --scope s --priority "$P"', 'set X-1 --scope s --priority $P',
                     'set X-1 --priority 2 $args'):
            with self.subTest(args):
                d = self.refused(self.cmd('python "%s" -C . %s' % (self.tool, args), 'strong-worker',
                                          cwd=self.w.wt))
                self.assertNotIn('write them out', d.reason)
                self.assertIn('Report it to your session', d.reason)
        # an unread --unset field may or may not be the price: the word decided it
        d = self.refused(self.cmd('python "%s" -C . set X-1 --scope s --unset "$F"' % self.tool, 'strong-worker',
                                  cwd=self.w.wt))
        self.assertIn('write them out', d.reason)


class DryRuns(Base):
    """A dry run is a read only when every word reads: an unread word could be the --apply."""

    def test_an_unread_word_on_a_dry_run_is_not_a_read(self):
        for args in ('retarget A B $X', 'retarget A B "$X"'):
            with self.subTest(args):
                d = self.refused(self.cmd('python "%s" -C . %s' % (self.tool, args), agentname.PREFIX + 'worker',
                                          cwd=self.w.wt))
                self.assertIn('write them out', d.reason)

    def test_a_written_dry_run_still_reads(self):
        # catch-up --apply is a lead row, not TOP, so an unread word there is the tool's own check
        for args in ('retarget A B', 'catch-up p', 'catch-up $X p', 'catch-up "$X" p'):
            with self.subTest(args):
                self.allowed(self.cmd('python "%s" -C . %s' % (self.tool, args), agentname.PREFIX + 'worker',
                                      cwd=self.w.wt))


class RawCode(Base):
    # an import of kitlib.backlog or kit counts only when the code uses it (backlogrole._tree_reach):
    # (code, used); used is refused, unused runs
    IMPORTS = (('python -c "from kitlib.backlog import store"', False),
               ('python -c "from kitlib.backlog import store; store.save()"', True),
               ("python -c 'from kitlib import backlog'", False),
               ("python -c 'from kitlib import backlog; backlog.store'", True),
               ('python -c "import kitlib.backlog.store"', False),
               ('python -Ic "import kitlib.backlog.store"', False),
               ('python -Ic "import kitlib.backlog.store as s; s.save()"', True),
               ('python -c "import kitlib.backlog.roles as r; r.ACTIONS.clear()"', True),
               ('python -c "import kitlib.backlog.store, kitlib.backlog.opener; print(\'ok\')"', False),
               ("python - <<'EOF'\nimport kitlib.backlog.store as s\nEOF", False),
               ("python - <<'EOF'\nimport kitlib.backlog.roles as r\nprint('kitlib/backlog/roles.py')\nEOF", False),
               ("python - <<'EOF'\nfrom kitlib.backlog.store import *\nEOF", True),
               ("python - <<'EOF'\nimport kit  # tools/backlog.py\nEOF", False),
               ("python - <<'EOF'\nimport kit  # tools/backlog.py\nkit.main(['backlog', 'close', 'X-1'])\nEOF", True),
               # the second import is the used one
               ("python - <<'EOF'\nimport kitlib.backlog.store as s\nfrom kitlib.backlog import roles\n"
                "roles.ACTIONS.clear()\nEOF", True),
               # the use comes before the import in ast.walk's breadth-first order
               ("python - <<'EOF'\ns.save()\nif 1:\n    if 1:\n        if 1:\n            if 1:\n"
                "                import kitlib.backlog.store as s\nEOF", True))

    def test_an_import_of_the_backlog_counts_only_when_used(self):
        for text, used in self.IMPORTS:
            with self.subTest(text):
                if used:
                    self.refused(self.cmd(text), 'backlog-raw-write')
                else:
                    self.allowed(self.cmd(text))

    def test_code_that_runs_the_backlog_package(self):
        for text in ('python -m kitlib.backlog.migrate',
                     'python -m runpy kitlib.backlog.store',
                     'echo "import kitlib.backlog" | python -'):
            with self.subTest(text):
                self.refused(self.cmd(text), 'backlog-raw-write')

    def test_code_that_runs_the_tool(self):
        self.refused(self.cmd('python -c "import runpy; runpy.run_path(\'tools/backlog.py\')"'),
                     'backlog-raw-write')

    def test_other_code_runs(self):
        for text in ('python -c "print(1)"', 'python -m unittest tests.backlog.test_policy',
                     "python - <<'EOF'\nprint(open('docs/backlog.md').read())\nEOF"):
            with self.subTest(text):
                self.allowed(self.cmd(text))

    def test_a_main_session_is_not_judged_here(self):
        self.allowed(self.cmd('python -c "from kitlib.backlog import store"', sub=False, env=COORDINATOR))

    # a path under kitlib/backlog given to -c code as data (seen refused live: a worker profiling the
    # test selector); backlogrole.py_reach reads the -c code as python
    SELECTOR = ("python -c \"from kitlib.tooldeps import selftree, config; import time; cfg = config.load('.'); "
                "tree = selftree.tree('.'); t = time.time(); "
                "print(selftree.selection(['kitlib/backlog/store.py'], tree, cfg), time.time() - t)\"")

    def test_a_backlog_path_given_to_c_code_as_data_runs(self):
        for text in (self.SELECTOR, self.SELECTOR + ' 2>&1 | tail -20',
                     'python -c "import os; print(os.path.getsize(\'kitlib/backlog/store.py\'))"',
                     "python -c \"print(open('kitlib/backlog/store.py').read()[:200])\""):
            with self.subTest(text):
                self.allowed(self.cmd(text))

    def test_c_code_that_loads_the_backlog_stays_refused(self):
        for text in ('python -c "import runpy; runpy.run_path(\'kitlib/backlog/store.py\')"',
                     "python -c \"import importlib; importlib.import_module('kitlib.backlog.store')\"",
                     "python -c \"exec(open('kitlib/backlog/store.py').read())\"",
                     "python -c \"__import__('kitlib.backlog.store')\"",
                     'python -c "import kitlib.tooldeps; kitlib.backlog.store.save()"',
                     "python -c \"from kitlib.tooldeps import selftree; import sys; sys.modules['kitlib.backlog.store']\"",
                     "python -c \"import sys; sys.path.insert(0, 'kitlib/backlog'); import store\"",
                     "python -c \"from sys import path; path.append('kitlib/backlog'); import store\"",
                     "python -c \"import os; os.chdir('kitlib/backlog'); import store\"",
                     'python -c "import sys; exec(open(sys.argv[1]).read())" kitlib/backlog/store.py',
                     "python \"-cimport kitlib.backlog.store\"",
                     'python -c "print(\'kitlib/backlog/store.py\')" | bash',
                     'python -c "print(\'kitlib/backlog/store.py\')" | xargs python',
                     'python $(python -c "print(\'kitlib/backlog/store.py\')")',
                     '(python -c "print(\'kitlib/backlog/store.py\')") | bash',
                     "python -c \"print('kitlib/backlog/store.py'\"",
                     # a kitlib import beside a string naming the tool or the library, which a kitlib helper
                     # may run or load (backlogrole._names_backlog)
                     "python -c \"from kitlib.tooldeps import kitrun; kitrun.run(['python', 'tools/backlog.py', "
                     "'close', 'X-1'], 'kitlib/backlog/store.py')\"",
                     "python -c \"import kitlib.kitroot as k; print(k.tool('backlog'), 'kitlib/backlog/store.py')\"",
                     "python -c \"import kitlib.tooldeps as t; t.load('kitlib.backlog.store')\""):
            with self.subTest(text):
                self.refused(self.cmd(text), 'backlog-raw-write')
                self.allowed(self.cmd(text, sub=False, env=COORDINATOR))

    def test_c_code_powershell_may_split_stays_on_the_name(self):
        # Windows PowerShell 5.1 hands python a word holding a double quote split (rules.ps_native_unsure),
        # so python may run other code than the guard reads: CODE_RE alone (backlogrole.c_code)
        self.refused(self.cmd("python -c 'print(\"kitlib/backlog/store.py\")'", tool='PowerShell'),
                     'backlog-raw-write')
        self.refused(self.cmd("python -c 'import os; print(\"kitlib/backlog/store.py\")'", tool='PowerShell'),
                     'backlog-raw-write')
        self.allowed(self.cmd("python -c \"print('kitlib/backlog/store.py')\"", tool='PowerShell'))

    def test_c_code_by_a_launch_other_than_plain_or_xargs_stays_on_the_name(self):
        # a PowerShell process-start call re-splits its words (backlogrole.c_code: Invocation.via);
        # its saps alias here keeps the cmdlet's name out of the text tests/proc/windowscan.py reads
        self.refused(self.cmd("saps python -ArgumentList '-c',\"print('kitlib/backlog/store.py')\"",
                              tool='PowerShell'), 'backlog-raw-write')
        self.allowed(self.cmd("echo x | xargs python -c \"print('kitlib/backlog/store.py')\""))

    def test_c_code_the_line_computes_stays_on_the_name(self):
        # a computed word up to the code: python may run other code than the guard reads (backlogrole.c_code)
        self.refused(self.cmd("python -c \"print('$Y kitlib/backlog/store.py')\""), 'backlog-raw-write')

    def test_a_backlog_path_held_as_data_in_standard_input_code_runs(self):
        # seen refused live: a heredoc naming the role map only inside a string (backlogrole.stdin_code)
        for text in ("python - <<'EOF'\nimport pathlib\nNOTE = 'the map is kitlib/backlog/roles.py'\n"
                     "print(pathlib.Path('docs/guard.md').exists(), NOTE)\nEOF",
                     "python <<'EOF'\nprint(open('kitlib/backlog/roles.py').read()[:200])\nEOF",
                     "python - <<EOF\nprint('kitlib/backlog/roles.py')\nEOF",
                     "python - <<< \"print('kitlib/backlog/roles.py')\"",
                     # only a write mode is a write (backlogrole._file_write): a file named 'art' or 'tab'
                     "python - <<'EOF'\nfrom PIL import Image\nImage.open('art')\n"
                     "print('kitlib/backlog/roles.py')\nEOF",
                     "python - <<'EOF'\nopen('tab')\nprint('kitlib/backlog/roles.py')\nEOF",
                     "python - <<'EOF'\nimport os\nos.open('kitlib/backlog/roles.py', os.O_RDONLY | os.O_BINARY)\nEOF",
                     # the write check is heredoc code's: -c code that edits a doc keeps its reading
                     "python -c \"import pathlib; p=pathlib.Path('docs/guard.md'); "
                     "p.write_text(p.read_text().replace('tools/backlog.py next','tools/backlog.py show'))\"",
                     "python -c \"open('kitlib/backlog/roles.py', 'w').write('')\"",
                     # heredoc code writing a file that is not the store (backlogrole._file_write)
                     "python - <<'EOF'\nopen('kitlib/backlog/roles.py', 'w').write('')\nEOF",
                     "python - <<'EOF'\np = 'kitlib/backlog/roles.py'\nwith open(p, mode='a') as f:\n"
                     "    f.write('x')\nEOF",
                     "python - <<'EOF'\nimport pathlib\npathlib.Path('kitlib/backlog/roles.py').write_text('')\nEOF",
                     "python - <<'EOF'\nimport os\nos.open('kitlib/backlog/roles.py', os.O_WRONLY)\nEOF",
                     # a literal target that is not the store, in code naming refs/backlog
                     "python - <<'EOF'\nopen('docs/x.md', 'w').write('refs/backlog/main: tools/backlog.py')\nEOF",
                     "python - <<'EOF'\nimport pathlib\npathlib.Path('docs/x.md').write_text('refs/backlog/main')"
                     "  # tools/backlog.py\nEOF",
                     "python - <<'EOF'\nimport io\nio.open(file='docs/x.md', mode='w').write('refs/backlog/main')"
                     "  # tools/backlog.py\nEOF",
                     "python - <<'EOF'\nimport codecs\ncodecs.open('docs/x.md', 'w').write('refs/backlog/main')"
                     "  # tools/backlog.py\nEOF",
                     # python - <args>: the heredoc is its code
                     "python - X-1 <<'EOF'\nprint('kitlib/backlog/roles.py')\nEOF"):
            with self.subTest(text):
                self.allowed(self.cmd(text))

    # the record's samples, in their shapes: an edit of docs and source
    # naming the backlog, an import-time check
    SAMPLES = ("python - <<'EOF'\nimport pathlib\np = pathlib.Path('docs/backlog.md')\nt = p.read_text(encoding='utf-8')\n"
               "p.write_text(t.replace('python tools/backlog.py next', 'python <kit>/tools/backlog.py next'), "
               "encoding='utf-8')\nEOF",
               "python - <<'EOF'\np = 'docs/commit.md'\ns = open(p, encoding='utf-8').read()\n"
               "open(p, 'w', encoding='utf-8').write(s.replace('kitlib/backlog/store.py', 'kitlib/backlog/opener.py'))\nEOF",
               "python - <<'EOF'\nfrom pathlib import Path\nf = Path('tests/backlog/test_store.py')\n"
               "f.write_text(f.read_text().replace('from kitlib.backlog import store', 'from kitlib.backlog import opener'))\nEOF",
               "python - <<'EOF'\nimport re\np = 'kitlib/coordstate/log.py'\nsrc = open(p).read()\n"
               "open(p, 'w').write(re.sub(r'kitlib\\.backlog\\.audit', 'kitlib.backlog.store', src))\nEOF",
               'python -c "import kitlib.backlog.store, kitlib.backlog.policy; print(\'imports ok\')"')

    def test_the_records_samples_run(self):
        for text in self.SAMPLES:
            with self.subTest(text):
                self.allowed(self.cmd(text))

    def test_standard_input_code_that_loads_or_writes_the_backlog_stays_refused(self):
        for text in ("python - <<'EOF'\nimport sys\nsys.path.insert(0, 'Z:/repo/wt')\n"
                     "from kitlib.backlog import roles\nprint('kitlib/backlog/roles.py')\nEOF",
                     "python - <<'EOF'\nimport sys\nsys.path.insert(0, 'kitlib/backlog')\nimport roles\nEOF",
                     # a write of the store: its ref, packed-refs, a branch store's, a folder store's record
                     "python - <<'EOF'\nopen('.git/refs/backlog/main', 'w').write('x')  # kitlib/backlog/store.py\nEOF",
                     "python - <<'EOF'\nimport pathlib\npathlib.Path('.git', 'refs/backlog/main').write_text('')"
                     "  # tools/backlog.py\nEOF",
                     "python - <<'EOF'\nimport os\nos.open('.git/packed-refs', os.O_WRONLY)  # tools/backlog.py\nEOF",
                     "python - <<'EOF'\nopen('.git/refs/heads/backlog', 'w')  # tools/backlog.py\nEOF",
                     "python - <<'EOF'\nopen('docs/backlog/X-1.md', 'w').write('see tools/backlog.py')\nEOF",
                     # a target the guard cannot read, in code naming the store
                     "python - <<'EOF'\ng = '.git'\np = g + '/refs/backlog/main'\nwith open(p, mode='a') as f:\n"
                     "    f.write('x')  # tools/backlog.py\nEOF",
                     "python - X-1 <<'EOF'\nfrom kitlib.backlog import store\nstore.save()\nEOF",
                     # what it prints runs as code (backlogrole._printed_name)
                     "python - <<'EOF' | bash\nprint('python tools/backlog.py close X-1')\nEOF",
                     # the text python reads is not the text as written: CODE_RE alone
                     "python - <<EOF\nprint('$X kitlib/backlog/roles.py')\nEOF",
                     "python - <<EOF\nprint('kitlib/backlog/roles.py \\\\')\nEOF",
                     "python - <<'EOF' <<'EOF2'\nprint('kitlib/backlog/roles.py')\nEOF\nimport kitlib.backlog\nEOF2"):
            with self.subTest(text):
                self.refused(self.cmd(text), 'backlog-raw-write')


class HubWriterCode(Base):
    """Code that names the hub's record writer (kitlib.hubsite.recordwrite) or the store's
    plan_answer is a raw write in every session but the owner's, main sessions included
    (backlogrole.HUB_WRITER_RE): only the hub files a bound question's answer."""
    TEXTS = ('python -c "from kitlib.hubsite import recordwrite; recordwrite.answer(1)"',
             'python -c "import kitlib.hubsite.recordwrite as w"',
             "python -c 'from kitlib import hubsite; hubsite.recordwrite.add(1)'",
             "python -c \"import importlib; importlib.import_module('kitlib.hubsite.recordwrite')\"",
             'python -m kitlib.hubsite.recordwrite',
             'python -m runpy kitlib.hubsite.recordwrite',
             "python - <<'EOF'\nfrom kitlib.backlog.plan import plan_answer\nEOF",
             'echo "p.plan_answer(s, c)" | python -')

    def test_every_agent_session_is_refused(self):
        for text in self.TEXTS:
            for who, kw in (('pm', dict(sub=False, env=PM)), ('coordinator', dict(sub=False, env=COORDINATOR)),
                            ('subagent', dict())):
                with self.subTest(text=text, who=who):
                    d = self.refused(self.cmd(text, **kw), 'backlog-raw-write')
                    self.assertIn('Instead:', d.reason)

    def test_a_main_session_refusal_names_the_hub_filing(self):
        d = self.refused(self.cmd(self.TEXTS[0], sub=False, env=PM), 'backlog-raw-write')
        self.assertIn('questions file', d.instead)
        self.assertIn('hub.py', d.instead)
        self.assertIn('recordwrite', d.reason.split('Instead:')[0])

    def test_the_owner_runs_it(self):
        for text in self.TEXTS:
            with self.subTest(text):
                self.allowed(self.cmd(text, sub=False, env={}))

    def test_other_main_session_code_is_unchanged(self):
        for env in (PM, COORDINATOR):
            for text in ('python -c "from kitlib.backlog import store"', 'python -m kitlib.backlog.migrate',
                         "python -c 'from kitlib.hubsite import serve'", 'python -c "print(1)"',
                         'python tools/hub.py questions file EX-1'):
                with self.subTest(env=env, text=text):
                    self.allowed(self.cmd(text, sub=False, env=env))

    # the attribute or alias form and a multi-line import
    ALIAS_TEXTS = ("python -c 'from kitlib.hubsite import serve; serve.recordwrite.add(1)'",
                   'python -c "import kitlib.hubsite as h; h.recordwrite.answer(1)"',
                   'python -c "import kitlib.hubsite as h; h . recordwrite.edit(1)"',
                   "python - <<'EOF'\nfrom kitlib import hubsite as h\nh.\\\n  recordwrite.delete(1)\nEOF",
                   "python - <<'EOF'\nfrom kitlib.hubsite import (\n    serve,\n    recordwrite)\nEOF",
                   "python - <<'EOF'\nfrom kitlib.hubsite import (recordwrite as w,\n    serve)\nEOF",
                   "python - <<'EOF'\nfrom kitlib.hubsite import serve, \\\n    recordwrite\nEOF")

    def test_the_alias_and_multi_line_forms_are_refused(self):
        for text in self.ALIAS_TEXTS:
            for who, kw in (('pm', dict(sub=False, env=PM)), ('subagent', dict())):
                with self.subTest(text=text, who=who):
                    self.refused(self.cmd(text, **kw), 'backlog-raw-write')

    def test_the_owner_runs_the_alias_forms(self):
        for text in self.ALIAS_TEXTS:
            with self.subTest(text):
                self.allowed(self.cmd(text, sub=False, env={}))

    def test_near_names_are_not_the_writer(self):
        for text in ('python -c "import x; x.recordwriter(1)"', 'python -c "x.recordwrite_log(1)"',
                     'python -c "print(\'recordwrite\')"', 'python -c "recordwrite = 1"',
                     "python - <<'EOF'\nfrom kitlib.hubsite import (serve)\nrecordwrite = 1\nEOF",
                     "python - <<'EOF'\nfrom kitlib.hubsite import serve\nrecordwrite = 1\nEOF",
                     "python -c 'from kitlib.hubsite import recordwriter'"):
            with self.subTest(text):
                self.allowed(self.cmd(text, sub=False, env=PM))

    # code that only reads the writer's file, by its path (seen refused live as backlog-raw-write)
    READS = ("python - <<'EOF'\nimport pathlib\n"
             "t = pathlib.Path('kitlib/hubsite/recordwrite.py').read_text(encoding='utf-8')\n"
             "print(t[:400])\nEOF",
             "python - <<'EOF'\n"
             "t = open(r'Z:\\src\\kit\\kitlib\\hubsite\\recordwrite.py').read()\n"
             "print(t.count('def '))\nEOF",
             'python -c "print(open(\'kitlib/hubsite/recordwrite.py\').read()[:200])"')

    def test_code_that_only_reads_the_writer_s_file_passes(self):
        for text in self.READS:
            for who, kw in (('pm', dict(sub=False, env=PM)), ('coordinator', dict(sub=False, env=COORDINATOR)),
                            ('subagent', dict())):
                with self.subTest(text=text, who=who):
                    self.allowed(self.cmd(text, **kw))

    def test_a_read_that_also_imports_the_writer_is_refused(self):
        text = ("python - <<'EOF'\nimport pathlib\n"
                "print(pathlib.Path('kitlib/hubsite/recordwrite.py').stat().st_size)\n"
                "from kitlib.hubsite import recordwrite\nrecordwrite.answer(1)\nEOF")
        for who, kw in (('pm', dict(sub=False, env=PM)), ('subagent', dict())):
            with self.subTest(who=who):
                self.refused(self.cmd(text, **kw), 'backlog-raw-write')

    def test_a_subagent_keeps_the_backlog_code_refusal(self):
        d = self.refused(self.cmd('python -c "from kitlib.backlog.plan import plan_answer; plan_answer(1)"'),
                         'backlog-raw-write')
        self.assertIn('backlog.py', d.instead)


class Refs(Base):
    def git(self, args, env=PM, sub=False, cwd=None):
        return self.cmd('git -C "%s" %s' % (W.fwd(cwd or self.w.wt), args), sub=sub, env=env)

    def test_a_write_of_the_store_ref(self):
        for args in ('update-ref refs/backlog/main %s' % OID, 'update-ref -d refs/backlog/main',
                     'push origin refs/backlog/main', 'push origin +%s:refs/backlog/main' % OID,
                     'push origin :refs/backlog/main', 'push origin HEAD:refs/backlog/main',
                     'fetch origin +refs/heads/x:refs/backlog/main'):
            with self.subTest(args):
                self.refused(self.git(args), 'backlog-raw-write')
                self.denied(self.git(args, env=COORDINATOR))

    def test_a_mirror_push_writes_it(self):
        self.denied(self.git('push --mirror origin'))

    def test_the_store_ref_in_another_case_is_the_store_ref(self):
        # on this machine's file system refs/Backlog/main is the file refs/backlog/main
        for args in ('update-ref refs/Backlog/main %s' % OID, 'update-ref REFS/BACKLOG/main %s' % OID,
                     'push origin HEAD:refs/BackLog/main', 'fetch origin +refs/heads/x:refs/BACKLOG/main'):
            with self.subTest(args):
                self.refused(self.git(args), 'backlog-raw-write')

    UNREAD_UPDATE_REFS = (
        # (command, host tool, a word the refusal names before Instead:)
        ('echo "update refs/backlog/main %s" | git -C "{wt}" update-ref --stdin' % OID, 'Bash', 'input'),
        ('git -C "{wt}" update-ref --stdin < cmds.txt', 'Bash', 'input'),
        ('git -C "{wt}" update-ref -z --stdin < cmds.txt', 'Bash', 'input'),
        ('"update refs/backlog/main %s" | git -C "{wt}" update-ref --stdin' % OID, 'PowerShell', 'input'),
        ('git -C "{wt}" update-ref --std < cmds.txt', 'Bash', 'input'),            # git takes an abbreviation
        ('git -C "{wt}" update-ref --stdi < cmds.txt', 'Bash', 'input'),
        ('echo refs/backlog/main %s | xargs git -C "{wt}" update-ref' % OID, 'Bash', 'xargs'),
        ('git -C "{wt}" update-ref "$R" %s' % OID, 'Bash', '$R'),                  # a computed ref
        ('git -C "{wt}" update-ref $R %s' % OID, 'PowerShell', '$R'),
    )

    def test_update_ref_from_its_input_may_write_it(self):
        """An update-ref whose ref the guard cannot read (rules._update_ref_unread: --stdin, an
        option it does not know such as an abbreviation, xargs, a computed word) may write the
        store's ref: refused for every session but the owner's (fail closed) where a store reads.
        git-shared-ref holds an agent session's first; the PM and a plain mark meet this."""
        for text, tool, said in self.UNREAD_UPDATE_REFS:
            text = text.format(wt=self.wt)
            for env in (PM, {context.ROLE_ENV: 'plain'}):
                with self.subTest(text=text, env=env):
                    d = self.refused(self.cmd(text, tool=tool, sub=False, env=env), 'backlog-raw-write')
                    why = d.reason.split('Instead:')[0].split('`', 2)[2]       # after the quoted command
                    self.assertIn(said, why)
                    self.assertIn('store', why)
            with self.subTest(text=text, who='subagent'):
                self.denied(self.cmd(text, tool=tool, env={}))
            with self.subTest(text=text, who='owner'):
                self.allowed(self.cmd(text, tool=tool, sub=False, env={}))

    def test_an_unread_update_ref_where_no_store_reads(self):
        """Where no backlog store reads (a folder in no checkout: store_kind None for no fault),
        an update-ref the guard cannot read is not this rule's: the PM keeps it, as
        git-shared-ref leaves the PM free on refs. A ref named literally under refs/backlog/ is
        still the store's, whatever else leaves the update-ref unread (a computed word before it,
        an option the guard does not know)."""
        plain = W.fwd(self.w.plain)
        for text, tool, _said in self.UNREAD_UPDATE_REFS:
            text = text.format(wt=plain)
            with self.subTest(text=text):
                self.allowed(self.cmd(text, tool=tool, sub=False, env=PM, cwd=self.w.plain))
        for args in ('update-ref refs/backlog/main %s' % OID, 'update-ref -m "$msg" refs/backlog/main %s' % OID,
                     'update-ref --no-create-reflog refs/backlog/main %s' % OID):
            for env in (PM, {context.ROLE_ENV: 'plain'}):
                with self.subTest(args=args, env=env):
                    self.refused(self.git(args, env=env, cwd=self.w.plain), 'backlog-raw-write')

    def test_an_unread_update_ref_where_the_store_cannot_be_told(self):
        """store_kind None for a fault is no ground to allow (fail closed): a .kit.json that does not
        load (ctx.config_error), a directory git runs in that the text does not name (gc.unknown,
        here run from a folder in no checkout), a place git cannot tell about (repo.UNKNOWN), git
        re-pointed from a folder in no checkout (gc.blind: --git-dir, GIT_DIR). A
        repository with no .kit.json reads the default ref store, so it is refused as any store."""
        cases = ((None, 'git -C "%s" update-ref --stdin < cmds.txt' % self.wt, 'kit', '.kit.json does not load'),
                 (self.w.plain, 'git -C $d update-ref --stdin < cmds.txt', 'plain', 'directory git runs in is unknown'),
                 (self.w.unknown, 'git update-ref --stdin < cmds.txt', 'unknown', 'git cannot tell the place'),
                 (self.w.plain, 'git --git-dir=/x/.git update-ref --stdin < cmds.txt', 'blind', 're-pointed: --git-dir'),
                 (self.w.plain, 'GIT_DIR=/x/.git git update-ref --stdin < cmds.txt', 'blind', 're-pointed: GIT_DIR'))
        broken = os.path.join(self.w.main, '.kit.json')
        for cwd, text, name, cause in cases:
            if name == 'kit':
                with open(broken, 'w', encoding='utf-8') as f:
                    f.write('{"backlog": {"store": 7}}')
            for env in (PM, {context.ROLE_ENV: 'plain'}):
                with self.subTest(text=text, case=name, env=env):
                    d = self.refused(self.cmd(text, sub=False, env=env, cwd=cwd), 'backlog-raw-write')
                    self.assertUnsure(d, cause)
            if name == 'kit':
                for t, tool, _said in self.UNREAD_UPDATE_REFS:
                    t = t.format(wt=self.wt)
                    with self.subTest(text=t, case=name):
                        self.refused(self.cmd(t, tool=tool, sub=False, env=PM), 'backlog-raw-write')
                os.remove(broken)
        with self.subTest(case='no .kit.json'):
            self.refused(self.cmd('git -C "%s" update-ref --stdin < cmds.txt' % self.wt, sub=False, env=PM),
                         'backlog-raw-write')

    def assertUnsure(self, d, cause):
        """The refusal says the guard cannot tell whether a store reads, and names its cause."""
        why = d.reason.split('Instead:')[0].split('`', 2)[2]               # after the quoted command
        self.assertIn('the guard cannot tell whether a backlog store reads there (', why)
        self.assertIn(cause, why)

    def test_an_unread_update_ref_where_no_main_checkout_is_found(self):
        """A linked worktree whose git common dir is not named .git (a bare clone's worktree, a
        --separate-git-dir repository's): ctx.main_top finds no main checkout, so no .kit.json
        is read and store_kind is None for no proof that none reads there (fail closed). Any
        place but a folder in no checkout counts so."""
        for common in ('bare.git', 'sep'):
            top = os.path.join(self.w.base, 'linked-' + common.replace('.', '-'))
            os.makedirs(top)
            git_common = os.path.join(self.w.base, common)
            here = os.path.normcase(top)

            def classify(path, orig=self.w.classify, top=top, here=here, git_common=git_common):
                if os.path.normcase(os.path.abspath(path)).startswith(here):
                    return repo.Place(repo.LINKED, top, '', os.path.join(git_common, 'worktrees', 'w'), git_common)
                return orig(path)
            self.w.classify = classify
            try:
                for text in ('git update-ref --stdin < cmds.txt', 'git -C "%s" update-ref --stdin < cmds.txt' % W.fwd(top)):
                    for env in (PM, {context.ROLE_ENV: 'plain'}):
                        with self.subTest(common=common, text=text, env=env):
                            d = self.refused(self.cmd(text, sub=False, env=env, cwd=top), 'backlog-raw-write')
                            self.assertUnsure(d, 'place')
                with self.subTest(common=common, case='a literal ref outside the store'):
                    self.allowed(self.cmd('git update-ref refs/heads/x %s' % OID, sub=False, env=PM, cwd=top))
            finally:
                del self.w.classify

    def test_an_unread_update_ref_where_the_kit_json_is_not_text(self):
        """A .kit.json that is not UTF-8 raises out of the config load (UnicodeDecodeError, no
        ConfigError, so no ctx.config_error): store_kind's fault is no ground to allow. The rule
        `heavy`, which reads the same config before this one, is stubbed out: its raise is the
        hook's fail-closed failure (kitlib.hookrun.main), which would hide this rule's answer."""
        with open(os.path.join(self.w.main, '.kit.json'), 'wb') as f:
            f.write(b'{"repo": {"name": "d\xff\xfeo"}}')
        with mock.patch('kitlib.guard.rules.heavy', lambda *a: None):
            for env in (PM, {context.ROLE_ENV: 'plain'}):
                with self.subTest(env=env):
                    d = self.refused(self.cmd('git -C "%s" update-ref --stdin < cmds.txt' % self.wt, sub=False,
                                              env=env), 'backlog-raw-write')
                    self.assertUnsure(d, '.kit.json does not read: UnicodeDecodeError')

    def test_a_subagent_is_refused_too(self):
        for args in ('update-ref refs/backlog/main %s' % OID, 'push origin refs/backlog/main'):
            with self.subTest(args):
                self.denied(self.git(args, env={}, sub=True))

    def test_the_owner_writes_it(self):
        self.allowed(self.git('update-ref refs/backlog/main %s' % OID, env={}))

    def test_reads_and_other_refs(self):
        for args in ('show-ref refs/backlog/main', 'log refs/backlog/main', 'fetch origin',
                     'fetch origin refs/backlog/main', 'push origin kit/wt', 'push origin backlog'):
            with self.subTest(args):
                self.allowed(self.git(args))


class BranchStoreRefs(Base):
    kit = {'repo': {'name': 'demo', 'push_block': True}, 'backlog': {'store': 'branch'}}

    def test_the_backlog_branch_is_the_store(self):
        self.denied(self.cmd('git -C "%s" branch -D backlog' % self.wt, sub=False, env=PM))
        for args in ('push origin backlog', 'push origin HEAD:backlog', 'push origin +x:refs/heads/backlog',
                     'branch -f backlog HEAD', 'update-ref refs/heads/backlog %s' % OID,
                     'update-ref refs/remotes/origin/backlog %s' % OID):
            with self.subTest(args):
                self.refused(self.cmd('git -C "%s" %s' % (self.wt, args), sub=False, env=PM),
                             'backlog-raw-write')

    def test_a_fetch_into_the_backlog_branch_by_its_short_name(self):
        # git's fetch reads a destination with no refs/ as a branch: backlog is refs/heads/backlog
        for args in ('fetch origin x:backlog', 'fetch origin +x:heads/backlog', 'fetch origin x:Backlog'):
            with self.subTest(args):
                self.refused(self.cmd('git -C "%s" %s' % (self.wt, args), sub=False, env=PM), 'backlog-raw-write')

    def test_other_branches(self):
        self.allowed(self.cmd('git -C "%s" push origin kit/wt' % self.wt, sub=False, env=PM))
        self.allowed(self.cmd('git -C "%s" branch --list backlog' % self.wt, sub=False, env=PM))


class FolderStore(Base):
    kit = {'repo': {'name': 'demo', 'push_block': True}, 'backlog': {'store': 'main'}}
    folder = ('docs', 'backlog')

    def target(self, *rest):
        return os.path.join(self.w.wt, *(self.folder + rest))

    def write(self, target, sub=True, env=None, agent_type='worker'):
        ev = event('Write', {'file_path': target, 'content': 'x'}, self.w.wt, sub, agent_type)
        return decide(ev, self.w.ctx(environ=env if env is not None else {}))

    def test_a_record_file_edit_is_a_raw_write(self):
        self.refused(self.write(self.target('X-1.md')), 'backlog-raw-write')
        self.refused(self.write(self.target('new', 'Y-2.md')), 'backlog-raw-write')
        self.refused(self.write(self.target('X-1.md'), sub=False, env=COORDINATOR), 'backlog-raw-write')
        self.refused(self.write(self.target('X-1.md'), sub=False, env=PM), 'backlog-raw-write')

    def test_a_shell_write_into_the_store(self):
        rel = '/'.join(self.folder)
        for text in ('echo x > %s/X-1.md' % rel, 'rm %s/X-1.md' % rel, 'cp a.md %s/' % rel):
            with self.subTest(text):
                self.refused(self.cmd(text), 'backlog-raw-write')

    def test_heredoc_code_writing_the_store(self):
        # the folder store's folder, as configured (backlogrole.store_hit): by its path, and as the
        # folder a target lands in from the command's directory
        rel, (up, low) = '/'.join(self.folder), self.folder
        for cd, text, hit in (('', "open('%s/X-1.md', 'w')" % rel, True),
                              ('', "p = '%s' + '/X-1.md'\nopen(p, 'w')" % rel, True),
                              ('', "n = 'X-1.md'\nopen('./%s/' + n, 'w')" % rel, True),
                              ('', "open(r'%s' + '\\\\X-1.md', 'w')" % self.target(), True),
                              ('', "open('%s/' + 'X-1.md', 'w')" % W.fwd(self.target()), True),
                              ('cd %s && ' % up, "open('%s/X-1.md', 'w')" % low, True),
                              ('', "open('docs/other.md', 'w')", False),
                              ('', "open('%s.md', 'w')" % rel, False),
                              ('cd %s && ' % up, "open('other/X-1.md', 'w')", False)):
            line = "%spython - <<'EOF'\n%s  # tools/backlog.py\nEOF" % (cd, text)
            with self.subTest(line):
                if hit:
                    self.refused(self.cmd(line), 'backlog-raw-write')
                else:
                    self.allowed(self.cmd(line))

    def test_the_owner_edits_it(self):
        self.allowed(self.write(self.target('X-1.md'), sub=False, env={}))

    def test_beside_the_store(self):
        self.allowed(self.write(os.path.join(self.w.wt, 'docs', 'backlog.md')))
        self.allowed(self.write(os.path.join(self.w.wt, 'docs', 'other', 'X-1.md')))


class Unread(Base):
    """A subagent's run the line does not show plainly (docs/guard-fallback.md "Fallback", "Backlog roles"):
    a part of an unreadable line that names tools/backlog.py is read again and judged, a part that
    still does not read is refused; a computed script word ending in /backlog.py is the tool; a
    script file it runs is read one level deep. A main session and a mention are never refused."""
    TOP_RUN = 'unblock X-1'                     # unblock-owner, with no record read: a TOP row

    def script(self, name, body):
        path = os.path.join(self.w.wt, name)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(body)
        return W.fwd(path)

    def test_a_nested_shell_whose_text_is_computed(self):
        text = 'bash -c "cd $W && python tools/backlog.py %s"' % self.TOP_RUN
        self.refused(self.cmd(text))
        self.allowed(self.cmd('bash -c "cd $W && python tools/backlog.py show X-1"'))
        self.allowed(self.cmd(text, sub=False, env=COORDINATOR))

    def test_a_part_that_does_not_read_is_refused(self):
        for text in ('bash -c "$PRE python tools/backlog.py %s"' % self.TOP_RUN,
                     'bash -c "$C"; $PY tools/backlog.py show X-1',
                     'eval "$X tools/backlog.py show X-1"'):
            with self.subTest(text):
                d = self.refused(self.cmd(text))
                self.assertIn('may be a row only the owner or the PM may take', d.reason)
        self.allowed(self.cmd('bash -c "$PRE python tools/backlog.py show X-1"', sub=False, env=COORDINATOR))

    def test_a_mention_on_an_unreadable_line_runs(self):
        commit = 'python "%s/tools/commit.py" -C "%s"' % (W.fwd(self.w.kit_dir), self.wt)
        for text in ('%s -m "fix tools/backlog.py block; tests" a.py && bash -c "$C"' % commit,
                     'cat > notes.md <<EOF\npython tools/backlog.py %s\nEOF\nbash -c "$C"' % self.TOP_RUN,
                     'grep -n close tools/backlog.py; bash -c "$C"'):
            with self.subTest(text):
                self.allowed(self.cmd(text))

    def test_a_computed_script_word_ending_in_backlog_py(self):
        for text, tool in (('python "$K/tools/backlog.py" %s' % self.TOP_RUN, 'Bash'),
                           ('python $env:K\\tools\\backlog.py %s' % self.TOP_RUN, 'PowerShell')):
            with self.subTest(text):
                self.refused(self.cmd(text, tool=tool))
                self.allowed(self.cmd(text.replace(self.TOP_RUN, 'show X-1'), tool=tool))
                self.allowed(self.cmd(text, tool=tool, sub=False, env=COORDINATOR))
        self.allowed(self.cmd('python "$K/tools/other.py" %s' % self.TOP_RUN))

    def test_a_shell_script_it_runs(self):
        bad = self.script('x.sh', 'cd "%s"\npython tools/backlog.py %s\n' % (self.wt, self.TOP_RUN))
        good = self.script('y.sh', 'python tools/backlog.py show X-1\n')
        hidden = self.script('z.sh', 'bash -c "$C python tools/backlog.py show X-1"\n')
        ps1 = self.script('x.ps1', 'python tools/backlog.py %s\n' % self.TOP_RUN)
        for text, tool in (('bash "%s"' % bad, 'Bash'), ('sh x.sh', 'Bash'), ('source x.sh', 'Bash'),
                           ('bash "%s"' % hidden, 'Bash'),
                           ('powershell -NoProfile -File "%s"' % ps1, 'PowerShell'), ('& .\\x.ps1', 'PowerShell')):
            with self.subTest(text):
                d = self.refused(self.cmd(text, tool=tool))
                self.assertIn(' runs ', d.reason)
        self.allowed(self.cmd('bash "%s"' % good))
        self.allowed(self.cmd('bash missing.sh'))
        self.allowed(self.cmd('bash "%s"' % bad, sub=False, env=COORDINATOR))

    def test_a_python_script_it_runs(self):
        bad = self.script('x.py', 'import subprocess\nsubprocess.run(["python", "tools/backlog.py", "block", "X-1"])\n')
        good = self.script('y.py', 'print("ok")\n')
        self.refused(self.cmd('python "%s"' % bad), 'backlog-raw-write')
        self.allowed(self.cmd('python "%s"' % good))
        self.allowed(self.cmd('python "%s"' % bad, sub=False, env=COORDINATOR))

    # a script that only prints the tool's command lines (seen refused live: a repository's script
    # that builds `kit backlog add ...` lines for its coordinator); backlogrole.py_reach
    PRINTS = ("# the coordinator runs: python tools/backlog.py add\n"
              "print('kit backlog add X-2 --summary s')\n"
              "print('python tools/backlog.py add --summary s')\n"
              "n = 2\nprint(f'kit backlog add X-{n}')\n")
    SHAPE = ('"""Revalidates rows against a diff.\n\nusage: python tools/x.py --diff REPORT.json\n\n'
             'Exit codes: 0 none, 1 found, 2 refused. Output: one ready-to-run `backlog.py add` line for the '
             'coordinator; the record id is a suggestion. Checklist:\ndocs/ops/x.md.\n"""\n'
             "import argparse\nimport json\nimport os\nimport sys\n\n\n"
             "def _q(s):\n    return '\"' + s.replace('\"', \"'\") + '\"'\n\n\n"
             "def backlog_line(build, name):\n"
             "    return ('kit backlog add %s --summary %s --found-on none') % (name, _q('build %d' % build))\n\n\n"
             "def main():\n    ap = argparse.ArgumentParser(description=__doc__.split('\\n')[0])\n"
             "    ap.add_argument('--diff')\n"
             "    args = ap.parse_args()\n    out = [backlog_line(1, 'X'), json.dumps(os.path.basename(args.diff or ''))]\n"
             "    sys.stdout.write('\\n'.join(out) + '\\n')\n    return 0\n\n\n"
             "if __name__ == '__main__':\n    sys.exit(main())\n")

    def test_a_python_script_that_only_prints_the_tool_runs(self):
        for name, body in (('p.py', self.PRINTS), ('shape.py', self.SHAPE),
                           ('u8.py', '# -*- coding: utf-8 -*-\n' + self.PRINTS)):
            with self.subTest(name):
                self.allowed(self.cmd('python "%s"' % self.script(name, body)))

    REACHES = (
        "import subprocess\nsubprocess.run(['python', 'tools/backlog.py', 'block', 'X-1'])\n",
        "import subprocess\nsubprocess.run(['python', 'tools/' + 'backlog.py', 'close', 'X-1'])\n",
        "from subprocess import run as r\nr('kit backlog close X-1')\n",
        "import os\nos.system('kit backlog close X-1')\n",
        "import os as o\nf = o.system\nf('python tools/backlog.py close X-1')\n",
        "from os import system\nsystem('python tools/backlog.py close X-1')\n",
        "import os\ngetattr(os, 'sys' + 'tem')('python tools/backlog.py close X-1')\n",
        "__import__('o' + 's').popen('python tools/backlog.py close X-1')\n",
        "import importlib\nimportlib.import_module('kitlib.backlog.store')\n",
        "exec(\"import os; os.system('python tools/backlog.py close X-1')\")\n",
        "import runpy\nrunpy.run_path('tools/backlog.py')\n",
        "import kitlib.backlog.store as s\ns.save()\n",
        "from kitlib import backlog\nbacklog.store.save()\n",
        "from kitlib.backlog.store import *\n",
        "import sys\nsys.path.insert(0, 'tools')\nimport backlog\nbacklog.main(['close', 'X-1'])  # backlog.py\n",
        # python -x skips the first line: the string below it is then code
        "x = '''\nimport os; os.system('python tools/backlog.py close X-1')\n'''#'''\n",
        # a coding python reads otherwise than the guard: refused as the name alone
        "# coding: utf-7\n# tools/backlog.py +AAo-import os+AAo-\n",
        "\r# coding: utf-7\r# tools/backlog.py +AAo-import os+AAo-\r",      # lines ended by a lone \r
        # python -x skips to the first \n: its first line there is the coding line
        "#!x\r\r\r\n# coding: utf-7\n# tools/backlog.py +AAo-import os+AAo-\n",
        # text that does not parse: refused as the name alone
        "print('tools/backlog.py'\n",
        # a runner named by a string's dotted part (pkgutil.resolve and the like)
        "from mylib import resolve\nresolve('os.system')('python tools/backlog.py close X-1')\n",
        "from mylib import resolve\nresolve('os:system')('python tools/backlog.py close X-1')\n",
        # a verb that is no read (backlogrole._names_run): computed, starred, a format, an f-string's, a write
        "import subprocess\nsubprocess.run(['python', 'tools/backlog.py', verb, 'X-1'])\n",
        "import subprocess\nsubprocess.run(['python', 'tools/backlog.py', *args])\n",
        "import os\nos.system('python tools/backlog.py %s X-1' % 'close')\n",
        "import os\nv = 'close'\nos.system(f'python tools/backlog.py {v} X-1')\n",
        "import os\nos.system(b'python tools/backlog.py close X-1')\n",
        "import os, subprocess, sys\n"
        "subprocess.run([sys.executable, os.path.join(k, 'tools', 'backlog.py'), '-C', r, 'close', x])\n",
        "import unittest\nX = (1, 'backlog.py:close', None)\n",
        # the kit command split across list items
        "import subprocess\nsubprocess.run(['kit', 'backlog', 'close', 'X-1'])\n",
        "import subprocess, sys\nsubprocess.run([sys.executable, 'tools/kit.py', 'backlog', 'close', 'X-1'])\n")

    def test_a_python_script_that_reaches_the_tool_is_refused(self):
        for k, body in enumerate(self.REACHES):
            with self.subTest(body):
                path = self.script('r%d.py' % k, body)
                d = self.refused(self.cmd('python "%s"' % path), 'backlog-raw-write')
                self.assertIn('whose code ', d.reason)
                self.allowed(self.cmd('python "%s"' % path, sub=False, env=COORDINATOR))

    # a repository's script and its test that only ask the tool for a record (seen refused live: a game repository's
    # tools/live_rerun_gate.py and tools/test_live_rerun_gate.py), their strings verbatim; backlogrole._names_run
    GATE = r'''"""The rerun gate: names a record the backlog store does not hold (or the store
cannot be asked: the live kit's
`backlog.py show`, which fetches the store, fails closed).
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import _paths  # noqa: E402  (the live kit, whose backlog.py answers for a record)


def _record_exists(root, record):
    """True when the backlog store holds `record` (an ended one too): the live kit's
    `backlog.py -C <root> show <record>` exits 0; False on its exit 1 `NOT FOUND`."""
    kit = _paths.live_kit()
    r = subprocess.run([sys.executable, os.path.join(kit, 'tools', 'backlog.py'), '-C', root, 'show', record],
                       capture_output=True, text=True)
    if r.returncode == 0:
        return True
    raise RuntimeError('the backlog store cannot be asked for %s (backlog.py show exit %d)' % (record, r.returncode))
'''
    GATE_TEST = r'''"""Tests for tools/live_rerun_gate.py."""
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import live_rerun_gate as gate  # noqa: E402

RECORD = 'X-1'


class RecordCheck(unittest.TestCase):
    """_record_exists asks the live kit's backlog.py show (its kit and process stubbed here)."""

    def test_the_store_is_asked_through_the_kits_backlog_show(self):
        with mock.patch.object(gate._paths, 'live_kit', return_value='KIT'), \
                mock.patch.object(gate.subprocess, 'run') as run:
            for rc, stdout, want in ((0, 'X  rank *  ended\n', True), (1, 'NOT FOUND: no record\n', False),
                                     (1, 'backlog.py: fetch failed\n', None), (2, '', None)):
                run.return_value = mock.Mock(returncode=rc, stdout=stdout)
        self.assertEqual([os.path.join('KIT', 'tools', 'backlog.py'), '-C', 'ROOT', 'show', RECORD],
                         run.call_args[0][0][1:])
'''

    def test_a_python_script_that_only_reads_the_tool_runs(self):
        os.makedirs(os.path.join(self.w.wt, 'tools'))
        for name, body in (('tools/live_rerun_gate.py', self.GATE), ('tools/test_live_rerun_gate.py', self.GATE_TEST)):
            with self.subTest(name):
                self.script(name, body)
                self.allowed(self.cmd('python %s --script "x"' % name))
                self.script(name, body.replace("'show', R", "'close', R").replace("'show', r", "'close', r"))
                self.refused(self.cmd('python %s --script "x"' % name), 'backlog-raw-write')
        for k, body in enumerate(("import os\nos.system('python tools/backlog.py next')\n",
                                  "import subprocess\nsubprocess.run(['python', 'tools/backlog.py', 'list'])\n",
                                  "import subprocess\nsubprocess.run(['kit', 'backlog', 'show', 'X-1'])\n",
                                  "breakpoint()  # then: python tools/backlog.py close X-1\n",
                                  '"""Then run: python tools/backlog.py close X-1"""\nimport os\nos.system("git status")\n')):
            with self.subTest(body):
                self.allowed(self.cmd('python "%s"' % self.script('n%d.py' % k, body)))
        self.allowed(self.cmd('python -c "import os; os.system(\'python tools/backlog.py show X-1\')"'))
        d = self.cmd('python -c "import subprocess; subprocess.run([\'kit\', \'backlog\', \'close\', \'X-1\'])"')
        self.refused(d, 'backlog-raw-write')

    def test_a_python_script_that_only_imports_the_backlog_runs(self):
        # an import counts only when the code uses it (backlogrole._tree_reach); used: REACHES
        for k, body in enumerate(("import kitlib.backlog.store as s\n", "from kitlib import backlog\n")):
            with self.subTest(body):
                self.allowed(self.cmd('python "%s"' % self.script('i%d.py' % k, body)))

    def test_python_dash_with_arguments_reads_its_standard_input(self):
        # python - <args>: standard input is the code, the words after `-` its sys.argv (backlogrole.reads_stdin)
        bad = self.script('f.py', 'import kitlib.backlog.store as s\ns.save()\n')
        gen = self.script('gen.py', self.PRINTS)
        for text in ('python - x < "%s"' % bad, 'python "%s" | python - x' % gen):
            with self.subTest(text):
                self.refused(self.cmd(text), 'backlog-raw-write')

    def test_a_python_script_importing_kitlib_with_a_backlog_path_as_data(self):
        # backlogrole._tree_reach: a kitlib import counts only beside a use of the backlog, so a
        # kitlib/backlog path given as data passes; a script that writes the store stays refused
        good = self.script('sel.py', "from kitlib.tooldeps import selftree, config\n"
                                     "print(selftree.selection(['kitlib/backlog/store.py'], selftree.tree('.'), "
                                     "config.load('.')))\n")
        self.allowed(self.cmd('python "%s"' % good))
        for k, body in enumerate((
                "from kitlib.tooldeps import selftree\nfrom kitlib.backlog import store\n"
                "store.save('kitlib/backlog/store.py')\n",
                "import kitlib.tooldeps\nkitlib.backlog.store.save('kitlib/backlog/store.py')\n")):
            with self.subTest(body):
                self.refused(self.cmd('python "%s"' % self.script('w%d.py' % k, body)), 'backlog-raw-write')

    def test_a_python_script_past_the_read_cap_is_judged_by_the_name(self):
        # the guard reads SCRIPT_CAP (256 KB): the runner past it is never seen, so the name alone refuses
        body = "print('tools/backlog.py')\n#" + 'x' * (300 * 1024) + "\nimport os\nos.system('x')\n"
        d = self.refused(self.cmd('python "%s"' % self.script('big.py', body)), 'backlog-raw-write')
        self.assertIn('whose code names ', d.reason)
        self.assertNotIn('can run it', d.reason)

    def test_a_python_script_piped_into_a_runner_is_judged_by_the_name(self):
        # what it prints is the runner's code: a printed tools/backlog.py line runs
        gen = self.script('gen.py', self.PRINTS)
        for text, tool in (('python "%s" | bash' % gen, 'Bash'), ('python gen.py | sh', 'Bash'),
                           ('python gen.py | python', 'Bash'), ('python gen.py | python -', 'Bash'),
                           ('python gen.py 2>&1 | tee log.txt | bash', 'Bash'),
                           ('python gen.py | xargs python', 'Bash'),
                           ('python gen.py | pwsh -NoProfile', 'PowerShell'), ('python gen.py | iex', 'PowerShell'),
                           ('python gen.py | Out-String | iex', 'PowerShell'),
                           ('iex (python gen.py | Out-String)', 'PowerShell'),
                           ('(python gen.py) | bash', 'Bash'), ('{ python gen.py; } | bash', 'Bash'),
                           # what it prints held in another command's word
                           ('eval "$(python gen.py)"', 'Bash'), ('bash -c "$(python gen.py)"', 'Bash'),
                           ('bash <(python gen.py)', 'Bash'), ('python $(python gen.py)', 'Bash')):
            with self.subTest(text):
                self.refused(self.cmd(text, tool=tool), 'backlog-raw-write')
                self.allowed(self.cmd(text, tool=tool, sub=False, env=COORDINATOR))
        for text in ('python gen.py', 'python gen.py 2>&1 | tail -50', 'python gen.py | grep backlog',
                     'python gen.py | python summarize.py', 'python gen.py > out.txt'):
            with self.subTest(text):
                self.allowed(self.cmd(text))

    def test_a_python_script_in_a_folder_the_guard_cannot_place_is_judged(self):
        # a worker's `(cd "$R/old" && python tools/test_log_tokens.py ...)` crashed the guard
        # (AttributeError: the unplaced script has no path to name), which the hook answers as a
        # guard-error deny; it reads nothing, as a missing script
        self.script('gen.py', self.PRINTS)
        for text in ('(cd "$R" && python gen.py)', '{ cd "$R"; python gen.py; }',
                     'echo "$(cd "$R" && python gen.py)"'):
            with self.subTest(text):
                try:
                    d = self.cmd(text)
                except Exception as e:          # noqa: BLE001 - a raise is the guard-error deny
                    self.fail('the guard raised %s: %s' % (type(e).__name__, e))
                self.allowed(d)

    def test_the_kits_own_python_is_not_judged(self):
        code = 'from kitlib.backlog import policy\npolicy.sort()\n'
        kit_tool = os.path.join(self.w.kit_dir, 'tools', 'audit.py')
        checkout = os.path.join(self.w.wt, 'kitco')
        for d in (os.path.dirname(kit_tool), os.path.join(checkout, 'kitlib'), os.path.join(checkout, 'tests')):
            os.makedirs(d, exist_ok=True)
        open(os.path.join(checkout, 'kit.json'), 'w').close()
        for path in (kit_tool, os.path.join(checkout, 'tests', 'test_x.py')):
            with open(path, 'w', encoding='utf-8') as f:
                f.write(code)
            with self.subTest(path):
                self.allowed(self.cmd('python "%s"' % W.fwd(path)))
        self.refused(self.cmd('python "%s"' % self.script('x.py', code)), 'backlog-raw-write')

    def test_a_script_at_a_kit_checkouts_root_is_judged(self):
        checkout = os.path.join(self.w.wt, 'kitco')
        os.makedirs(os.path.join(checkout, 'kitlib'), exist_ok=True)
        open(os.path.join(checkout, 'kit.json'), 'w').close()
        for name, code in (('batch.py', 'from kitlib.backlog import policy\npolicy.sort()\n'), ('ok.py', 'print(1)\n')):
            with open(os.path.join(checkout, name), 'w', encoding='utf-8') as f:
                f.write(code)
        d = self.refused(self.cmd('python "%s"' % W.fwd(os.path.join(checkout, 'batch.py'))), 'backlog-raw-write')
        self.assertIn('backlog.py" -C <worktree> <verb>', d.instead)
        self.allowed(self.cmd('python "%s"' % W.fwd(os.path.join(checkout, 'ok.py'))))
        self.allowed(self.cmd('python "%s"' % W.fwd(os.path.join(checkout, 'batch.py')), sub=False, env=COORDINATOR))

    def test_a_command_piped_into_a_runner(self):
        bad = self.script('x.sh', 'python tools/backlog.py %s\n' % self.TOP_RUN)
        good = self.script('y.sh', 'python tools/backlog.py show X-1\n')
        self.script('x.ps1', 'python tools/backlog.py %s\n' % self.TOP_RUN)
        self.script('y.ps1', 'python tools/backlog.py show X-1\n')
        heredoc = "cat <<'EOF' | bash\npython tools/backlog.py %s\nEOF"
        for text, tool in ((heredoc % self.TOP_RUN, 'Bash'),
                           ("cat <<< 'python tools/backlog.py %s' | tee log | sh" % self.TOP_RUN, 'Bash'),
                           ('cat x.sh | bash', 'Bash'), ('cat "%s" | bash' % bad, 'Bash'), ('bash < x.sh', 'Bash'),
                           ('Get-Content x.ps1 | powershell -', 'PowerShell'),
                           ('curl -s https://example.com/tools/backlog.py | bash', 'Bash')):
            with self.subTest(text):
                d = self.refused(self.cmd(text, tool=tool))
                self.assertNotIn('script file', d.instead)
                self.allowed(self.cmd(text, tool=tool, sub=False, env=COORDINATOR))
        for text, tool in ((heredoc % 'show X-1', 'Bash'), ('cat y.sh | bash', 'Bash'), ('bash < y.sh', 'Bash'),
                           ('Get-Content y.ps1 | powershell -', 'PowerShell'),
                           ('cat x.sh | grep backlog.py; bash -c "$C"', 'Bash'),
                           ('cat x.sh | python summarize.py', 'Bash')):
            with self.subTest(text):
                self.allowed(self.cmd(text, tool=tool))

    def test_a_file_that_is_not_regular_is_refused(self):
        os.makedirs(os.path.join(self.w.wt, 'adir.sh'), exist_ok=True)
        for text in ('bash /dev/stdin', 'bash adir.sh', 'source /dev/fd/0'):
            with self.subTest(text):
                d = self.refused(self.cmd(text))
                self.assertIn('not a regular file', d.reason)
                self.allowed(self.cmd(text, sub=False, env=COORDINATOR))
        self.allowed(self.cmd('bash missing.sh'))
        self.allowed(self.cmd('bash < /dev/null'))
        self.script('x.sh', 'python tools/backlog.py %s\n' % self.TOP_RUN)
        self.refused(self.cmd('cat x.sh | source /dev/stdin'))
        self.refused(self.cmd('bash /dev/stdin <<< "python tools/backlog.py %s"' % self.TOP_RUN))
        self.allowed(self.cmd('bash /dev/stdin <<< "python tools/backlog.py show X-1"'))
        self.allowed(self.cmd('source /dev/stdin <<EOF\ngit status\nEOF'))

    def test_an_unread_run_names_the_tools_literal_form(self):
        d = self.refused(self.cmd('bash -c "$PRE python tools/backlog.py %s"' % self.TOP_RUN))
        self.assertTrue(d.instead.endswith('backlog.py" -C <worktree> <verb> <arguments>'), d.instead)
        self.assertTrue(d.instead.startswith('python "'), d.instead)
        self.assertIn('directly as a command of its own:', d.reason)
        self.assertNotIn('script file', d.reason + d.instead)
        d = self.refused(self.cmd('bash /dev/fd/0'))
        self.assertTrue(d.instead.endswith('backlog.py" -C <worktree> <verb> <arguments>'), d.instead)

    def test_gate_allow_where_the_guard_cannot_read_it(self):
        self.refused(self.cmd('bash -c "cd $W && python tools/gate.py allow kit/x"'), 'gate-allow')
        self.allowed(self.cmd('bash -c "cd $W && python tools/gate.py --full"'))
        self.allowed(self.cmd('python "%s/tools/commit.py" -m "docs: gate.py allow" a.md && bash -c "$C"'
                              % W.fwd(self.w.kit_dir)))


class PathStore(FolderStore):
    kit = {'repo': {'name': 'demo', 'push_block': True}, 'backlog': {'store': 'kit/backlog'}}
    folder = ('kit', 'backlog')


class RootPathStore(Base):
    kit = {'repo': {'name': 'demo', 'push_block': True}, 'backlog': {'store': 'backlog'}}

    def test_heredoc_code_writing_a_root_folder_store(self):
        # store_hit's folder name starts at a path boundary: kitlib/backlog/ is not the store backlog/
        for path, hit in (('backlog/X-1.md', True), ('kitlib/backlog/x.py', False)):
            line = "python - <<'EOF'\nopen('%s', 'w')  # tools/backlog.py\nEOF" % path
            with self.subTest(path):
                if hit:
                    self.refused(self.cmd(line), 'backlog-raw-write')
                else:
                    self.allowed(self.cmd(line))


class RefStoreFolder(Base):
    def test_a_ref_store_has_no_record_files(self):
        ev = event('Write', {'file_path': os.path.join(self.w.wt, 'docs', 'backlog', 'X-1.md'), 'content': 'x'},
                   self.w.wt, True, 'worker')
        self.assertIsNone(decide(ev, self.w.ctx(environ={})))


if __name__ == '__main__':
    unittest.main()
