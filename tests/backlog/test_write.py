"""kitlib.backlog.write: the one backlog write both writers run (tools/backlog.py and the kit-records
server). `inputs`, the checks moved out of the CLI (a required word, a blank one, a word the verb
does not take, the record id, `block --on deliberate` with no reason), judged the same on either
path; `run` refusing a row only the owner may take when `via` is MCP, and only then.

`run` is driven with a stub store (its write calls the plan on a stub snapshot) and the role check
and planner stubbed; the real store, check and plan run in tests/kitmcp/test_records.py and the CLI
tests."""
import types
import unittest
from unittest import mock

from kitlib.backlog import audit, opener, policy, write
from kitlib.backlog.errors import IndexStale, Refusal, Usage
from tests import inproc
from tests.backlog.helpers import ADD_WHY

BACKLOG = inproc.load_tool('backlog')

# One valid word set per verb (its required words given), from which each test takes one away.
VALID = {
    'add': dict(summary='a thing to do', found_on='none', why_not_folded=ADD_WHY, scope=['tools/x.py']),
    'set': {}, 'block': dict(on=['owner'], reason='asks Q-1'), 'unblock': {}, 'pull': {},
    'release': dict(reason='r'), 'close': dict(reason='r'), 'clear-review': dict(reason='r'),
    'retire': dict(why='w'), 'delete': dict(why='w'), 'set-status': dict(status='parked'), 'unpark': {},
    'retarget': dict(old='A', new='B'), 'uncite': {}, 'catch-up': dict(apply=['FOO.md']),
}


class Inputs(unittest.TestCase):
    def req(self, verb, rid='FOO', **words):
        return policy.request(verb, None if verb in policy.NO_ID else rid, **words)

    def test_every_write_verb_has_a_valid_case(self):
        self.assertEqual(set(VALID), set(policy.VERB_FIELDS))
        for verb, words in VALID.items():
            with self.subTest(verb=verb):
                self.assertIsNone(write.inputs(self.req(verb, **words)))

    def test_a_missing_or_blank_required_word_is_a_usage_error(self):
        for verb, (required, _) in policy.VERB_FIELDS.items():
            for name in required:
                for bad in (None, '', '   '):
                    with self.subTest(verb=verb, word=name, value=bad):
                        words = dict(VALID[verb], **{name: bad})
                        with self.assertRaises(Usage) as cm:
                            write.inputs(self.req(verb, **words))
                        self.assertIn('`%s` needs `%s`' % (verb, name), str(cm.exception))

    def test_the_record_id_is_required_but_for_the_verbs_that_take_none(self):
        for verb in policy.VERB_FIELDS:
            if verb in policy.NO_ID:
                continue
            for bad in (None, '', ' '):
                with self.subTest(verb=verb, id=bad):
                    with self.assertRaises(Usage) as cm:
                        write.inputs(self.req(verb, bad, **VALID[verb]))
                    self.assertIn('needs the record id', str(cm.exception))

    def test_a_word_the_verb_does_not_take_is_a_usage_error(self):
        req = policy.Request('close', 'FOO', None, {'reason': 'r', 'why': 'w'})
        with self.assertRaises(Usage) as cm:
            write.inputs(req)
        self.assertIn('`close` takes no `why`', str(cm.exception))

    def test_block_on_deliberate_needs_a_reason(self):
        for reason in (None, '  '):
            with self.subTest(reason=reason), self.assertRaises(Usage) as cm:
                write.inputs(self.req('block', on=['deliberate'], reason=reason))
            self.assertIn('`block --on deliberate` needs `--reason', str(cm.exception))
        self.assertIsNone(write.inputs(self.req('block', on=['deliberate'], reason='waits for the next release')))

    def test_the_cli_runs_the_same_checks_before_it_opens_the_store(self):
        """tools/backlog.py's path: request_of_args, then write.inputs; exit 2, nothing opened."""
        with mock.patch.object(BACKLOG, 'open_for', side_effect=AssertionError('opened')):
            for argv, said in ((['close', 'FOO', '--reason', '  '], '`close` needs `reason`'),
                               (['block', 'FOO', '--on', 'deliberate'], '`block --on deliberate` needs')):
                with self.subTest(argv=argv):
                    rc, out, err = inproc.run_main(BACKLOG.main, ['-C', '.'] + argv, {}, '.')
                    self.assertEqual(rc, 2, out + err)
                    self.assertIn(said, out + err)


