"""The `until` key: a hold's end condition (docs/backlog.md "block --until",
kitlib/backlog/conditions.py). The grammar a program reads, the owner rule, the record checks,
`block --until`, the unblock that drops the line, and plan_condition_met, the hub job's write."""
import os
import unittest

from kitlib.backlog import conditions as condmod
from kitlib.backlog import plan as pmod
from kitlib.backlog import record as rmod
from kitlib.backlog.errors import Refusal, Usage

from tests.backlog.ownertree import setUpModule, tearDownModule  # noqa: F401 - the owner's tree
from tests.backlog import test_cli, test_verbs
from tests.backlog.helpers import ADD_FLAGS, StoreCase, messages, parse, rec


class Readers(object):
    """conditions.evaluate's readers, answering from dicts (a missing key: cannot tell)."""

    def __init__(self, todos=None, questions=None, records=None, paths=None, plugins=None,
                 approvals=None):
        self.todos, self.questions = todos or {}, questions or {}
        self.approvals = approvals or {}
        self.records, self.paths, self.plugins = records or {}, paths or {}, plugins or {}
        self.asked = []

    def todo_status(self, tid):
        self.asked.append(('todo', tid))
        return self.todos.get(tid)

    def question_status(self, qid):
        self.asked.append(('question', qid))
        return self.questions.get(qid)

    def approval_status(self, aid):
        self.asked.append(('approval', aid))
        return self.approvals.get(aid)

    def record_closed(self, repo, rid):
        self.asked.append(('record', repo, rid))
        return self.records.get((repo, rid))

    def path_exists(self, path):
        self.asked.append(('path', path))
        return self.paths.get(path)

    def plugin_present(self, folder):
        self.asked.append(('plugin', folder))
        return self.plugins.get(folder)


def met(text, readers):
    return condmod.evaluate(condmod.parse(text), readers)


ABS = os.path.join(os.path.abspath(os.sep), 'builds', 'out.zip')    # absolute, under no machine path folder
VARPATH = '%LOCALAPPDATA%\\pm\\out.zip'  # a path under a variable


