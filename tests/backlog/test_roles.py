"""kitlib.backlog.roles against the approved design table and the owner's answers."""
import importlib
import os
import shutil
import tempfile
import unittest
from unittest import mock

from kitlib import content
from kitlib.backlog import policy
from kitlib.backlog import record
from kitlib.backlog import store as smod
from kitlib.backlog import store_ref
from kitlib.backlog import roles as R
from kitlib.config import schema
from tests import inproc
from tests.backlog.ownertree import setUpModule, tearDownModule  # noqa: F401 - the owner's tree
from tests.backlog.helpers import ADD_FLAGS, kit_json_ref, parse, priced
from tests.gitfixture import TempRepo, fixture_env, rmtree

BUILDERS = ('weak-worker', 'worker', 'senior-worker', 'opus-worker', 'strong-worker', 'helper', 'topic')
READ_ONLY = ('analyst', 'test-runner', 'consultant')
ROLES = ('owner', 'coordinator', 'deep-worker', 'lander', 'docs-writer') + \
    BUILDERS + READ_ONLY
CPO = ('coordinator', 'owner')
TOP = ('owner',)
OWN = dict.fromkeys(BUILDERS + ('deep-worker',), 'own-pull')

# action: (risk, roles always allowed, {role: the fact it needs}); one entry per design row
DESIGN = {
    'read': ('none', ROLES, {}),
    'add': ('low', tuple(r for r in ROLES if r not in READ_ONLY), {}),
    'set-text': ('low', CPO, OWN),
    'set-price': ('low', CPO, {}),
    'set-price-owner': ('medium', TOP, {}),
    'set-price-over-owner': ('medium', CPO, {}),    # the owner's price moved naming who priced it
    'set-other': ('medium', CPO, {}),       # the set fields no design row names
    'set-widen-collision': ('medium', CPO, {}),
    'pull': ('low', CPO + ('deep-worker',) + BUILDERS, {}),
    'pull-collision': ('medium', CPO, {}),
    'pull-held': ('refused', (), {}),
    'release': ('low', CPO, OWN),
    'block': ('low', CPO, OWN),
    'block-owner': ('medium', CPO, {}),
    'unblock-owner': ('medium', TOP, {}),
    'set-status': ('medium', CPO, {}),
    'close': ('medium', CPO, {'lander': 'via-land'}),
    'close-held': ('high', TOP, {}),
    'retire': ('medium', CPO, {}),
    'delete': ('medium', CPO, {}),
    'clear-review': ('medium', CPO, {}),
    'design-approve': ('medium', CPO, {}),  # only verdicts.publish_design writes it (docs/backlog.md "Design pulls")
    'retarget': ('high', TOP, {}),
    'catch-up': ('medium', CPO, {}),
    'ledger-add': ('low', CPO, {}),         # kit-records ledger_add (kitlib/kitmcp/records.py)
    'verdict-queue': ('low', CPO, {}),      # kit-land verdict_add and verdict_carry (kitlib/kitmcp/land.py)
    'raw-write': ('high', (), {}),
}
VERBS = {'next', 'show', 'list', 'check', 'stale', 'landable', 'find', 'add', 'set', 'block',
         'unblock',
         'pull', 'release', 'close', 'retire', 'delete', 'clear-review', 'set-status', 'unpark',
         'retarget', 'migrate', 'catch-up', 'design-approve', 'ledger-add', 'verdict-add',
         'verdict-carry'}
# `uncite --apply` takes the retarget row; roles.py's row names it, so the owner may apply it.
# The flag stays so a roles.py whose row lacks it still fails closed (no role may apply it).
UNCITE_ROW = 'uncite' in R.ACTIONS['retarget'].verbs
if UNCITE_ROW:
    VERBS.add('uncite')


