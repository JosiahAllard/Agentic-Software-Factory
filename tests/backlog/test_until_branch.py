"""`--until "branch:<name> landed"` (docs/backlog.md "block --until"): the form, how it is
evaluated, the refusal of a branch that has already landed at block time, the hub job's reader
(also in the PM data worktree), and `list --blocked`'s "narrow and close?" mark for a held record
whose Part-of commits have landed."""
import datetime
import unittest

from kitlib.backlog import conditions as condmod
from kitlib.backlog import record as rmod
from kitlib.backlog import store as smod
from kitlib.backlog import store_ref
from kitlib.backlog.errors import Usage
from kitlib.hubjobs import unblock_conditions as U

from tests.backlog.ownertree import setUpModule, tearDownModule  # noqa: F401 - the owner's tree
from tests.backlog import test_add_found_on as found_on
from tests.backlog import test_cli
from tests.backlog.helpers import StoreCase, parse, record_text

FORM = 'branch:kit/slice-b1 landed'


class Reader(object):
    def __init__(self, landed):
        self.landed = landed

    def branch_landed(self, branch):
        return self.landed


class Form(unittest.TestCase):

    def test_the_form_parses(self):
        self.assertEqual(condmod.parse(FORM), condmod.Condition('branch', 'kit/slice-b1', 'landed'))
        self.assertEqual(condmod.kind_of(FORM), 'branch')

    def test_other_text_is_not_the_form(self):
        for text in ('branch:/x landed', 'branch:kit/x merged', 'branch: landed', 'branch:kit/x',
                     'branch:kit/x landed soon'):
            self.assertIsNone(condmod.parse(text), text)

    def test_met_unmet_and_unreadable(self):
        cond = condmod.parse(FORM)
        self.assertIs(condmod.evaluate(cond, Reader(True)), True)
        self.assertIs(condmod.evaluate(cond, Reader(False)), False)
        self.assertIsNone(condmod.evaluate(cond, Reader(None)))
        self.assertIsNone(condmod.evaluate(cond, object()), 'a reader without it cannot tell')

    def test_owner_cannot_end_on_a_branch(self):
        self.assertIn('owner', condmod.owner_error('owner', FORM))

    def test_a_branch_named_like_a_hub_id_is_not_a_citation(self):
        held = parse(state='blocked', blocked_on='condition',
                     until='condition branch:ui/T-12-fix landed')
        self.assertEqual(condmod.releasable(held, lambda i: 'done', lambda i: None), [])


class BlockTime(StoreCase):
    """A landed branch is merged into main and removed; an unlanded one is still a branch."""
    branch_with = found_on.FoundOn.branch_with
    land = found_on.FoundOn.land

    def block(self, branch):
        return self.verb('block', 'FOO', ['condition'], until='branch:%s landed' % branch)

    def test_an_unlanded_branch_is_written(self):
        self.seed({'FOO': record_text(id='FOO')})
        self.branch_with('kit/foo', 'kitlib/x/a.py')
        self.block('kit/foo')
        self.assertEqual(self.get('FOO').all('until'), ['condition branch:kit/foo landed'])

    def test_a_branch_that_has_landed_is_usage_and_writes_nothing(self):
        self.seed({'FOO': record_text(id='FOO')})
        self.land('kit/done', 'kitlib/x/done.py')
        with self.assertRaises(Usage) as cm:
            self.block('kit/done')
        self.assertIn('already landed', str(cm.exception))
        self.assertEqual(self.get('FOO').get('state'), 'open')


class HubReader(found_on.PmDataWorktree):
    """Readers.branch_landed measures `<code_remote>/<code_main>` as last fetched, also where the
    store root is the PM data worktree and local main lags."""

    def test_landed_not_landed_and_unreadable(self):
        stale = self.repo.head()
        self.land('kit/done', 'kitlib/x/done.py')
        self.lag_main(stale)
        for root in (self.repo.root, self.pm_worktree()):
            readers = U.Readers(None, None, None)
            readers.at(root, None)
            self.assertIs(readers.branch_landed('kit/done'), True, root)
            self.assertIs(readers.branch_landed('kit/never'), False, root)
        readers = U.Readers(None, None, None)
        self.assertIsNone(readers.branch_landed('kit/done'), 'no store is being read')


class NarrowAndClose(unittest.TestCase):
    """`list --blocked`: a held record with a landed Part-of line and a hold more than 7 days old."""
    setUp = test_cli.Cli.setUp
    run_tool = test_cli.Cli.run_tool
    ok = test_cli.Cli.ok

    def held(self, rid, *days):
        """A blocked record with a `Blocked on` note per day (days ago), as block --reason writes."""
        today = datetime.date.today()
        body = '\n'.join('Blocked on m%d (%s): waits' % (i, today - datetime.timedelta(days=d))
                         for i, d in enumerate(days))
        return rid, record_text(
            id=rid, state='blocked', blocked_on=['m%d' % i for i in range(len(days))],
            scope='a/%s/**' % rid.lower(), body=body)

    def publish(self, *pairs):
        backend = store_ref.RefBackend(self.repo.root, 'origin', smod.STORE_REF, smod.STORE_REF)
        backend.publish(smod.Store(backend, rmod.Rules()).load(), dict(pairs), 'seed\n')

    def marks(self):
        ids = ('OLD', 'NEW', 'NOPART', 'TWO', 'NONOTE')
        return {rid: l for l in self.ok('list', '--blocked').splitlines() for rid in ids
                if rid in l.split()}

    def test_the_mark_needs_a_landed_part_of_and_an_old_enough_hold(self):
        self.publish(self.held('OLD', 8), self.held('NEW', 6), self.held('NOPART', 9),
                     self.held('TWO', 3, 9),
                     ('NONOTE', record_text(id='NONOTE', state='blocked', blocked_on='m0',
                                            scope='a/nonote/**')))
        self.repo.write('part.txt', 'x\n')
        sha = self.repo.commit('part\n\nPart-of: OLD, NEW, TWO, NONOTE\n', 'part.txt')
        self.repo.git('push', 'origin', 'main')
        rows = self.marks()
        self.assertIn('[narrow and close?: Part-of landed %s, held since ' % sha[:10], rows['OLD'])
        self.assertIn('[narrow and close?', rows['TWO'])        # the oldest member's note decides
        for rid in ('NEW', 'NOPART', 'NONOTE'):
            self.assertNotIn('narrow and close', rows[rid], rid)

    def test_an_impossible_note_date_is_no_age_and_no_crash(self):
        today = datetime.date.today()
        bad = record_text(id='OLD', state='blocked', blocked_on='m0', scope='a/old/**',
                          body='Blocked on m0 (%d-02-30): waits' % today.year)
        self.publish(('OLD', bad))
        self.repo.write('part.txt', 'x\n')
        self.repo.commit('part\n\nPart-of: OLD\n', 'part.txt')
        self.repo.git('push', 'origin', 'main')
        self.assertNotIn('narrow and close', self.marks()['OLD'])


if __name__ == '__main__':
    unittest.main()