class Grammar(unittest.TestCase):

    def test_each_form_parses(self):
        self.assertEqual(condmod.parse('todo:T-12 done'), ('todo', 'T-12', 'done'))
        self.assertEqual(condmod.parse('question:Q-3 answered'), ('question', 'Q-3', 'answered'))
        self.assertEqual(condmod.parse('record:kit:KIT-FOO-BAR closed'),
                         ('record', 'kit:KIT-FOO-BAR', 'closed'))
        self.assertEqual(condmod.parse('path:%s exists' % ABS), ('path', ABS, 'exists'))
        self.assertEqual(condmod.parse('path:%LOCALAPPDATA%\\a b\\c absent'),
                         ('path', '%LOCALAPPDATA%\\a b\\c', 'absent'))
        self.assertEqual(condmod.parse('plugin:92637108e79f absent'),
                         ('plugin', '92637108e79f', 'absent'))
        self.assertEqual(condmod.parse('approval:A-7 decided'), ('approval', 'A-7', 'decided'))
        self.assertEqual(condmod.parse('date:2026-12-11 reached'), ('date', '2026-12-11', 'reached'))

    def test_a_date_is_a_calendar_day(self):
        for text in ('date:2026-02-30 reached', 'date:2026-12-11', 'date:12-11 reached',
                     'date:2026-12-11 passed'):
            self.assertIsNone(condmod.parse(text), text)

    def test_a_date_is_met_on_that_day_or_later(self):
        class Day(object):
            def __init__(self, day):
                self.today = lambda: day
        self.assertIs(met('date:2026-12-11 reached', Day('2026-12-10')), False)
        self.assertIs(met('date:2026-12-11 reached', Day('2026-12-11')), True)
        self.assertIs(met('date:2026-12-11 reached', Day('2027-01-01')), True)
        self.assertIsNone(met('date:2026-12-11 reached', Readers()))   # no day told

    def test_an_approval_takes_only_decided(self):
        self.assertEqual(condmod.parse('approval:A-7 decided'),
                         condmod.Condition('approval', 'A-7', 'decided'))
        for text in ('approval:A-7 approved', 'approval:A-7 done', 'approval:A-x decided',
                     'approval:T-7 decided', 'approval:A-7 decided later'):
            self.assertIsNone(condmod.parse(text), text)

    def test_anything_else_is_free_text(self):
        for text in ('when the client ships', 'todo:T-12 open', 'todo:T-x done', 'todo:T-1  done',
                     'question:Q-3 done', 'record:KIT-FOO closed', 'record:kit:FOO open',
                     'path:relative/out.zip exists', 'path:%s there' % ABS, 'plugin:x present',
                     'plugin:../up absent', 'tool:x done', '', 'todo:T-1 done later'):
            self.assertIsNone(condmod.parse(text), text)

    def test_todo_met_and_not(self):
        r = Readers(todos={'T-1': 'done', 'T-2': 'open'})
        self.assertIs(met('todo:T-1 done', r), True)
        self.assertIs(met('todo:T-2 done', r), False)
        self.assertIsNone(met('todo:T-3 done', r))      # no such to-do: cannot tell

    def test_question_met_on_every_answered_status(self):
        r = Readers(questions={'Q-1': 'answered', 'Q-2': 'filed', 'Q-3': 'logged', 'Q-4': 'done',
                               'Q-5': 'open'})
        for qid in ('Q-1', 'Q-2', 'Q-3', 'Q-4'):
            self.assertIs(met('question:%s answered' % qid, r), True, qid)
        self.assertIs(met('question:Q-5 answered', r), False)
        self.assertIsNone(met('question:Q-6 answered', r))

    def test_approval_met_once_decided_either_way(self):
        # the PM's ruling: a denial ends the hold as an approval does; pending (expired or not)
        # holds, and the stored status is read, so an approval past its window stays decided
        r = Readers(approvals={'A-1': 'approved', 'A-2': 'denied', 'A-3': 'consumed',
                               'A-4': 'pending'})
        for aid in ('A-1', 'A-2', 'A-3'):
            self.assertIs(met('approval:%s decided' % aid, r), True, aid)
        self.assertIs(met('approval:A-4 decided', r), False)
        self.assertIsNone(met('approval:A-5 decided', r))
        self.assertIn(('approval', 'A-1'), r.asked)
        self.assertEqual(condmod.DECIDED, ('approved', 'denied', 'consumed'))

    def test_approval_cannot_be_told_by_readers_without_it(self):
        class Old(object):
            pass
        self.assertIsNone(met('approval:A-1 decided', Old()))

    def test_record_met_and_not(self):
        r = Readers(records={('kit', 'GONE'): True, ('kit', 'HERE'): False})
        self.assertIs(met('record:kit:GONE closed', r), True)
        self.assertIs(met('record:kit:HERE closed', r), False)
        self.assertIsNone(met('record:other:GONE closed', r))
        self.assertIn(('record', 'kit', 'GONE'), r.asked)

    def test_path_met_and_not(self):
        r = Readers(paths={ABS: True})
        self.assertIs(met('path:%s exists' % ABS, r), True)
        self.assertIs(met('path:%s absent' % ABS, r), False)
        r = Readers(paths={ABS: False})
        self.assertIs(met('path:%s exists' % ABS, r), False)
        self.assertIs(met('path:%s absent' % ABS, r), True)
        self.assertIsNone(met('path:%s exists' % ABS, Readers()))

    def test_a_path_variable_is_filled_and_an_unset_one_cannot_tell(self):
        self.assertEqual(condmod.expand('%HOMEX%/a/%B%', {'HOMEX': '/h', 'B': 'b'}), '/h/a/b')
        self.assertIsNone(condmod.expand('%HOMEX%/a', {}))
        self.assertIsNone(condmod.expand('%HOMEX%/a', {'HOMEX': ''}))

    def test_plugin_met_and_not(self):
        r = Readers(plugins={'old': False, 'live': True})
        self.assertIs(met('plugin:old absent', r), True)
        self.assertIs(met('plugin:live absent', r), False)
        self.assertIsNone(met('plugin:unknown absent', r))

    def test_owner_takes_only_an_owner_event(self):
        for text in ('path:%s exists' % ABS, 'record:kit:FOO closed', 'plugin:x absent',
                     'path:not-even-readable'):
            self.assertIn('owner event', condmod.owner_error('owner', text) or '', text)
        for text in ('todo:T-1 done', 'question:Q-1 answered', 'approval:A-1 decided',
                     'free text'):
            self.assertIsNone(condmod.owner_error('owner', text), text)
        self.assertIsNone(condmod.owner_error('live-client', 'path:%s exists' % ABS))
        self.assertIsNone(condmod.owner_error('live-client', 'approval:A-1 decided'))


