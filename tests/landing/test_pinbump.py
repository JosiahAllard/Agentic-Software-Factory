"""kitlib.landing.pinbump (docs/pin-bump.md): a producer's moved pin filed as an unpriced record in
each grouped consumer's store (file_bumps), the landing's hook into it (After.file_pin_bumps), and
the consumer's apply into its worktree (apply, tools/pin_bump.py). Real temp repositories: a
producer, and a consumer with a ref store on a bare remote, grouped in a temp home's machine
config."""
import os
import subprocess
import sys
import time
import types
import unittest
from unittest import mock

from kitlib.backlog import opener, plan_edit, plan_end
from kitlib.backlog import scope as bscope
from kitlib.landing import after, pinbump
import kitlib.config as kconfig
from tests import home as thome
from tests.backlog.helpers import kit_json_ref
from tests.gitfixture import TempRepo, fixture_env
from tests.landing.test_land import BRANCH
from tests.landing.test_land_feed import FakeHub, FeedCase

PIN = 'protocol-pin.props'
V1 = b'version=1\r\nhash=aaa\r\n'
V2 = b'version=2\r\nhash=bbb\r\n'
PUBLISH = {'repo': {'name': 'producer'},
           'feeds': {'publish': [{'name': 'protocol', 'pin': PIN}]}}
TAKE = {'feed': 'protocol', 'from': 'producer', 'paths': [PIN]}


