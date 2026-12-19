"""kitlib.hubjobs.unblock_conditions: the hub job that clears a hold whose `until` condition is met,
run end to end against a ref store on a temporary repository with a bare remote, a temporary hub
store folder and a flag file under a variable (docs/hub-push.md "Timed jobs")."""
import datetime
import json
import os
import tempfile
import threading
import unittest
from unittest import mock

from kitlib.backlog import conditions as condmod
from kitlib.backlog import plan as pmod
from kitlib.backlog import record as rmod
from kitlib.backlog import store as smod
from kitlib.backlog import store_ref
from kitlib.hubjobs import unblock_conditions as U
from kitlib import hubvalidate
from kitlib import platform as kplatform
from kitlib.hubsite import jobs, recordwrite
from kitlib.ownerfiles import approvals
from kitlib.launcher.settings import LaunchError
from tests.backlog.helpers import kit_json_ref, rec
from tests.gitfixture import TempRepo, fixture_env, rmtree

VAR = 'KIT_UNBLOCK_TEST_DIR'
FLAG = 'path:%%%s%%/flag exists' % VAR
# An invented question id: the question form takes only `Q-<digits>`, so it is built here rather
# than written out, which the owner-text scrub (tests/scrub) would read as a real record id.
QID = 'Q' + '-4'
OWNER = dict(state='blocked', blocked_on='owner', owner_ask='which build should ship?')
# The job's clock in these tests (Readers today): a `date:` condition and the legacy step read it,
# so a pass decides the same on any day the suite runs. A hold seeded here, with no block
# commit, lapses LAPSE_DAYS after conditions.LEGACY_FROM.
TODAY = '2026-12-08'
LAPSES = condmod.lapse_day(None)


class Ctx(object):
    def __init__(self):
        self.stop = threading.Event()
        self.events = []

    def event(self, word, detail=None):
        self.events.append((word, detail))


class Settings(object):
    """launcher Settings' repos and repo_path."""

    def __init__(self, repos):
        self.repos = repos

    def repo_path(self, name):
        if name in self.repos:
            return self.repos[name]
        raise LaunchError('repo %r is not in launcher.repos' % name)