BLOCKED = dict(state='blocked', blocked_on='live-client')


class Checks(unittest.TestCase):
    """record.validate on the `until` key."""

    def test_a_line_on_a_blocker_is_clean(self):
        self.assertEqual(messages(until='live-client todo:T-1 done', **BLOCKED), [])
        self.assertEqual(messages(until='live-client whenever they ship', **BLOCKED), [])

    def test_a_member_the_record_is_not_blocked_on(self):
        out = messages(until='deliberate todo:T-1 done', **BLOCKED)
        self.assertTrue(any('not blocked on' in m for m in out), out)

    def test_one_line_per_member(self):
        out = messages(until=['live-client todo:T-1 done', 'live-client todo:T-2 done'],
                       **BLOCKED)
        self.assertTrue(any('one line per member' in m for m in out), out)

    def test_the_owner_holds_a_line_per_ask_but_not_the_same_one_twice(self):
        asks = ['owner question:Q-101 answered', 'owner question:Q-102 answered']
        self.assertEqual(messages(until=asks, **test_verbs.OWNER_BLOCKED), [])
        out = messages(until=asks[:1] * 2, **test_verbs.OWNER_BLOCKED)
        self.assertTrue(any('is there twice' in m for m in out), out)

    def test_the_shape(self):
        for value in ('live-client', '- todo:T-1 done', 'nobody todo:T-1 done'):
            self.assertNotEqual(messages(until=value, **BLOCKED), [], value)

    def test_owner_on_a_non_owner_event(self):
        out = messages(until='owner path:%s exists' % ABS, **test_verbs.OWNER_BLOCKED)
        self.assertTrue(any('owner event' in m for m in out), out)


class RoundTrip(unittest.TestCase):

    def test_an_older_record_without_until_is_written_back_unchanged(self):
        for kw in ({}, BLOCKED, dict(test_verbs.OWNER_BLOCKED, body='Notes.\n\nMore notes.')):
            r = parse(**kw)
            self.assertEqual(pmod._text(r.pairs(), r.body), rmod.render(r.pairs(), r.body), kw)
            self.assertEqual(rmod.parse('backlog/FOO.md', pmod._text(r.pairs(), r.body),
                                        stem='FOO').pairs(), r.pairs(), kw)

    def test_a_line_on_a_blocker_is_kept_and_a_dangling_one_dropped(self):
        kw = dict(BLOCKED, until='live-client todo:T-1 done')
        r = parse(**kw)
        self.assertEqual(pmod._text(r.pairs(), r.body), rmod.render(r.pairs(), r.body))
        r = parse(state='open', blocked_on='-', until='live-client todo:T-1 done')
        bare = parse(state='open', blocked_on='-')
        self.assertEqual(pmod._text(r.pairs(), r.body), rmod.render(bare.pairs(), bare.body))