class Case(unittest.TestCase):
    TAKE = TAKE
    STORE = 'ref'

    def setUp(self):
        patch = mock.patch.dict(os.environ, fixture_env(), clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.home = thome.temp_home(self)
        self.producer = self.repo()
        self.producer.write('.kit.json', __import__('json').dumps(PUBLISH))
        self.write_bytes(self.producer, PIN, V1)
        self.old = self.producer.commit('pin v1', '.kit.json', PIN)
        self.write_bytes(self.producer, PIN, V2)
        self.new = self.producer.commit('pin v2', PIN)
        self.consumer = self.repo(bare_remote=True)
        self.write_bytes(self.consumer, PIN, V1)
        self.consumer.commit('the pinned file', PIN)
        data = {'repo': {'name': 'consumer'}, 'feeds': {'pins': [self.TAKE]}}
        if self.STORE != 'ref':
            data['backlog'] = {'store': self.STORE}
        kit_json_ref(self.consumer, data)
        self.consumer.git('push', '-q', 'origin', 'main')
        self.group([self.producer.root, self.consumer.root])
        self.lines = []

    def repo(self, **kw):
        r = TempRepo(**kw)
        self.addCleanup(r.cleanup)
        return r

    def write_bytes(self, repo, rel, data):
        with open(os.path.join(repo.root, rel), 'wb') as f:
            f.write(data)

    def group(self, paths):
        thome.machine_config(self.home, {'guard_repo_groups': {'split': paths}})

    def file(self, old=None, new=None, deadline=None):
        pinbump.file_bumps(self.producer.root, kconfig.load(self.producer.root),
                           old or self.old, new or self.new, self.lines.append,
                           time.monotonic() + 60 if deadline is None else deadline)
        return self.lines

    def blob(self):
        return self.producer.git('rev-parse', '%s:%s' % (self.new, PIN))

    def rid(self):
        return pinbump.record_id('protocol', self.blob())

    def records(self):
        ctx = opener.open_store(self.consumer.root, fetch=True, probes=opener.NO_PROBES)
        snap = ctx.store.load()
        return {r.stem: r for r in snap.records}


class Files(Case):
    def test_a_changed_pin_files_one_unpriced_record_in_the_consumer_store(self):
        lines = self.file()
        rid = self.rid()
        self.assertTrue(any(l.startswith('pin-bump: consumer: ADDED %s' % rid) for l in lines),
                        lines)
        rec = self.records()[rid]
        self.assertEqual(rec.get('priority'), '-')
        self.assertEqual(rec.all('scope'), [PIN])
        self.assertEqual(rec.get('ref'), 'pin-bump protocol producer %s %s' % (self.new, PIN))
        self.assertIn('pin_bump.py -C <worktree> apply %s' % rid, rec.text)
        self.assertEqual(rid, 'PIN-%s-%s' % ('PROTOCOL', self.blob()[:10].upper()))

    def test_a_second_filing_says_already_filed_and_adds_nothing(self):
        self.file()
        before = self.records()[self.rid()].text
        self.lines = []
        lines = self.file()
        self.assertIn('pin-bump: consumer: %s is already filed' % self.rid(), lines)
        self.assertEqual(self.records()[self.rid()].text, before)

    def test_an_unchanged_pin_files_nothing_and_says_nothing(self):
        self.producer.write('other.txt', 'x\n')
        later = self.producer.commit('not the pin', 'other.txt')
        self.assertEqual(self.file(old=self.new, new=later), [])
        self.assertNotIn(self.rid(), self.records())

    def test_a_retired_id_is_a_warning_with_the_add_command(self):
        self.file()
        ctx, _why = opener.open_filing_store(self.consumer.root, 'test')
        ctx.store.write(lambda s: plan_end.plan_retire(s, ctx, self.rid(), 'built by hand'))
        self.lines = []
        lines = self.file()
        warn = [l for l in lines if 'WARNING: consumer %s not filed' % self.rid() in l]
        self.assertEqual(len(warn), 1, lines)
        self.assertIn('backlog.py', warn[0])
        self.assertIn('add %s' % self.rid(), warn[0])

    def test_past_the_deadline_a_consumer_gets_the_add_command_and_no_record(self):
        lines = self.file(deadline=time.monotonic() - 1)
        self.assertTrue(any('past the %d s cap' % pinbump.PIN_BUMP_S in l and 'add %s' % self.rid()
                            in l for l in lines), lines)
        self.assertNotIn(self.rid(), self.records())

    def test_a_listed_folder_that_is_no_main_top_gets_no_record(self):
        sub = os.path.join(self.consumer.root, 'docs')
        os.makedirs(sub, exist_ok=True)
        wt = self.consumer.worktree('elsewhere')
        self.group([self.producer.root, sub, wt])
        self.assertEqual(self.file(), [])
        self.assertNotIn(self.rid(), self.records())

    def test_a_consumer_in_no_group_with_the_producer_gets_nothing(self):
        thome.machine_config(self.home, {'guard_repo_groups': {
            'one': [self.producer.root], 'two': [self.consumer.root]}})
        self.assertEqual(self.file(), [])
        self.assertNotIn(self.rid(), self.records())


class OtherProducer(Case):
    TAKE = dict(TAKE, **{'from': 'someone-else'})

    def test_a_pin_of_another_producers_feed_is_not_filed(self):
        self.assertEqual(self.file(), [])
        self.assertNotIn(self.rid(), self.records())


class FolderStore(Case):
    STORE = 'main'

    def test_a_folder_store_consumer_gets_a_warning_and_no_write(self):
        status = self.consumer.git('status', '--porcelain')
        lines = self.file()
        self.assertEqual(len(lines), 1, lines)
        self.assertIn('its backlog store is the folder main', lines[0])
        self.assertIn('add %s' % self.rid(), lines[0])
        self.assertEqual(self.consumer.git('status', '--porcelain'), status)
        self.assertFalse(os.path.isdir(os.path.join(self.consumer.root, 'docs', 'backlog')))


class LandingHook(unittest.TestCase):
    """After.file_pin_bumps: only a landing onto the main branch files, and nothing it does
    reaches the landing."""

    def lander(self, staging):
        said = []
        obj = types.SimpleNamespace(staging=staging, root='R', cfg='C', expect_main='OLD',
                                    merge='NEW', say=said.append)
        return obj, said

    def test_a_landing_onto_the_main_branch_files_from_its_base_to_its_merge(self):
        obj, _said = self.lander(False)
        with mock.patch.object(pinbump, 'file_bumps') as fb:
            after.After.file_pin_bumps(obj)
        (root, cfg, old, new, say, deadline), _kw = fb.call_args
        self.assertEqual((root, cfg, old, new, say), ('R', 'C', 'OLD', 'NEW', obj.say))
        self.assertLessEqual(deadline, time.monotonic() + pinbump.PIN_BUMP_S)

    def test_a_landing_onto_a_staging_branch_files_nothing(self):
        obj, _said = self.lander(True)
        with mock.patch.object(pinbump, 'file_bumps') as fb:
            after.After.file_pin_bumps(obj)
        fb.assert_not_called()

    def test_an_exception_or_ctrl_c_is_a_warning_and_the_landing_stands(self):
        for exc in (RuntimeError('boom'), KeyboardInterrupt()):
            with self.subTest(type(exc).__name__):
                obj, said = self.lander(False)
                with mock.patch.object(pinbump, 'file_bumps', side_effect=exc):
                    after.After.file_pin_bumps(obj)
                self.assertEqual(len(said), 1)
                self.assertIn('pin-bump: WARNING: filing the pin bumps stopped', said[0])


class LandingFiles(FeedCase):
    """The lander calls After.file_pin_bumps once it landed onto the main branch."""

    def test_a_landing_files_from_its_base_to_its_merge(self):
        tip = self.branch_with('add a')
        with mock.patch.object(pinbump, 'file_bumps') as fb:
            out = self.lander(BRANCH, self.main, tip, hub=FakeHub(self)).run()
        self.landed(out)
        self.assertEqual(fb.call_args[0][2:4], (self.main, out.merge))


class Apply(Case):
    def setUp(self):
        Case.setUp(self)
        self.file()
        self.wt = self.consumer.worktree('bump')

    def add(self, rid, ref):
        ctx, _why = opener.open_filing_store(self.consumer.root, 'test')
        ctx.store.write(lambda s: plan_edit.plan_add(
            s, ctx, rid, 'a test record', [bscope.NONE], None, ref, found_on=bscope.NONE,
            why_not_folded='a test fixture'))

    def refused(self, rid, where=None):
        code, lines = pinbump.apply(where or self.wt, rid)
        self.assertEqual(code, pinbump.REFUSED, lines)
        self.assertTrue(lines[-1].startswith('REFUSED: pin_bump apply: '), lines)
        with open(os.path.join(self.wt, PIN), 'rb') as f:
            self.assertEqual(f.read(), V1)
        return lines[-1]

    def test_the_pin_is_written_byte_for_byte(self):
        code, lines = pinbump.apply(self.wt, self.rid())
        self.assertEqual(code, pinbump.OK, lines)
        with open(os.path.join(self.wt, PIN), 'rb') as f:
            self.assertEqual(f.read(), V2)

    def test_a_main_checkout_is_refused(self):
        why = self.refused(self.rid(), where=self.consumer.root)
        self.assertIn('not a linked worktree', why)

    def test_a_record_that_is_no_pin_bump_is_refused(self):
        self.add('EX-NOT-A-BUMP', 'daily-bisect %s' % self.new)
        self.assertIn('is not a pin-bump record', self.refused('EX-NOT-A-BUMP'))
        self.assertIn('no record NOPE', self.refused('NOPE'))

    def test_a_feed_this_repository_does_not_pin_is_refused(self):
        self.add('EX-PIN-OTHER-1', 'pin-bump other producer %s %s' % (self.new, PIN))
        self.assertIn('takes no feed other from producer', self.refused('EX-PIN-OTHER-1'))

    def test_a_commit_the_producer_does_not_have_is_refused(self):
        self.add('EX-PIN-PROTOCOL-2', 'pin-bump protocol producer %s %s' % ('1' * 40, PIN))
        self.assertIn('is not in', self.refused('EX-PIN-PROTOCOL-2'))

    def test_a_producer_in_no_group_with_this_repository_is_refused(self):
        self.group([self.consumer.root])
        self.assertIn('producer is in no guard_repo_groups group', self.refused(self.rid()))


    def test_the_record_is_read_from_the_store_filing_used(self):
        real = opener.open_filing_store
        seen = []

        def filing(top, session):
            seen.append(session)
            return real(self.consumer.root, session)
        with mock.patch.object(opener, 'open_filing_store', side_effect=filing):
            code, lines = pinbump.apply(self.wt, self.rid())
        self.assertEqual((code, seen), (pinbump.OK, [pinbump.SESSION]), lines)

    def test_no_filing_store_is_refused_with_its_reason(self):
        with mock.patch.object(opener, 'open_filing_store', return_value=(None, 'no PM data')):
            self.assertIn('no PM data', self.refused(self.rid()))


class ApplyCmd(Case):
    TAKE = {'feed': 'protocol', 'from': 'producer', 'paths': ['out.txt'],
            'cmd': ['{python}', '-c', 'import shutil, sys; shutil.copy(sys.argv[1], sys.argv[2])',
                    '{pin}', '{root}/out.txt']}

    def test_a_cmd_gets_the_pin_text_in_a_file_and_runs_in_the_worktree(self):
        self.file()
        wt = self.consumer.worktree('bump')
        code, lines = pinbump.apply(wt, self.rid())
        self.assertEqual(code, pinbump.OK, lines)
        with open(os.path.join(wt, 'out.txt'), 'rb') as f:
            self.assertEqual(f.read(), V2)

    def test_a_cmd_that_fails_is_refused_naming_its_exit(self):
        self.file()
        wt = self.consumer.worktree('bump')
        with mock.patch.object(pinbump.S, 'substitute',
                               return_value=[sys.executable, '-c', 'raise SystemExit(3)']):
            code, lines = pinbump.apply(wt, self.rid())
        self.assertEqual(code, pinbump.REFUSED, lines)
        self.assertIn('its cmd exited 3', lines[-1])


    def test_a_cmd_past_its_time_is_refused(self):
        self.file()
        wt = self.consumer.worktree('bump')
        with mock.patch.object(pinbump.inflight, 'run',
                               side_effect=subprocess.TimeoutExpired('x', pinbump.PIN_CMD_S)):
            code, lines = pinbump.apply(wt, self.rid())
        self.assertEqual(code, pinbump.REFUSED, lines)
        self.assertIn('ran past %d s' % pinbump.PIN_CMD_S, lines[-1])


class Cli(unittest.TestCase):
    def test_a_missing_id_is_usage(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__)))), 'tools'))
        self.addCleanup(sys.path.pop, 0)
        import pin_bump
        with mock.patch('sys.stderr'), self.assertRaises(SystemExit) as cm:
            pin_bump.main(['apply'])
        self.assertEqual(cm.exception.code, pin_bump.USAGE)


if __name__ == '__main__':
    unittest.main()
