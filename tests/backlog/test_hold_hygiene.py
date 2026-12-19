"""Hold hygiene. No write makes a hold with no end (plan.hold_end_error), which refuses `block
--on deliberate` as a retired member, with a reason or without; a hold on an item that closed or
retired is the `item: targets` WARN (kitlib.backlog.store_read.dangling_items)."""
import unittest

from kitlib.backlog import check as checkmod
from kitlib.backlog import record as rmod
from kitlib.backlog import store as smod
from kitlib.backlog import store_read

from tests.backlog.ownertree import setUpModule, tearDownModule  # noqa: F401 - the owner's tree
from tests.backlog import test_cli
from tests.backlog.helpers import ADD_FLAGS, parse


def snapshot(*recs):
    return store_read.Snapshot(list(recs), None, 'test', rmod.Rules())


def result(snap, name):
    return next(r for r in checkmod.check_store(snap) if r.name == name)


class ClosedItemHold(unittest.TestCase):

    def test_a_hold_on_an_item_with_no_record_is_the_item_targets_warning(self):
        # A closed, retired or deleted item has no record (record.py: there is no `closed`).
        snap = snapshot(parse('FOO', id='FOO', state='blocked', blocked_on='item:GONE'),
                        parse('BAR', id='BAR', state='blocked', blocked_on='item:FOO'))
        res = result(snap, rmod.ITEM_TARGETS)
        self.assertEqual([w.path for w in res.warnings], ['backlog/FOO.md'])
        self.assertIn('`item:GONE` names no live record', res.warnings[0].message)
        self.assertIn('if it lives in another repo\'s store, hold on `--on condition --until '
                      '"record:<repo>:GONE closed"`', res.warnings[0].message)
        self.assertFalse(res.red)

    def test_a_hold_written_with_another_repo_names_that_repo_and_id(self):
        snap = snapshot(parse('FOO', id='FOO', state='blocked',
                              blocked_on='item:otherrepo:A-X'))
        res = result(snap, rmod.ITEM_TARGETS)
        self.assertIn('`item:otherrepo:A-X` names no live record', res.warnings[0].message)
        self.assertIn('hold on `--on condition --until "record:otherrepo:A-X closed"`',
                      res.warnings[0].message)
        self.assertFalse(res.red)


class BlockCli(unittest.TestCase):
    setUp = test_cli.Cli.setUp
    run_tool = test_cli.Cli.run_tool
    ok = test_cli.Cli.ok

    def test_a_deliberate_block_is_refused_with_a_reason_or_without(self):
        self.ok('add', 'FOO', '--summary', 'a thing to hold for now', '--scope', 'a/foo.py',
                *ADD_FLAGS)
        before = self.repo.git('rev-parse', smod.STORE_REF)
        for reason in ((), ('--reason', 'waiting for the next pass over the guard')):
            with self.subTest(reason=reason):
                rc, out = self.run_tool('block', 'FOO', '--on', 'deliberate', *reason)
                self.assertEqual(rc, 2, out)
                self.assertIn('USAGE: `deliberate` names nothing the kit checks the end of', out)
                self.assertIn('Instead: `block FOO --on item:<ID>`', out)
        self.assertEqual(self.repo.git('rev-parse', smod.STORE_REF), before)


if __name__ == '__main__':
    unittest.main()