class BlockUntil(StoreCase):
    remote = False

    def test_block_writes_the_line(self):
        self.seed(rec('FOO'))
        change = self.verb('block', 'FOO', ['live-client'], until='  todo:T-4   done ')
        r = self.get('FOO')
        self.assertEqual((r.get('state'), r.all('until')), ('blocked', ['live-client todo:T-4 done']))
        self.assertIn('  until: live-client todo:T-4 done', change.lines)

    def refused(self, *args, **kw):
        """The Usage text of a write that must write nothing."""
        tip = self.remote_tip()
        with self.assertRaises(Usage) as ctx:
            self.verb(*args, **kw)
        self.assertEqual(self.remote_tip(), tip)
        return str(ctx.exception)

    def test_every_hold_names_an_end_the_kit_checks(self):
        # a hold nothing ends was left for the owner to lift by hand: each refusal says the forms
        self.seed(rec('FOO'))
        for members, until, says in (
                (['deliberate'], None, 'retired member'),
                (['upstream:client'], 'todo:T-1 done', 'retired member'),
                (['unmapped'], None, 'retired member'),
                (['live-client'], None, 'needs `--until`'),
                (['condition'], None, 'needs `--until`'),
                (['owner'], None, 'needs `--until`'),
                (['condition'], 'when the client ships', 'free text')):
            got = self.refused('block', 'FOO', members, reason='waits on the client build',
                               until=until)
            self.assertIn(says, got, (members, until))
            self.assertIn('Instead: `block FOO --on item:<ID>`', got)
            self.assertIn('date:YYYY-MM-DD reached', got)

    def test_a_day_ends_a_hold(self):
        self.seed(rec('FOO'))
        self.verb('block', 'FOO', ['condition'], until='date:2026-12-11 reached')
        self.assertEqual(self.get('FOO').all('until'), ['condition date:2026-12-11 reached'])

    def test_a_reblock_keeps_a_held_end_and_refuses_a_hold_with_none(self):
        self.seed(rec('FOO'), rec('OLD', state='blocked', blocked_on='live-client'))
        self.verb('block', 'FOO', ['live-client'], until='question:Q-5 answered')
        self.verb('block', 'FOO', ['live-client'])      # already held there: its line stays
        self.assertEqual(self.get('FOO').all('until'), ['live-client question:Q-5 answered'])
        self.assertIn('names no end the kit checks', self.refused('block', 'OLD', ['live-client']))

    def test_a_set_adds_no_hold_but_an_item(self):
        # `set` writes no `until`, so a hold it added would have no end
        self.seed(rec('FOO'), rec('BAR', state='blocked', blocked_on='live-client',
                                  until='live-client todo:T-1 done'))
        got = self.refused('set', 'FOO', [('state', ['blocked']), ('blocked_on', ['live-client'])])
        self.assertIn('Instead: `block FOO --on live-client --until "<condition>"`', got)
        self.assertIn('retired member', self.refused(
            'set', 'BAR', [('blocked_on', ['live-client', 'deliberate'])]))
        self.verb('set', 'BAR', [('blocked_on', ['live-client', 'item:FOO'])])  # already held
        self.assertEqual(self.get('BAR').all('until'), ['live-client todo:T-1 done'])

    def test_a_park_names_its_question(self):
        self.seed(rec('FOO'))
        self.assertIn('needs `--q Q-nnn`', self.refused('set_status', 'FOO', 'parked', None))

    def test_a_reblock_replaces_that_members_line_only(self):
        self.seed(rec('FOO'), rec('BAR'))
        self.verb('block', 'FOO', ['live-client'], until='todo:T-1 done')
        self.verb('block', 'FOO', ['item:BAR'], until='record:kit:BAR closed')
        self.verb('block', 'FOO', ['live-client'], until='todo:T-2 done')
        self.assertEqual(self.get('FOO').all('until'),
                         ['item:BAR record:kit:BAR closed', 'live-client todo:T-2 done'])

    def test_refusals_write_nothing(self):
        self.seed(rec('FOO'), rec('BAR', **test_verbs.OWNER_BLOCKED))
        tip = self.remote_tip()
        cases = [('FOO', ['live-client', 'condition'], 'todo:T-1 done', 'exactly one'),
                 ('FOO', ['live-client'], '   ', 'needs the condition'),
                 ('BAR', ['owner'], 'path:%s exists' % VARPATH, 'owner event'),
                 ('BAR', ['owner'], 'record:kit:FOO closed', 'owner event'),
                 ('BAR', ['owner'], 'plugin:x absent', 'owner event'),
                 ('BAR', ['owner'], 'path:nowhere', 'owner event')]
        for rid, members, until, says in cases:
            with self.assertRaises(Usage) as ctx:
                self.verb('block', rid, members, until=until)
            self.assertIn(says, str(ctx.exception), until)
        for drive in test_verbs.MachinePaths.DRIVES:
            with self.assertRaises(Usage) as ctx:
                self.verb('block', 'FOO', ['live-client'], until='path:%sx\\y exists' % drive)
            self.assertIn('machine path', str(ctx.exception))
        self.assertEqual(self.remote_tip(), tip)

    def test_owner_takes_a_question(self):
        self.seed(rec('FOO'))
        self.verb('block', 'FOO', ['owner'], owner_ask='Q-109: which one?',
                  until='question:Q-109 answered', role_checked=True)
        self.assertEqual(self.get('FOO').all('until'), ['owner question:Q-109 answered'])

    def test_owner_takes_an_approval(self):
        self.seed(rec('FOO'))
        self.verb('block', 'FOO', ['owner'], owner_ask='is A-104 approved?',
                  until='approval:A-104 decided', role_checked=True)
        self.assertEqual(self.get('FOO').all('until'), ['owner approval:A-104 decided'])
        # an owner event, not free text: the unblock-conditions job reads it
        self.assertEqual(condmod.kind_of('approval:A-4 decided'), 'approval')

    def test_an_owner_until_is_added_beside_the_owners_others(self):
        self.seed(rec('FOO'))
        for q in ('Q-101', 'Q-102', 'Q-101'):       # the same ask again is written once
            self.verb('block', 'FOO', ['owner'], owner_ask='which one? %s' % q,
                      until='question:%s answered' % q, role_checked=True)
        self.assertEqual(self.get('FOO').all('until'),
                         ['owner question:Q-101 answered', 'owner question:Q-102 answered'])

    def test_an_owner_until_with_no_role_check_is_refused(self):
        # the unblock-owner row (policy.sort): the role check decides it, not a library caller;
        # an owner-event form is a lead's (policy.lead_until), so only another one is that row
        self.seed(rec('FOO', **test_verbs.OWNER_BLOCKED))
        tip = self.remote_tip()
        with self.assertRaises(Refusal) as ctx:
            self.verb('block', 'FOO', ['owner'], until='todo:T-1 started')
        self.assertIn('unblock-owner', str(ctx.exception))
        self.assertEqual((self.remote_tip(), self.get('FOO').all('until')), (tip, []))
        self.verb('block', 'FOO', ['live-client'], until='todo:T-1 done')   # not the owner's

    def test_a_newly_blocked_member_drops_a_stale_line_it_did_not_give(self):
        # an older plugin's unblock left `until: live-client ...` behind; a re-block on that
        # member must not bring it back to life: it names its own end
        self.seed(rec('FOO', state='blocked', blocked_on='item:BAR',
                      until=['item:BAR todo:T-2 done', 'live-client todo:T-1 done']),
                  rec('BAR'))
        self.assertIn('needs `--until`', self.refused('block', 'FOO', ['live-client']))
        self.verb('block', 'FOO', ['live-client'], until='todo:T-3 done')
        r = self.get('FOO')
        self.assertEqual((r.all('blocked_on'), r.all('until')),
                         (['item:BAR', 'live-client'],
                          ['item:BAR todo:T-2 done', 'live-client todo:T-3 done']))
        self.verb('block', 'FOO', ['item:BAR'])             # already blocked on: its line stays
        self.assertEqual(self.get('FOO').all('until'),
                         ['item:BAR todo:T-2 done', 'live-client todo:T-3 done'])

    def test_unblock_drops_that_members_line(self):
        self.seed(rec('FOO'), rec('BAR'))
        self.verb('block', 'FOO', ['live-client'], until='todo:T-1 done')
        self.verb('block', 'FOO', ['item:BAR'], until='record:kit:BAR closed')
        self.verb('unblock', 'FOO', 'live-client', 'the client shipped its build')
        r = self.get('FOO')
        self.assertEqual((r.all('blocked_on'), r.all('until')),
                         (['item:BAR'], ['item:BAR record:kit:BAR closed']))
        self.verb('unblock', 'FOO')
        r = self.get('FOO')
        self.assertEqual((r.get('state'), r.all('until')), ('open', []))