class RolesTest(unittest.TestCase):
    def test_every_role_in_the_design_is_a_role(self):
        self.assertEqual(sorted(R.ROLES), sorted(ROLES))
        self.assertEqual((sorted(R.BUILDERS), sorted(R.READ_ONLY), sorted(R.DOCS), R.LANDERS),
                         (sorted(BUILDERS + ('deep-worker',)), sorted(READ_ONLY), ['docs-writer'],
                          ('lander',)))
        self.assertEqual(sorted(R.LEADS), sorted(CPO))
        self.assertEqual(sorted(R.SESSION_ONLY), ['consultant', 'coordinator', 'deep-worker', 'owner', 'topic'])
        self.assertIn('kitlib/backlog/roles.py', schema.OWNER_PATHS)

    def test_the_groups_are_read_from_the_role_files(self):
        """Every role file's role is in the group its mode (or `group:`) gives, and in
        no other; no name but the owner's is in a group without a role file (an old name is)."""
        roster = {r.name: r for r in content.roster(R.KIT)}
        groups = {'lead': R.LEADS, 'builder': R.BUILDERS, 'docs': R.DOCS, 'read-only': R.READ_ONLY,
                  'lander': R.LANDERS}
        for name, entry in roster.items():
            with self.subTest(role=name):
                self.assertEqual([g for g, names in groups.items() if name in names], [entry.group])
                self.assertEqual(name in R.SESSION_ONLY, entry.run == 'session')
        known = set(roster) | set(content.ALIASES) | {R.OWNER}
        self.assertLessEqual(set(R.ROLES), known)
        # test-runner's mode is `test`: read-only for the backlog, as the role policy holds its checkout
        self.assertEqual(roster['test-runner'].mode, 'test')
        self.assertIn('test-runner', R.READ_ONLY)

    def test_a_role_file_adds_a_role_to_its_group(self):
        """One file and nothing else: a new write role is a builder, a docs one a docs role."""
        top = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, top, True)
        roles = os.path.join(top, 'content', 'roles')
        os.makedirs(roles)
        head = '---\nname: %s\ndescription: d\ntier: light\nsandbox: read-only\ncapabilities: [read]\n'
        for name, extra in (('maker', 'mode: write\n'), ('scribe', 'mode: write\ngroup: docs\n'),
                            ('boss', 'mode: controller\nrun: session\n'), ('plain', '')):
            with open(os.path.join(roles, name + '.md'), 'w') as f:
                f.write(head % name + extra + '---\nbody\n')
        got = {r.name: (r.group, r.run) for r in content.roster(top)}
        self.assertEqual(got, {'boss': ('lead', 'session'), 'maker': ('builder', None),
                               'plain': (None, None), 'scribe': ('docs', None)})

    def reloaded(self, entries):
        """kitlib.backlog.roles as it reads with `entries` for the kit's roster; the real one after."""
        self.addCleanup(importlib.reload, R)
        with mock.patch.object(content, 'roster', return_value=tuple(entries)):
            return importlib.reload(R)

    def test_no_readable_role_file_lists_the_owner_alone(self):
        """Fails closed: with no role file read, every other role is unlisted (UNLISTED_MAY only)."""
        r = self.reloaded(())
        self.assertEqual(r.ROLES, ('owner',))
        self.assertEqual(r.role_of('pm', False), None)
        self.assertEqual(r.role_of('worker', True), None)
        self.assertTrue(r.allows('retarget', r.role_of('owner', False)))
        self.assertFalse(r.allows('add', r.role_of('worker', True)))

    def test_every_design_row_and_backlog_verb_is_present(self):
        self.assertEqual(set(R.ACTIONS), set(DESIGN))
        self.assertEqual({v for row in R.ACTIONS.values() for v in row.verbs}, VERBS)
        for action, (risk, allowed, when) in DESIGN.items():
            with self.subTest(action):
                row = R.ACTIONS[action]
                self.assertEqual((row.risk, sorted(row.allowed)), (risk, sorted(allowed)))
                self.assertEqual(sorted(row.when), sorted(when.items()))

    @unittest.skipUnless(UNCITE_ROW, "roles.py's retarget row does not name uncite yet (owner approval)")
    def test_uncite_is_the_retarget_rows_and_no_other(self):
        self.assertEqual(R.ACTIONS['retarget'].verbs, ('retarget', 'migrate', 'uncite'))
        self.assertEqual([n for n, row in R.ACTIONS.items() if 'uncite' in row.verbs], ['retarget'])

    def test_no_unknown_role_fact_risk_or_row_is_named(self):
        for action, row in R.ACTIONS.items():
            with self.subTest(action):
                self.assertLessEqual(set(row.allowed) | {r for r, _ in row.when}, set(R.ROLES))
                self.assertLessEqual({f for _, f in row.when}, set(R.FACTS))
                self.assertIn(row.risk, R.RISKS)
                self.assertLessEqual(set(row.over), set(R.ACTIONS) - {action})
        self.assertLessEqual(set(R.SESSION_ONLY), set(R.ROLES))

    def test_builders_never_close_and_only_the_leads_set_other_fields(self):
        for action in ('close', 'close-held', 'delete'):
            for role in R.BUILDERS:
                self.assertFalse(R.allows(action, role, R.FACTS), (action, role))
        for role in R.ROLES:
            self.assertEqual(R.allows('set-other', role, R.FACTS), role in CPO, role)

    def test_a_lead_deletes_and_clears_a_review_and_a_held_record_takes_the_top_gate(self):
        """Delete and clear-review are the leads' (medium, audited); deleting a held record
        takes close-held, the TOP gate that closing and retiring one take."""
        held = R.ACTIONS['close-held']
        self.assertEqual((set(held.verbs), set(held.over)), ({'close', 'retire', 'delete'},) * 2)
        self.assertIn(held.risk, R.AUDITED)
        for action in ('delete', 'clear-review'):
            self.assertIn(R.ACTIONS[action].risk, R.AUDITED, action)
            for role in R.ROLES:
                self.assertEqual(R.allows(action, role, R.FACTS), role in CPO, (action, role))
        for role in R.ROLES:
            self.assertEqual(R.allows('close-held', role, R.FACTS), role in TOP, role)

    def test_the_owner_takes_every_action_but_a_held_pull_or_a_raw_write(self):
        for action in R.ACTIONS:
            self.assertEqual(R.allows(action, 'owner'), action not in ('pull-held', 'raw-write'))

    def test_nobody_pulls_a_held_record_or_writes_the_store_raw_not_even_the_owner(self):
        self.assertEqual(set(R.ACTIONS['pull-held'].over), {'pull', 'pull-collision'})
        self.assertEqual(R.ACTIONS['raw-write'].verbs, ())    # no backlog.py verb is a raw write
        for role in R.ROLES + (None,):
            self.assertFalse(R.allows('pull-held', role, R.FACTS), role)
            self.assertFalse(R.allows('raw-write', role, R.FACTS), role)

    def test_a_when_grant_needs_its_fact_and_the_deep_worker_has_the_builders_grants(self):
        for action in ('set-text', 'release', 'block'):
            for role in ('worker', 'deep-worker'):
                self.assertFalse(R.allows(action, role), (action, role))
                self.assertTrue(R.allows(action, role, (R.OWN_PULL,)), (action, role))
        self.assertFalse(R.allows('close', 'lander', (R.OWN_PULL,)))
        self.assertTrue(R.allows('close', 'lander', (R.VIA_LAND,)))

    def test_a_session_role_needs_a_mark_and_an_unlisted_role_only_reads(self):
        self.assertEqual(R.role_of('coordinator', subagent=False), 'coordinator')
        self.assertIsNone(R.role_of('pm', subagent=False))            # the retired PM role is no role
        self.assertIsNone(R.role_of('conductor', subagent=False))     # the old name is no role
        self.assertEqual(R.role_of('lander', subagent=True), 'lander')
        for name in ('owner', 'pm', 'coordinator', 'deep-worker', 'consultant', 'conductor'):
            self.assertIsNone(R.role_of(name, subagent=True), name)
        for name in ('general-purpose', 'plain', 'marked-owner', '', None):
            self.assertIsNone(R.role_of(name, subagent=False), name)
        self.assertEqual(R.UNLISTED_MAY, (R.NONE,))     # an unlisted role only reads
        for action, row in R.ACTIONS.items():
            self.assertEqual(R.allows(action, None), row.risk == R.NONE, action)

    def test_the_set_data_matches_the_record_schema(self):
        # the -1 hold is retired: no HOLD value or set-hold row, and -1 is no price band
        self.assertFalse(hasattr(R, 'HOLD'))
        self.assertFalse(record.is_band(record.RETIRED_PRIORITY))
        for field in R.TEXT_FIELDS:
            self.assertTrue(field == 'body' or field in record.FIELDS, field)