class Store:
    """A stub store: write(plan) runs the plan on a stub snapshot and returns its change at TIP."""
    TIP = 'a' * 40
    session = 'kit-a'
    backend = types.SimpleNamespace(describe=lambda: 'the stub store')

    def write(self, plan):
        return plan('snap'), self.TIP


def change(writes=True):
    return types.SimpleNamespace(lines=['planned'], writes=writes, subject='backlog: close FOO', rows=())


class Run(unittest.TestCase):
    def setUp(self):
        self.ctx = types.SimpleNamespace(store=Store())
        self.req = policy.request('close', 'FOO', reason='done')
        self.planned = []

        def planner(req, ctx, environ=None, tree=None):
            def plan(snap):
                self.planned.append(snap)
                return change()
            return plan
        self.patch(opener, 'planner', side_effect=planner)
        self.audit = self.patch(audit, 'after_write', return_value=None)

    def patch(self, target, name, **kw):
        p = mock.patch.object(target, name, **kw)
        self.addCleanup(p.stop)
        return p.start()

    def rows(self, *rows):
        self.patch(policy, 'check', return_value=list(rows))

    def test_a_row_only_the_owner_may_take_is_refused_over_mcp_before_the_plan(self):
        self.rows('close-held')
        with self.assertRaises(Refusal) as cm:
            write.run(self.ctx, self.req, via=write.MCP)
        self.assertIn('`close-held`', str(cm.exception))
        self.assertIn("the owner's own included", str(cm.exception))
        self.assertEqual(self.planned, [])
        self.audit.assert_not_called()

    def test_the_cli_takes_it_when_its_role_check_passes(self):
        self.rows('close-held')
        out = write.run(self.ctx, self.req, via=write.CLI)
        self.assertEqual(self.planned, ['snap'])
        self.assertEqual(out.lines, ['planned', 'WROTE the stub store -> %s' % Store.TIP[:10],
                                     '  backlog: close FOO'])
        self.assertEqual(out.rows, ['close-held'])
        self.audit.assert_called_once_with('close', 'FOO', ['close-held'], Store.TIP, 'kit-a', None, via='cli')

    def test_a_row_anyone_may_take_runs_over_mcp_and_audits_via_mcp(self):
        self.rows('close')
        out = write.run(self.ctx, self.req, via=write.MCP)
        self.assertEqual(out.tip, Store.TIP)
        self.audit.assert_called_once_with('close', 'FOO', ['close'], Store.TIP, 'kit-a', None, via='mcp')

    def test_nothing_changed_writes_no_audit_line(self):
        self.rows('close')
        with mock.patch.object(opener, 'planner', return_value=lambda snap: change(writes=False)):
            out = write.run(self.ctx, self.req, via=write.MCP)
        self.assertEqual(out.lines[-1], 'nothing changed; nothing was written')
        self.assertIsNone(out.said)
        self.audit.assert_not_called()

    def test_an_index_left_stale_after_the_commit_is_reported_as_written(self):
        self.rows('close')
        stale = IndexStale('the index is stale', commit=Store.TIP)

        def write_then_stale(plan):
            plan('snap')
            raise stale
        self.ctx.store.write = write_then_stale
        out = write.run(self.ctx, self.req, via=write.CLI)
        self.assertIn('WROTE the stub store -> %s' % Store.TIP[:10], out.lines)
        self.assertEqual(out.lines[-1], write.index_stale_line(stale))


if __name__ == '__main__':
    unittest.main()