def commits(case):
    from kitlib.backlog import store as smod
    return int(case.repo.git('rev-list', '--count', smod.STORE_REF))


class ConditionMet(StoreCase):
    remote = False

    def test_one_write_then_nothing(self):
        self.seed(rec('FOO', state='blocked', blocked_on='live-client',
                      until='live-client todo:T-1 done'))
        before = commits(self)
        change = self.verb('condition_met', 'FOO', 'live-client', 'todo:T-1 done')
        self.assertEqual(change.subject,
                         'backlog: unblock FOO from live-client: condition met: todo:T-1 done')
        self.assertEqual(commits(self), before + 1)
        r = self.get('FOO')
        self.assertEqual((r.get('state'), r.all('blocked_on'), r.all('until')),
                         ('open', ['-'], []))
        again = self.verb('condition_met', 'FOO', 'live-client', 'todo:T-1 done')
        self.assertEqual(again.writes, {})
        self.assertEqual(commits(self), before + 1)

    def test_only_the_member_named_is_cleared(self):
        self.seed(rec('FOO', state='blocked', blocked_on=['live-client', 'item:BAR'],
                      until=['live-client todo:T-1 done', 'item:BAR todo:T-2 done']), rec('BAR'))
        self.verb('condition_met', 'FOO', 'live-client', 'todo:T-1 done')
        r = self.get('FOO')
        self.assertEqual((r.get('state'), r.all('blocked_on'), r.all('until')),
                         ('blocked', ['item:BAR'], ['item:BAR todo:T-2 done']))

    def test_a_condition_the_record_no_longer_holds_writes_nothing(self):
        self.seed(rec('FOO', state='blocked', blocked_on='live-client',
                      until='live-client todo:T-1 done'),
                  rec('BAR', state='blocked', blocked_on='deliberate'))
        before = commits(self)
        for rid, member, cond in (('FOO', 'live-client', 'todo:T-2 done'),
                                  ('FOO', 'deliberate', 'todo:T-1 done'),
                                  ('BAR', 'deliberate', 'todo:T-1 done')):
            self.assertEqual(self.verb('condition_met', rid, member, cond).writes, {})
        self.assertEqual(commits(self), before)
        self.assertEqual(self.get('FOO').all('blocked_on'), ['live-client'])

    def test_free_text_and_owner_on_a_non_owner_event_are_refused(self):
        self.seed(rec('FOO', state='blocked', blocked_on='live-client',
                      until='live-client when they ship'),
                  rec('BAR', until='owner path:%s exists' % ABS, **test_verbs.OWNER_BLOCKED))
        before = commits(self)
        with self.assertRaises(Refusal):
            self.verb('condition_met', 'FOO', 'live-client', 'when they ship')
        with self.assertRaises(Refusal):
            self.verb('condition_met', 'BAR', 'owner', 'path:%s exists' % ABS)
        self.assertEqual(commits(self), before)
        self.assertEqual(self.get('BAR').all('blocked_on'), ['owner'])

    def test_owner_clears_on_a_question(self):
        self.seed(rec('FOO', until='owner question:Q-2 answered', **test_verbs.OWNER_BLOCKED))
        change = self.verb('condition_met', 'FOO', 'owner', 'question:Q-2 answered')
        self.assertIsNone(change.ruling)
        r = self.get('FOO')
        self.assertEqual((r.get('state'), r.get('owner_ask'), r.all('until')), ('open', None, []))

    def test_owner_clears_on_an_approval_decided(self):
        self.seed(rec('FOO', until=['owner approval:A-2 decided', 'owner todo:T-3 done'],
                      **test_verbs.OWNER_BLOCKED))
        change = self.verb('condition_met', 'FOO', 'owner', 'approval:A-2 decided')
        self.assertIs(change.cleared, False)
        self.assertEqual(self.get('FOO').all('until'), ['owner todo:T-3 done'])
        self.verb('condition_met', 'FOO', 'owner', 'todo:T-3 done')
        self.assertEqual(self.get('FOO').get('state'), 'open')

    def test_one_owner_line_of_several_drops_only_that_line(self):
        self.seed(rec('FOO', until=['owner question:Q-101 answered',
                                    'owner question:Q-102 answered'], **test_verbs.OWNER_BLOCKED))
        body = self.get('FOO').body
        change = self.verb('condition_met', 'FOO', 'owner', 'question:Q-101 answered')
        self.assertIs(change.cleared, False)
        self.assertIn('still held on owner: 1 more', change.subject)
        r = self.get('FOO')
        self.assertEqual((r.get('state'), r.all('until'), r.body),
                         ('blocked', ['owner question:Q-102 answered'], body))
        change = self.verb('condition_met', 'FOO', 'owner', 'question:Q-102 answered')
        self.assertIs(change.cleared, True)
        self.assertEqual((self.get('FOO').get('state'), self.get('FOO').all('until')),
                         ('open', []))

    def test_dropping_one_owner_line_of_several_needs_the_role_check(self):
        self.seed(rec('FOO', until=['owner question:Q-101 answered',
                                    'owner question:Q-102 answered'], **test_verbs.OWNER_BLOCKED))
        with self.assertRaises(Refusal):
            self.verb('drop_until', 'FOO', 'owner', 'question:Q-101 answered', 'ask withdrawn')
        self.assertEqual(len(self.get('FOO').all('until')), 2)