def _rec(**over):
    return parse(**over)


def _price(priority, by=None):
    """policy.sort's `given` for `set ID --priority <priority> [--priority-by <by>]`."""
    changes = [('priority', [priority])] + ([('priority_by', [by])] if by is not None else [])
    return policy.given_of_set(changes)


BANDS = ('1', '2', '3', '4', '5')
UNPRICED = dict(priority='-', priority_by='-')
OWNER_BLOCKED = dict(state='blocked', blocked_on='owner', owner_ask='which one?')


class CoordinatorPrice(unittest.TestCase):
    """A coordinator prices 1-5 on an unpriced record, as an agent or recording an owner-given
    price (`priority_by: owner`); it moves or clears an owner's price naming who priced it, and
    retires or deletes an owner-priced record; a bare reprice of an owner's price (which would
    keep the owner's label) and a price on a record blocked on the owner stay the owner's. The
    rows are sorted as
    tools/backlog.py's check sorts them (policy.sort over the record it reads) and judged by
    roles.allows."""

    def refusal(self, role, given, rec):
        return policy.refusal(role, policy.sort('set', given, rec))

    def test_a_coordinator_sets_a_first_agent_price_of_1_to_5_on_an_unpriced_record(self):
        for band in BANDS:
            with self.subTest(band=band):
                rows = policy.sort('set', _price(band, 'agent'), _rec(**UNPRICED))
                self.assertEqual(rows, ['set-price', 'set-other'])
                self.assertIsNone(policy.refusal('coordinator', rows))

    def test_a_coordinator_moves_an_owner_price_only_naming_who_priced_it(self):
        """On a record the owner priced, `--priority N --priority-by agent` and the clear
        `--priority - --priority-by -` are set-price-over-owner, a lead's; a bare `--priority N`
        or `--priority -` would keep the owner's label on a lead's number, so it stays
        set-price-owner, the owner's alone (roles.TOP, PRICED_BY_OWNER)."""
        for by in TOP:
            for band in BANDS:
                with self.subTest(by=by, band=band):
                    rec = _rec(priority='3', priority_by=by)
                    for given in (_price(band, 'agent'), _price('-', '-')):
                        self.assertEqual(policy.sort('set', given, rec), ['set-price-over-owner'])
                        self.assertIsNone(self.refusal('coordinator', given, rec))
                    for given in (_price(band), _price('-')):
                        text = self.refusal('coordinator', given, rec)
                        self.assertIn('`set-price-owner` (risk medium)', text)

    def test_a_coordinator_retires_and_deletes_an_owner_priced_record(self):
        rec = _rec(priority='3', priority_by='owner')
        for verb in ('retire', 'delete'):
            with self.subTest(verb=verb):
                self.assertEqual(policy.sort(verb, {}, rec), [verb])
                self.assertIsNone(policy.refusal('coordinator', policy.sort(verb, {}, rec)))
        held = _rec(priority='3', priority_by='owner', **OWNER_BLOCKED)
        self.assertIn('`close-held` (risk high)',
                      policy.refusal('coordinator', policy.sort('retire', {}, held)))

    def test_a_coordinator_may_record_an_owner_given_price(self):
        for by in TOP:
            with self.subTest(by=by):
                self.assertIsNone(self.refusal('coordinator', _price('1', by), _rec(**UNPRICED)))

    def test_a_coordinator_may_not_price_a_record_blocked_on_the_owner(self):
        for rec in (_rec(**dict(UNPRICED, **OWNER_BLOCKED)),
                    _rec(priority='3', priority_by='agent', **OWNER_BLOCKED)):
            with self.subTest(priority=rec.get('priority')):
                text = self.refusal('coordinator', _price('3', 'agent'), rec)
                self.assertIn('`set-price-owner` (risk medium)', text)

    def test_a_coordinator_reprices_an_agent_price(self):
        """An agent price is set-price, the leads' row, whoever set it: `priority_by: agent`
        does not say which session priced, so a coordinator may move it within 1-5 (with or
        without `--priority-by agent`) or clear it. So is a `priority_by: pm` price: the PM role is
        gone, and only the owner's price is the owner's (roles.PRICED_BY_OWNER)."""
        for by in ('agent', 'pm'):
            rec = _rec(priority='3', priority_by=by)
            for given in (_price('1', 'agent'), _price('4', 'agent'), _price('5'), _price('-')):
                self.assertIsNone(self.refusal('coordinator', given, rec), (by, given))

    def test_the_owner_keeps_every_price_and_builders_take_none(self):
        recs = (_rec(**UNPRICED), _rec(priority='3', priority_by='agent'),
                _rec(priority='3', priority_by='pm'), _rec(priority='3', priority_by='owner'),
                _rec(**dict(UNPRICED, **OWNER_BLOCKED)))
        for rec in recs:
            # a bare `--priority 4` on an agent price is set-price alone, no set-other beside it
            for given in (_price('1', 'pm'), _price('3', 'owner'), _price('3', 'agent'),
                          _price('4'), _price('-')):
                for role in R.TOP:
                    self.assertIsNone(self.refusal(role, given, rec), (role, given))
                for role in R.BUILDERS + R.DOCS + R.READ_ONLY + R.LANDERS:
                    self.assertIsNotNone(self.refusal(role, given, rec), (role, given))
                    self.assertIsNotNone(policy.refusal(role, policy.sort('set', given, rec),
                                                        R.FACTS), (role, given))