class Case(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='kit-unblock-')
        self.addCleanup(rmtree, self.tmp)
        home = os.path.join(self.tmp, 'home')
        self.flags = os.path.join(self.tmp, 'flags')
        self.hub = os.path.join(self.tmp, 'hub')
        self.plugins = os.path.join(self.tmp, 'plugins')
        for d in (home, self.flags, os.path.join(self.hub, 'todos'),
                  os.path.join(self.hub, 'questions'), self.plugins):
            os.makedirs(d)
        env = mock.patch.dict(os.environ, fixture_env({'USERPROFILE': home, 'HOME': home,
                                                       VAR: self.flags}), clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.repo = TempRepo(bare_remote=True)
        self.addCleanup(self.repo.cleanup)
        kit_json_ref(self.repo)
        self.writes = []

    def seed(self, *records, root=None):
        """Publish records as they are, past every plan (into `root`'s store, the case's repo by
        default)."""
        writes = {}
        for r in records:
            writes.update(r)
        backend = store_ref.RefBackend(root or self.repo.root, 'origin', smod.STORE_REF,
                                       smod.STORE_REF)
        backend.publish(smod.Store(backend, rmod.Rules()).load(), writes, 'seed\n')

    def doc(self, coll, doc_id, status):
        with open(os.path.join(self.hub, coll, doc_id + '.json'), 'w', encoding='utf-8') as f:
            json.dump({'id': doc_id, 'status': status}, f)

    def flag(self):
        open(os.path.join(self.flags, 'flag'), 'w').close()

    def write(self, root, rid, member, cond, gone=None):
        self.writes.append((rid, member, cond) + ((gone,) if gone else ()))
        return recordwrite.condition_met(root, rid, member, cond, gone)

    def counters(self, **top):
        """The hub store's `_meta.json` id counters ({'Q': n, ...}): ids up to them were given."""
        with open(os.path.join(self.hub, '_meta.json'), 'w', encoding='utf-8') as f:
            json.dump({'revision': 1, 'counters': top}, f)

    def job(self, closed=None, today=TODAY):
        return U.UnblockJob(lambda: ([('kit', self.repo.root)], []),
                            lambda: U.Readers(self.hub, self.plugins,
                                              closed or (lambda repo, rid: None), today=today),
                            write=self.write)

    def get(self, rid, root=None):
        backend = store_ref.RefBackend(root or self.repo.root, 'origin', smod.STORE_REF,
                                       smod.STORE_REF)
        return smod.Store(backend, rmod.Rules()).load().get(rid)

    def log(self):
        return self.repo.git('log', '--format=%B%x00', smod.STORE_REF).split('\x00')

    def tip(self):
        return self.repo.git('rev-parse', smod.STORE_REF).strip()


class Pass(Case):

    def setUp(self):
        Case.setUp(self)
        self.seed(rec('FOO', state='blocked', blocked_on='live-client',
                      until='live-client todo:T-1 done'),
                  rec('QUX', state='blocked', blocked_on=['live-client', 'item:FOO'],
                      until=['live-client ' + FLAG, 'item:FOO todo:T-2 done']),
                  rec('OWN', until='owner ' + FLAG, **OWNER),
                  rec('ASK', until='owner question:%s answered' % QID, **OWNER),
                  rec('TXT', state='blocked', blocked_on='live-client',
                      until='live-client todo:T-1 done when the build is out'),
                  rec('UNK', state='blocked', blocked_on='live-client',
                      until='live-client todo:T-9 done'),
                  rec('OFF', state='blocked', blocked_on='deliberate',
                      until='live-client todo:T-1 done'))
        self.doc('todos', 'T-1', 'done')
        self.doc('todos', 'T-2', 'open')
        self.doc('questions', QID, 'open')
        self.flag()

    def test_a_met_condition_is_one_commit_and_one_push_and_a_rerun_does_nothing(self):
        before = self.tip()
        ctx = Ctx()
        note = self.job()(ctx)
        # OFF, OWN and TXT hold with no end the kit checks: the legacy step names their day
        self.assertEqual(note, 'unblocked kit:FOO, kit:QUX; legacy holds lapse %s: kit:OFF, '
                               'kit:OWN, kit:TXT' % LAPSES)
        self.assertEqual(sorted(ctx.events), [(U.EVENT, 'kit:FOO'), (U.EVENT, 'kit:QUX')])
        new = self.repo.git('rev-list', '%s..%s' % (before, smod.STORE_REF)).split()
        self.assertEqual(len(new), 2, 'one commit per cleared hold')
        for body in self.log()[:2]:
            self.assertIn('Session: hub-condition', body)
            self.assertIn('condition met: ', body)
        self.assertEqual(self.get('FOO').get('state'), 'open')
        self.assertEqual(sorted(self.writes),
                         [('FOO', 'live-client', 'todo:T-1 done'), ('QUX', 'live-client', FLAG)])
        tip, again = self.tip(), Ctx()
        out = self.job()(again)
        self.assertIsInstance(out, jobs.Skip)
        self.assertEqual((self.tip(), again.events), (tip, []))

    def test_only_the_member_whose_condition_is_met_is_cleared(self):
        self.job()(Ctx())
        r = self.get('QUX')
        self.assertEqual((r.get('state'), r.all('blocked_on'), r.all('until')),
                         ('blocked', ['item:FOO'], ['item:FOO todo:T-2 done']))

    def test_what_is_never_acted_on(self):
        self.job()(Ctx())
        for rid, member in (('OWN', 'owner'), ('ASK', 'owner'), ('TXT', 'live-client'),
                            ('UNK', 'live-client'), ('OFF', 'deliberate')):
            r = self.get(rid)
            self.assertEqual((r.get('state'), r.all('blocked_on')), ('blocked', [member]), rid)
        self.assertNotIn('OWN', [w[0] for w in self.writes], 'owner + path: skipped, met or not')

    def test_a_hold_cleared_after_the_read_is_no_write_and_no_push(self):
        stale = U.open_snapshot(self.repo.root)
        recordwrite.unblock(self.repo.root, 'FOO')
        recordwrite.unblock(self.repo.root, 'QUX', on='live-client',
                            reason='the flag came early, cleared by hand')
        tip, ctx = self.tip(), Ctx()
        job = U.UnblockJob(lambda: ([('kit', self.repo.root)], []),
                           lambda: U.Readers(self.hub, self.plugins, lambda repo, rid: None, today=TODAY),
                           write=self.write, snapshot=lambda root: stale)
        out = job(ctx)
        self.assertEqual(sorted(w[0] for w in self.writes), ['FOO', 'QUX'], 'both were tried')
        self.assertIsInstance(out, jobs.Skip)
        self.assertEqual((self.tip(), ctx.events), (tip, []))

    def test_an_owner_question_answered_clears_the_owner(self):
        self.doc('questions', QID, 'filed')
        ctx = Ctx()
        self.job()(ctx)
        self.assertIn((U.EVENT, 'kit:ASK'), ctx.events)
        r = self.get('ASK')
        self.assertEqual((r.get('state'), r.get('owner_ask'), r.all('until')), ('open', None, []))


class SeveralAsks(Case):
    """An `owner` hold with a line per ask (the hub parks a record on each question bound to
    it): one met drops only its line, with no push; the last met clears the hold."""

    def setUp(self):
        Case.setUp(self)
        self.other = 'Q' + '-5'
        self.seed(rec('ASK', until=['owner question:%s answered' % QID,
                                    'owner question:%s answered' % self.other], **OWNER))
        self.doc('questions', QID, 'filed')
        self.doc('questions', self.other, 'open')

    def test_one_line_met_of_two_drops_it_and_pushes_nothing(self):
        ctx = Ctx()
        note = self.job()(ctx)
        self.assertEqual((note, ctx.events), ('line met, still held: kit:ASK', []))
        r = self.get('ASK')
        self.assertEqual((r.get('state'), r.all('until')),
                         ('blocked', ['owner question:%s answered' % self.other]))
        self.doc('questions', self.other, 'answered')
        self.job()(ctx)
        self.assertEqual(ctx.events, [(U.EVENT, 'kit:ASK')])
        self.assertEqual(self.get('ASK').get('state'), 'open')


def aid(n):
    """An invented approval id, built as QID is (tests/scrub)."""
    return 'A' + '-%d' % n


class Approvals(Case):
    """An `owner` line `approval:A-n decided` (the hub parks a record on a file approval bound
    to it): approved or denied ends it (conditions.DECIDED); pending holds; one expired
    undecided ends it too, as an ask gone (U.ASK_EXPIRED)."""

    def setUp(self):
        Case.setUp(self)
        os.makedirs(os.path.join(self.hub, 'approvals'))
        now = datetime.datetime.now(datetime.timezone.utc)
        old = now - datetime.timedelta(seconds=approvals.PENDING_TTL_S + 60)
        self.seed(*[rec(rid, until='owner approval:%s decided' % aid(n), **OWNER)
                    for rid, n in (('APR', 3), ('DEN', 4), ('EXP', 5), ('PEN', 6))])
        self.approval(aid(3), now, status='approved', decision='approve',
                      decided_at=now.isoformat())
        self.approval(aid(4), now, status='denied', decision='deny', decided_at=now.isoformat())
        self.approval(aid(5), old)
        self.approval(aid(6), now)

    def approval(self, doc_id, created, **fields):
        d = approvals.new_doc('https://github.com/o/r', 'a draft', 'a' * 40,
                              [{'path': 'x.md', 'base_blob': None, 'content': 'x\n'}], created)
        d.update(fields, id=doc_id)
        with open(os.path.join(self.hub, 'approvals', doc_id + '.json'), 'w',
                  encoding='utf-8') as f:
            json.dump(d, f)

    def test_decided_either_way_or_expired_undecided_clears_and_pending_holds(self):
        ctx, job = Ctx(), self.job()
        job(ctx)
        self.assertEqual(sorted(ctx.events), [(U.EVENT, 'kit:APR'), (U.EVENT, 'kit:DEN'),
                                              (U.EVENT, 'kit:EXP')])
        for rid in ('APR', 'DEN', 'EXP'):
            r = self.get(rid)
            self.assertEqual((r.get('state'), r.all('until')), ('open', []), rid)
        self.assertIn('backlog: unblock EXP from owner: %s: approval:%s decided'
                      % (U.ASK_EXPIRED, aid(5)), self.log()[0] + self.log()[1] + self.log()[2])
        r = self.get('PEN')
        self.assertEqual((r.get('state'), r.all('until')),
                         ('blocked', ['owner approval:%s decided' % aid(6)]))
        again = Ctx()
        job(again)
        self.assertEqual(again.events, [], 'a rerun writes and pushes nothing')

    def test_an_approval_line_on_another_member_ends_and_expires_the_same_way(self):
        self.seed(rec('LIV', state='blocked', blocked_on='live-client',
                      until='live-client approval:%s decided' % aid(4)),
                  rec('LXP', state='blocked', blocked_on='live-client',
                      until='live-client approval:%s decided' % aid(5)))
        self.assertIsNone(condmod.owner_error('live-client', 'approval:%s decided' % aid(4)))
        ctx = Ctx()
        self.job()(ctx)
        self.assertIn((U.EVENT, 'kit:LIV'), ctx.events)
        self.assertIn((U.EVENT, 'kit:LXP'), ctx.events)
        self.assertEqual([self.get(rid).get('state') for rid in ('LIV', 'LXP')], ['open', 'open'])

    def test_decided_is_the_approvals_decided_statuses(self):
        # kitlib.backlog may not import the hub, so its copy is pinned here
        self.assertEqual(sorted(condmod.DECIDED),
                         sorted((approvals.APPROVED, approvals.DENIED, approvals.CONSUMED)))
        self.assertTrue(set(condmod.DECIDED) < set(hubvalidate.STATUSES['approvals']))
        self.assertEqual(set(hubvalidate.STATUSES['approvals']) - set(condmod.DECIDED),
                         {approvals.PENDING, approvals.EXPIRED})

    def test_the_readers(self):
        r = U.Readers(self.hub, self.plugins, None)
        self.assertEqual([r.approval_status(aid(n)) for n in (3, 4, 5, 9)],
                         ['approved', 'denied', 'pending', None])
        self.assertEqual([r.approval_expired(aid(n)) for n in (3, 4, 5, 6, 9)],
                         [False, False, True, False, False])
        later = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(
            seconds=approvals.PENDING_TTL_S + 60)
        self.assertIs(r.approval_expired(aid(6), now=later), True)
        self.assertIsNone(U.Readers(None, self.plugins, None).approval_status(aid(3)))


class Legacy(Case):
    """The legacy step (conditions.legacy_end) through the real hub writes (recordwrite.bind and
    lapse) under Session: hub-condition, with no role in the environment."""

    def setUp(self):
        Case.setUp(self)
        # a hold's citations read hub ids of three digits or more (record.CITE_RE)
        self.qid = 'Q' + '-400'
        self.seed(rec('OWNQ', state='blocked', blocked_on='owner',
                      owner_ask='%s: which build should ship?' % self.qid),
                  rec('DEL', state='blocked', blocked_on='deliberate',
                      body='Blocked on deliberate (2026-11-01): until the rework'),
                  rec('DAY', state='blocked', blocked_on='condition',
                      until='condition date:2026-12-01 reached'))
        self.doc('questions', self.qid, 'open')

    def test_an_owner_hold_is_bound_to_its_open_ask_and_ends_when_it_is_answered(self):
        self.assertNotIn('PM_KIT_ROLE', os.environ)
        ctx = Ctx()
        note = self.job()(ctx)
        self.assertEqual(note, 'unblocked kit:DAY; bound kit:OWNQ (question:%s answered); '
                               'legacy holds lapse %s: kit:DEL' % (self.qid, LAPSES))
        r = self.get('OWNQ')
        self.assertEqual((r.get('state'), r.all('until')),
                         ('blocked', ['owner question:%s answered' % self.qid]))
        self.assertIn('Session: hub-condition', self.log()[0])
        self.assertEqual(self.get('DAY').get('state'), 'open')      # its day came
        tip, again = self.tip(), Ctx()
        out = self.job()(again)                                     # bound once: no write
        self.assertIsInstance(out, jobs.Skip)
        self.assertEqual((self.tip(), again.events), (tip, []))
        self.doc('questions', self.qid, 'answered')
        self.job()(Ctx())
        self.assertEqual(self.get('OWNQ').get('state'), 'open')

    def test_a_hold_with_no_end_lapses_on_its_day(self):
        ctx = Ctx()
        with mock.patch.object(pmod.Context, 'date', lambda _self: LAPSES):
            note = self.job(today=LAPSES)(ctx)
        self.assertIn('lapsed kit:DEL deliberate', note)
        self.assertIn((U.EVENT, 'kit:DEL'), ctx.events)
        r = self.get('DEL')
        self.assertEqual(r.get('state'), 'open')
        self.assertIn('Lapsed (%s): deliberate hold set ' % LAPSES, r.body)
        self.assertEqual(self.get('OWNQ').all('until'), ['owner question:%s answered' % self.qid])

    def test_a_hold_not_yet_due_is_not_lapsed_by_a_job_clock_ahead_of_the_write(self):
        # the write checks the day again (plan_lapse): a job that reads a later day than the
        # store's write writes nothing
        with mock.patch.object(pmod.Context, 'date', lambda _self: TODAY):
            note = self.job(today=LAPSES)(Ctx())
        self.assertNotIn('lapsed', note)
        self.assertEqual(self.get('DEL').get('state'), 'blocked')

    def bound_doc(self, coll, doc_id, rid, status='open'):
        """A hub ask bound to record `rid` of repo kit (its `record`)."""
        with open(os.path.join(self.hub, coll, doc_id + '.json'), 'w', encoding='utf-8') as f:
            json.dump({'id': doc_id, 'status': status, 'record': {'repo': 'kit', 'id': rid}}, f)

    def test_a_to_do_bound_to_an_owner_hold_ends_it_when_done(self):
        tid = 'T' + '-401'
        self.seed(rec('LIVE', state='blocked', blocked_on='owner',
                      owner_ask='%s: run the live check' % tid))
        self.doc('todos', tid, 'open')
        note = self.job()(Ctx())
        self.assertIn('bound kit:LIVE (todo:%s done)' % tid, note)
        self.assertEqual(self.get('LIVE').all('until'), ['owner todo:%s done' % tid])
        self.doc('todos', tid, 'done')
        self.job()(Ctx())
        self.assertEqual(self.get('LIVE').get('state'), 'open')

    def test_a_bind_an_answer_beat_to_the_store_writes_nothing_and_the_pass_goes_on(self):
        # the owner's answer clears OWNQ's hold between the job's read and its bind
        job = self.job()

        def racing_bind(root, rid, conds, reason):
            self.seed(rec('OWNQ', state='open', blocked_on='-',
                          owner_ask='%s: which build should ship?' % self.qid))
            return recordwrite.bind(root, rid, conds, reason)
        job.bind = racing_bind
        note = job(Ctx())                                       # no ConditionsFailed
        self.assertEqual(note, 'unblocked kit:DAY; legacy holds lapse %s: kit:DEL' % LAPSES)
        self.assertEqual((self.get('OWNQ').get('state'), self.get('OWNQ').all('until')),
                         ('open', []))

    def test_an_ask_bound_to_an_owner_hold_after_the_read_keeps_it_from_lapsing(self):
        # OWNL cites no ask; one is posted bound to it while the pass runs: the hub's park
        # writes nothing on a legacy owner hold, so the lapse asks the hub again in its write
        qid = 'Q' + '-402'
        self.seed(rec('OWNL', state='blocked', blocked_on='owner', owner_ask='which build?'))
        job = self.job(today=LAPSES)

        def posted_then_lapse(root, rid, member, since, who, open_asks):
            if rid == 'OWNL':
                self.bound_doc('questions', qid, 'OWNL')
            return recordwrite.lapse(root, rid, member, since, who, open_asks)
        job.lapse = posted_then_lapse
        with mock.patch.object(pmod.Context, 'date', lambda _self: LAPSES):
            note = job(Ctx())
        self.assertIn('lapsed kit:DEL deliberate', note)
        self.assertNotIn('OWNL', note.split('lapsed')[1].split(';')[0])
        self.assertEqual(self.get('OWNL').get('state'), 'blocked')
        note = self.job()(Ctx())                                # the next pass binds it
        self.assertIn('bound kit:OWNL (question:%s answered)' % qid, note)


class AskGone(Case):
    """A hub ask an `until` line waits on that will never be met ends the line as a met one does
    (U.ask_gone): deleted from the hub store, when the store gave its id (its `_meta.json`
    counter has reached it), or an approval that expired undecided (Approvals)."""

    def test_a_deleted_question_or_to_do_bound_to_an_owner_hold_ends_it(self):
        qid, tid = 'Q' + '-1410', 'T' + '-411'
        self.seed(rec('LIVE', state='blocked', blocked_on='owner',
                      owner_ask='%s: which build? %s: run the check' % (qid, tid)))
        self.doc('questions', qid, 'open')
        self.doc('todos', tid, 'open')
        self.counters(Q=1420, T=420)
        self.job()(Ctx())                   # the legacy step binds the hold to both asks
        self.assertEqual(sorted(self.get('LIVE').all('until')),
                         ['owner question:%s answered' % qid, 'owner todo:%s done' % tid])
        os.remove(os.path.join(self.hub, 'questions', qid + '.json'))
        ctx = Ctx()
        note = self.job()(ctx)
        self.assertEqual((note, ctx.events), ('line met, still held: kit:LIVE', []))
        self.assertEqual(self.get('LIVE').all('until'), ['owner todo:%s done' % tid])
        self.assertIn('backlog: unblock LIVE from owner: %s: question:%s answered'
                      % (U.ASK_DELETED, qid), self.log()[0])
        os.remove(os.path.join(self.hub, 'todos', tid + '.json'))
        ctx = Ctx()
        self.job()(ctx)
        self.assertEqual(ctx.events, [(U.EVENT, 'kit:LIVE')])
        r = self.get('LIVE')
        self.assertEqual((r.get('state'), r.all('until')), ('open', []))
        self.assertIn('%s: todo:%s done' % (U.ASK_DELETED, tid), self.log()[0])
        self.assertIn('Session: hub-condition', self.log()[0])

    def test_a_missing_ask_the_store_never_gave_is_not_told_and_holds(self):
        qid = 'Q' + '-1430'
        self.seed(rec('ASK', until='owner question:%s answered' % qid, **OWNER))
        for top in ({}, {'Q': 1429}):       # no counter (a new or moved store), or below the id
            if top:
                self.counters(**top)
            ctx = Ctx()
            self.assertIsInstance(self.job()(ctx), jobs.Skip, top)
            r = self.get('ASK')
            self.assertEqual((r.get('state'), ctx.events), ('blocked', []), top)
        self.counters(Q=1430)
        self.job()(Ctx())
        self.assertEqual(self.get('ASK').get('state'), 'open')

    def test_an_id_under_the_stores_floor_is_not_told_and_holds(self):
        # the store's question counter starts at its floor (hubsite.store ID_FLOOR), so an id
        # under it, from before the store, was never given by it: missing is not deleted
        old = 'Q' + '-978'
        self.seed(rec('OLD', until='owner question:%s answered' % old, **OWNER))
        self.counters(Q=1500)
        self.assertEqual(U.Readers(self.hub, self.plugins, None).hub_status(old), condmod.NEVER)
        ctx = Ctx()
        self.assertIsInstance(self.job()(ctx), jobs.Skip)
        self.assertEqual((self.get('OLD').get('state'), ctx.events), ('blocked', []))

    def test_a_legacy_owner_hold_citing_an_id_the_store_never_gave_lapses(self):
        # NEVER is no open ask: the hold lapses on its day, as one citing a deleted ask does;
        # only a hub that cannot be read (here a `_meta.json` that will not parse) waits
        old, ahead = 'Q' + '-978', 'Q' + '-1600'
        self.seed(rec('OLD', state='blocked', blocked_on='owner', owner_ask='%s: which?' % old),
                  rec('NEW', state='blocked', blocked_on='owner', owner_ask='%s: which?' % ahead))
        with open(os.path.join(self.hub, '_meta.json'), 'w', encoding='utf-8') as f:
            f.write('{not json')
        r = U.Readers(self.hub, self.plugins, None)
        self.assertEqual([r.hub_status(old), r.hub_status(ahead)], [None, None])
        with mock.patch.object(pmod.Context, 'date', lambda _self: LAPSES):
            note = self.job(today=LAPSES)(Ctx())
        self.assertIn('legacy holds lapse (hub unread): kit:NEW, kit:OLD', note.note)
        self.counters(Q=1500)
        r = U.Readers(self.hub, self.plugins, None)
        self.assertEqual([r.hub_status(old), r.hub_status(ahead)], [condmod.NEVER] * 2)
        ctx = Ctx()
        with mock.patch.object(pmod.Context, 'date', lambda _self: LAPSES):
            note = self.job(today=LAPSES)(ctx)
        self.assertIn('lapsed kit:NEW owner, kit:OLD owner', note)
        self.assertEqual([self.get(rid).get('state') for rid in ('NEW', 'OLD')], ['open', 'open'])

    def test_a_damaged_ask_set_aside_is_not_told_and_holds(self):
        # Store.open moves a document that will not parse to `_corrupt/<collection>/`: the ask
        # is still there, damaged, so its line and a legacy hold citing it wait
        qid, cited = 'Q' + '-1440', 'Q' + '-1441'
        self.seed(rec('ASK', until='owner question:%s answered' % qid, **OWNER),
                  rec('CIT', state='blocked', blocked_on='owner',
                      owner_ask='%s: which build?' % cited))
        self.counters(Q=1450)
        aside = os.path.join(self.hub, '_corrupt', 'questions')
        os.makedirs(aside)
        for i, name in ((qid, qid + '.json'), (cited, cited + '.json.1')):
            open(os.path.join(aside, name), 'w').close()
        self.assertEqual([U.Readers(self.hub, self.plugins, None).hub_status(i)
                          for i in (qid, cited)], [None, None])
        ctx = Ctx()
        with mock.patch.object(pmod.Context, 'date', lambda _self: LAPSES):
            note = self.job(today=LAPSES)(ctx)
        self.assertEqual(ctx.events, [])
        self.assertIn('legacy holds lapse (hub unread): kit:CIT', note.note)
        for rid in ('ASK', 'CIT'):
            self.assertEqual(self.get(rid).get('state'), 'blocked', rid)
        for name in os.listdir(aside):              # the owner removes the damaged copies
            os.remove(os.path.join(aside, name))
        with mock.patch.object(pmod.Context, 'date', lambda _self: LAPSES):
            self.job(today=LAPSES)(Ctx())
        self.assertEqual([self.get(rid).get('state') for rid in ('ASK', 'CIT')], ['open', 'open'])

    def test_ask_gone_reads_only_a_hub_ask(self):
        r = U.Readers(self.hub, self.plugins, None)
        self.counters(Q=9, T=9)
        self.assertIsNone(U.ask_gone(condmod.parse(FLAG), r))
        self.assertIsNone(U.ask_gone(None, r))
        self.assertEqual(U.ask_gone(condmod.parse('todo:T-3 done'), r), U.ASK_DELETED)
        self.doc('todos', 'T-3', 'open')
        self.assertIsNone(U.ask_gone(condmod.parse('todo:T-3 done'), r))
        self.assertIsNone(U.ask_gone(condmod.parse('approval:%s decided' % aid(3)), r),
                          'no approvals folder: cannot be told')


class Watched(Case):

    def test_watched_leaves_out_what_the_job_may_not_act_on(self):
        self.seed(rec('A', state='blocked', blocked_on='live-client',
                      until='live-client todo:T-1 done'),
                  rec('B', until='owner record:kit:A closed', **OWNER),
                  rec('C', state='blocked', blocked_on='live-client', until='live-client soon'),
                  rec('D', state='open', blocked_on='-', until='live-client todo:T-1 done'),
                  rec('E', state='blocked', blocked_on='deliberate',
                      until='live-client todo:T-1 done'))
        snap, _store = U.open_snapshot(self.repo.root)
        self.assertEqual(U.watched(snap), [('A', 'live-client', 'todo:T-1 done')])


def user_path(*parts):
    """A user-profile path (one kitlib.machinepaths flags), built here so no literal of one sits
    in this file (tests/scrub)."""
    return ':'.join(['C', '\\' + '\\'.join(('Users', 'exuser') + parts)])


class MachinePathWatched(Case):

    def test_a_condition_holding_a_machine_path_is_not_watched_and_its_hold_lapses(self):
        # the unblock's reason would carry it, which the store refuses: it would fail every pass,
        # so the line is no end (conditions.has_end agrees) and the hold is a legacy one
        self.seed(rec('FOO', state='blocked', blocked_on='live-client',
                      until='live-client path:%s absent' % user_path('flag')))
        snap, _store = U.open_snapshot(self.repo.root)
        self.assertEqual(U.watched(snap), [])
        self.assertFalse(condmod.has_end(snap.get('FOO'), 'live-client', U.machine_folders()))
        out = self.job()(Ctx())
        self.assertIsInstance(out, jobs.Skip)
        self.assertIn('legacy holds lapse %s: kit:FOO' % LAPSES, out.note)
        self.assertEqual(self.writes, [])
        with mock.patch.object(pmod.Context, 'date', lambda _self: LAPSES):
            note = self.job(today=LAPSES)(Ctx())
        self.assertIn('lapsed kit:FOO live-client', note)
        self.assertEqual((self.get('FOO').get('state'), self.get('FOO').all('until')),
                         ('open', []))


class Faults(Case):

    def test_a_committed_write_with_a_stale_index_is_pushed_and_counted(self):
        # errors.IndexStale: the commit landed, so it is an unblock, not a failed pass
        from kitlib.backlog import errors
        self.seed(rec('FOO', state='blocked', blocked_on='live-client',
                      until='live-client todo:T-1 done'))
        self.doc('todos', 'T-1', 'done')
        real = smod.Store.write

        def stale(store, plan):
            change, tip = real(store, plan)
            if change.writes:
                raise errors.IndexStale('index not updated', commit=tip, paths=['FOO.md'])
            return change, tip
        ctx = Ctx()
        with mock.patch.object(smod.Store, 'write', stale):
            note = self.job()(ctx)
        self.assertEqual(note, 'unblocked kit:FOO')
        self.assertEqual(ctx.events, [(U.EVENT, 'kit:FOO')])
        self.assertEqual(self.get('FOO').get('state'), 'open')

    def test_an_unreadable_store_fails_the_pass_after_the_others(self):
        self.seed(rec('FOO', state='blocked', blocked_on='live-client',
                      until='live-client todo:T-1 done'))
        self.doc('todos', 'T-1', 'done')

        def snapshot(root):
            if root == 'broken':
                raise OSError('gone')
            return U.open_snapshot(root)
        job = U.UnblockJob(lambda: ([('bad', 'broken'), ('kit', self.repo.root)], []),
                           lambda: U.Readers(self.hub, None, lambda repo, rid: None, today=TODAY),
                           write=self.write, snapshot=snapshot)
        ctx = Ctx()
        with self.assertRaises(U.ConditionsFailed) as got:
            job(ctx)
        self.assertIn('bad: the store could not be read', str(got.exception))
        self.assertEqual(ctx.events, [(U.EVENT, 'kit:FOO')])

    def test_a_hub_document_that_cannot_be_read_is_not_acted_on(self):
        self.seed(rec('FOO', state='blocked', blocked_on='live-client',
                      until='live-client todo:T-1 done'))
        with open(os.path.join(self.hub, 'todos', 'T-1.json'), 'w', encoding='utf-8') as f:
            f.write('{"status": "do')
        out = self.job()(Ctx())
        self.assertIsInstance(out, jobs.Skip)
        self.assertEqual(self.writes, [])
        self.assertIsNone(U.Readers(None, None, None).todo_status('T-1'))
        self.assertIsNone(U.Readers(None, None, None).plugin_present('x'))


class Readers(Case):

    def test_plugin_folder_present_and_gone(self):
        os.mkdir(os.path.join(self.plugins, 'live'))
        r = U.Readers(self.hub, self.plugins, None)
        self.assertIs(r.plugin_present('live'), True)
        self.assertIs(r.plugin_present('gone'), False)

    def test_a_path_off_a_local_drive_is_never_probed(self):
        r = U.Readers(self.hub, self.plugins, None)
        self.assertIs(r.path_exists(os.path.join(self.flags, 'flag')), False)
        off = ['\\\\exhost\\share\\flag', '//exhost/share/flag', '\\\\?\\' + self.flags,
               os.path.join(self.flags, '..', 'flag'), self.flags + '/../flag', 'flag']
        with mock.patch.object(U.os.path, 'exists', side_effect=AssertionError('probed')):
            for path in off:
                self.assertIsNone(r.path_exists(path), path)

    def test_linux_absolute_paths_are_told_and_unc_or_dotdot_are_not(self):
        r = U.Readers(self.hub, self.plugins, None)
        with mock.patch.object(kplatform, 'NAME', 'linux'), \
                mock.patch.object(U.os.path, 'exists', side_effect=lambda p: p == '/t/flag'):
            self.assertIs(r.path_exists('/t/flag'), True)
            self.assertIs(r.path_exists('/t/missing'), False)
            for path in ('//host/x', '/a/../b', 'rel/flag', 'C:/x/flag'):
                self.assertIsNone(r.path_exists(path), path)

    def test_a_variable_that_expands_off_a_local_drive_cannot_be_told(self):
        from kitlib.backlog import conditions as condmod
        r = U.Readers(self.hub, self.plugins, None)
        for value in ('\\\\exhost\\share', os.path.join(self.flags, '..')):
            with mock.patch.dict(os.environ, {VAR: value}), \
                    mock.patch.object(U.os.path, 'exists', side_effect=AssertionError('probed')):
                for cond in (FLAG, FLAG.replace('exists', 'absent')):
                    self.assertIsNone(condmod.evaluate(condmod.parse(cond), r), (value, cond))

    def test_a_record_file_missing_without_a_commit_is_not_closed(self):
        snap = mock.Mock(get=lambda rid: None)
        store = mock.Mock(uncommitted_removal=lambda rid: True, removal=lambda rid, s: None)
        closed = U.RecordReader(Settings({'kit': self.repo.root}), snapshot=lambda root: (snap, store))
        self.assertIsNone(closed('kit', 'FOO'))
        store.removal = lambda rid, s: object()
        self.assertIs(U.RecordReader(Settings({'kit': self.repo.root}),
                                     snapshot=lambda root: (snap, store))('kit', 'FOO'), True)

    def test_record_closed_reads_the_named_repos_store(self):
        self.seed(rec('FOO'), rec('BAR'))
        recordwrite.delete(self.repo.root, 'BAR', 'a duplicate of FOO, filed twice by mistake')
        closed = U.RecordReader(Settings({'kit': self.repo.root}))
        self.assertIs(closed('kit', 'FOO'), False)
        self.assertIs(closed('kit', 'BAR'), True)
        self.assertIsNone(closed('kit', 'NEVER'))
        self.assertIsNone(closed('other', 'FOO'))

    def test_a_record_condition_reuses_the_passes_store_load(self):
        self.seed(rec('FOO'),
                  rec('WAIT', state='blocked', blocked_on='live-client',
                      until='live-client record:kit:FOO closed'))
        loads = []

        def counted(root):
            loads.append(root)
            return U.open_snapshot(root)

        job = U.UnblockJob(lambda: ([('kit', self.repo.root)], []),
                           lambda: U.Readers(self.hub, self.plugins,
                                             U.RecordReader(Settings({'kit': self.repo.root}),
                                                            snapshot=counted), today=TODAY),
                           write=self.write, snapshot=counted)
        note = job(Ctx())
        self.assertIsInstance(note, jobs.Skip)      # FOO is open: the condition is not met
        self.assertEqual(loads, [self.repo.root], 'one load of the store for the pass')
        self.assertEqual(self.get('WAIT').get('state'), 'blocked')

    def test_a_hold_in_one_store_ends_when_its_record_closes_in_another(self):
        # The cross-store hold (docs/backlog.md "block --until" `record:`): WAIT lives in the
        # `node` store and waits on FOO in the `kit` store.
        node = TempRepo(bare_remote=True)
        self.addCleanup(node.cleanup)
        kit_json_ref(node)
        self.seed(rec('FOO'))
        self.seed(rec('WAIT', state='blocked', blocked_on='condition',
                      until='condition record:kit:FOO closed'), root=node.root)
        stores = {'kit': self.repo.root, 'node': node.root}
        job = U.UnblockJob(lambda: (sorted(stores.items()), []),
                           lambda: U.Readers(self.hub, self.plugins,
                                             U.RecordReader(Settings(stores)), today=TODAY),
                           write=self.write)
        self.assertIsInstance(job(Ctx()), jobs.Skip)        # FOO is open in `kit`
        self.assertEqual(self.get('WAIT', root=node.root).get('state'), 'blocked')
        recordwrite.delete(self.repo.root, 'FOO', 'a duplicate of BAR, filed twice by mistake')
        job(Ctx())
        self.assertEqual(self.writes, [('WAIT', 'condition', 'record:kit:FOO closed')])
        self.assertEqual(self.get('WAIT', root=node.root).get('state'), 'open')

    def test_a_seeded_read_does_not_replace_one_already_made(self):
        closed = U.RecordReader(Settings({'kit': self.repo.root}),
                                snapshot=lambda root: (mock.Mock(get=lambda rid: object()), None))
        self.assertIs(closed('kit', 'FOO'), False)
        closed.seed('kit', None, None)
        self.assertIs(closed('kit', 'FOO'), False)

    def test_repo_roots_skips_a_repo_it_cannot_place(self):
        roots, notes = U.repo_roots(Settings({'kit': self.repo.root,
                                              'gone': os.path.join(self.tmp, 'nowhere')}))
        self.assertEqual(roots, [('kit', self.repo.root)])
        self.assertEqual(len(notes), 1)
        self.assertTrue(notes[0].startswith('gone skipped: '), notes)

    def test_launcher_repos_are_read_once_per_run_so_a_repo_added_later_is_read(self):
        sources = mock.Mock(home=os.environ['USERPROFILE'])
        given = [Settings({})]
        with mock.patch('kitlib.launcher.settings.load', side_effect=lambda home: given[0]) as load:
            job = U.make(sources)
            self.assertIsNotNone(job, 'a machine with no repository yet still has the job')
            self.assertEqual((job.name, job.every_s, load.call_count), ('unblock-conditions', 300, 0))
            out = job.run(Ctx())
            self.assertIsInstance(out, jobs.Skip)
            self.assertEqual(out.note, 'no condition met (0 watched)')
            given[0] = Settings({'kit': self.repo.root})      # added after the hub started
            seen = []
            job.run.snapshot = lambda root: seen.append(root) or (None, None)
            job.run(Ctx())
        self.assertEqual((seen, load.call_count), ([self.repo.root], 2))


if __name__ == '__main__':
    unittest.main()