class UntilCli(unittest.TestCase):
    setUp = test_cli.Cli.setUp
    run_tool = test_cli.Cli.run_tool
    ok = test_cli.Cli.ok

    def test_block_until_and_its_refusal(self):
        self.ok('add', 'FOO', '--summary', 'a thing to hold for now', '--scope', 'a/foo.py',
                *ADD_FLAGS)
        out = self.ok('block', 'FOO', '--on', 'live-client', '--until', 'todo:T-3 done')
        self.assertIn('until: live-client todo:T-3 done', out)
        self.assertIn('until: live-client todo:T-3 done', self.ok('show', 'FOO'))
        rc, out = self.run_tool('block', 'FOO', '--on', 'owner', '--owner-ask', 'which one, Q-123?',
                                '--until', 'plugin:abc absent')
        self.assertNotEqual(rc, 0, out)
        self.assertIn('owner event', out)


class ReleasableDate(unittest.TestCase):
    """`next`'s releasable holds read a `date:` end against the day it is given."""

    def test_a_due_day_is_released_and_an_untold_day_is_not(self):
        r = parse(id='FOO', state='blocked', blocked_on='condition',
                  until='condition date:2026-12-11 reached')
        none = lambda _i: None      # noqa: E731
        self.assertEqual(condmod.releasable(r, none, none, today='2026-12-10'), [])
        self.assertEqual(condmod.releasable(r, none, none, today=None), [])
        self.assertEqual(condmod.releasable(r, none, none, today='2026-12-11'),
                         [('condition', 'condition until date:2026-12-11 reached',
                           'date:2026-12-11 reached')])