class CoordinatorPriceCli(unittest.TestCase):
    """The same rule through tools/backlog.py, run with a coordinator's session mark."""

    def setUp(self):
        self.repo = TempRepo(bare_remote=True, prepare=kit_json_ref,
                             prepare_key='test_cli.Cli.kit_json_ref')
        self.addCleanup(self.repo.cleanup)
        home = tempfile.mkdtemp(prefix='kit-home-')
        self.addCleanup(rmtree, home)
        self.env = fixture_env({'USERPROFILE': home, 'HOME': home})
        self.env.pop('PM_KIT_ROLE', None)

    def run_tool(self, mark, *args):
        env = dict(self.env)
        if mark is not None:
            env['PM_KIT_ROLE'] = mark
        return inproc.run_main(_backlog().main, ['-C', self.repo.root] + list(args), env,
                               self.repo.root)

    def ok(self, mark, *args):
        rc, out, err = self.run_tool(mark, *args)
        self.assertEqual(rc, 0, out + err)
        return out + err

    def add(self, rid):
        self.ok(None, 'add', rid, '--summary', 'a thing to do', '--scope', 'tools/%s.py' % rid.lower(),
                *ADD_FLAGS)

    def test_a_coordinator_prices_an_unpriced_record_once_and_over_the_owner_naming_who(self):
        self.add('FOO')
        self.add('BAR')
        self.ok('coordinator', 'set', 'FOO', '--priority', '3', '--priority-by', 'agent')
        out = self.ok(None, 'show', 'FOO')
        self.assertIn('priority: 3\n', out)
        self.assertIn('priority_by: agent\n', out)
        self.ok(None, 'set', 'BAR', '--priority', '2', '--priority-by', 'owner')
        self.ok('coordinator', 'set', 'BAR', '--priority', '4', '--priority-by', 'agent')
        out = self.ok(None, 'show', 'BAR')
        self.assertIn('priority: 4\n', out)
        self.assertIn('priority_by: agent\n', out)

    def usage(self, mark, *args):
        rc, out, err = self.run_tool(mark, *args)
        self.assertEqual(rc, 2, out + err)
        self.assertIn('USAGE: `BAR` is the owner\'s price', out + err)
        self.assertNotIn('REFUSED', out + err)
        return out + err

    def test_a_bare_move_of_the_owners_price_is_usage_naming_the_form_that_passes(self):
        self.add('BAR')
        self.ok(None, 'set', 'BAR', '--priority', '2', '--priority-by', 'owner')
        out = self.usage('coordinator', 'set', 'BAR', '--priority', '4')
        self.assertIn('Instead: give priority_by with the new price: agent for your own price, '
                      "owner for the owner's word (backlog.py --priority-by, kit-records "
                      'priority_by)', out)
        for flags in (('--unset', 'priority'), ('--priority', '-')):
            with self.subTest(flags=flags):
                out = self.usage('coordinator', 'set', 'BAR', *flags)
                self.assertIn('Instead: clear a price with backlog.py --priority - --priority-by -',
                              out)
                self.assertNotIn('give priority_by', out)
        self.assertIn('priority: 2\n', self.ok(None, 'show', 'BAR'))
        # a builder is refused, not told a form it could not take either
        rc, out, err = self.run_tool('worker', 'set', 'BAR', '--priority', '4')
        self.assertEqual(rc, 2, out + err)
        self.assertIn('REFUSED: the backlog action `set-price-owner`', out + err)

    def test_a_coordinator_retires_an_owner_priced_record(self):
        self.add('BAR')
        self.ok(None, 'set', 'BAR', '--priority', '2', '--priority-by', 'owner')
        self.ok('coordinator', 'retire', 'BAR', '--why', 'superseded by a later record')
        self.assertIn('ENDED: BAR is no longer in', self.ok(None, 'show', 'BAR'))

    def test_a_coordinators_clear_of_an_owner_price_drops_its_priority_per(self):
        # `priority_per` is no longer written, so the record is seeded through the library
        with mock.patch.dict(os.environ, self.env, clear=True):
            backend = store_ref.RefBackend(self.repo.root, 'origin', smod.STORE_REF, smod.STORE_REF)
            store = smod.Store(backend, record.Rules())
            backend.publish(store.load(), priced('BAR', priority='2', priority_by='owner',
                                                 priority_per='R-9004'), 'seed\n')
        out = self.ok('coordinator', 'set', 'BAR', '--priority', '-', '--priority-by', '-')
        self.assertIn('priority_per R-9004 dropped: the price was cleared', out)
        out = self.ok(None, 'show', 'BAR')
        self.assertIn('priority: -\n', out)
        self.assertIn('priority_by: -\n', out)
        self.assertNotIn('priority_per', out)

    def test_a_coordinators_move_of_an_owner_price_keeps_its_priority_per(self):
        # only a cleared price drops `priority_per`: a move to another band keeps it
        with mock.patch.dict(os.environ, self.env, clear=True):
            backend = store_ref.RefBackend(self.repo.root, 'origin', smod.STORE_REF, smod.STORE_REF)
            store = smod.Store(backend, record.Rules())
            backend.publish(store.load(), priced('BAR', priority='2', priority_by='owner',
                                                 priority_per='R-9004'), 'seed\n')
        out = self.ok('coordinator', 'set', 'BAR', '--priority', '4', '--priority-by', 'agent')
        self.assertNotIn('dropped', out)
        out = self.ok(None, 'show', 'BAR')
        self.assertIn('priority: 4\n', out)
        self.assertIn('priority_by: agent\n', out)
        self.assertIn('priority_per: R-9004\n', out)


def _backlog():
    return inproc.load_tool('backlog')


if __name__ == '__main__':
    unittest.main()