FROM = '2026-12-01'         # legacy_from in these tests: a hold's clock starts no earlier


def legacy(today, since='2026-12-01', status=None, bound=(), cites=(), **kw):
    """conditions.legacy_end on one record (`kw` its fields), its holds set on `since`."""
    r = parse(id='FOO', **kw)
    return condmod.legacy_end(r, today, lambda _m: (since, 'kit-a1'),
                              status or (lambda _i: None), bound=bound, cites=cites,
                              legacy_from=FROM)


class LegacyEnd(unittest.TestCase):
    """The hub's end for a hold an older plugin wrote with none (conditions.legacy_end)."""

    def test_a_hold_set_eight_days_back_is_due_and_six_waits(self):
        held = dict(state='blocked', blocked_on='deliberate')
        self.assertEqual(legacy('2026-12-16', since='2026-12-08', **held),
                         ([], [('deliberate', '2026-12-08', 'kit-a1')], []))
        self.assertEqual(legacy('2026-12-16', since='2026-12-10', **held),
                         ([], [], [('deliberate', '2026-12-17')]))

    def test_an_old_hold_waits_from_the_landing_day(self):
        # set 30 days back, the rule landed 3 days back: no hold lapses on the day it lands
        got = legacy('2026-12-04', since='2026-11-04', state='blocked', blocked_on='deliberate')
        self.assertEqual(got, ([], [], [('deliberate', '2026-12-08')]))

    def test_a_hold_with_an_end_is_not_judged(self):
        self.assertEqual(legacy('2027-01-01', state='blocked', blocked_on=['item:BAR', 'condition'],
                                until='condition date:2099-01-01 reached'), ([], [], []))
        self.assertEqual(legacy('2027-01-01', state='parked', q='Q-101', parked_at='2026-01-01'),
                         ([], [], []))

    def test_free_text_and_an_unended_member_lapse(self):
        got = legacy('2027-01-01', state='blocked', blocked_on=['live-client', 'upstream:x'],
                     until='live-client once present')
        self.assertEqual([m for m, _s, _w in got.lapses], ['live-client', 'upstream:x'])

    def test_a_park_with_no_question_lapses_from_its_day(self):
        got = legacy('2026-12-18', state='parked', parked_at='2026-12-12')
        self.assertEqual(got, ([], [], [(condmod.PARKED, '2026-12-19')]))
        got = legacy('2026-12-19', state='parked', parked_at='2026-12-12')
        self.assertEqual(got.lapses, [(condmod.PARKED, '2026-12-12', None)])

    def test_an_owner_hold_binds_every_open_ask_and_never_lapses_while_one_is_open(self):
        status = {'Q-101': condmod.OPEN, 'T-7': condmod.OPEN, 'A-3': condmod.ENDED}.get
        got = legacy('2027-01-01', status=status, cites=['Q-101', 'A-3'], bound=['T-7', 'Q-101'],
                     state='blocked', blocked_on='owner')
        self.assertEqual(got, (['question:Q-101 answered', 'todo:T-7 done'], [], []))

    def test_an_owner_hold_whose_asks_ended_or_went_lapses(self):
        status = {'Q-101': condmod.ENDED, 'Q-102': condmod.ABSENT}.get
        got = legacy('2027-01-01', status=status, cites=['Q-101', 'Q-102'], state='blocked',
                     blocked_on='owner')
        self.assertEqual(got, ([], [('owner', '2026-12-01', 'kit-a1')], []))

    def test_an_owner_hold_waits_while_the_hub_cannot_be_read(self):
        got = legacy('2027-01-01', cites=['Q-101'], state='blocked', blocked_on='owner')
        self.assertEqual(got, ([], [], [('owner', None)]))

    def test_an_owner_hold_on_an_owner_event_is_not_judged(self):
        got = legacy('2027-01-01', state='blocked', blocked_on='owner',
                     until='owner question:Q-101 answered')
        self.assertEqual(got, ([], [], []))


if __name__ == '__main__':
    unittest.main()
