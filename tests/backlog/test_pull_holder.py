"""An out-of-order pull refusal names the in-flight record holding the scope, and narrowing that
record's `scope:` lines with `set` clears the collision, end to end
through Store.write on a no-remote ref store."""
import unittest

from kitlib.backlog.errors import Refusal

from tests.backlog.helpers import TODAY, StoreCase, priced, rec


class PullHolder(StoreCase):
    remote = False

    def test_an_out_of_order_pull_refusal_names_the_in_flight_holder(self):
        self.repo.git('branch', 'tools/holder')
        self.seed(priced('HOLD', state='pulled', pulled_at=TODAY, pulled_by='tools/holder',
                         scope='kitlib/backlog/**'),
                  priced('FOO', scope='kitlib/backlog/scope.py'))
        with self.assertRaises(Refusal) as cm:
            self.verb('pull', 'FOO')
        self.assertIn('scope kitlib/backlog/scope.py collides with kitlib/backlog/** already taken '
                      'by HOLD (in flight on tools/holder)', str(cm.exception))
        self.assertIn('is a pre-emption: a lead runs', str(cm.exception))
        self.assertIn('Its scope collides with a live pull', str(cm.exception))
        self.verb('set', 'HOLD', [('scope', ['kitlib/backlog/offer.py'])])
        self.verb('pull', 'FOO')
        r = self.get('FOO')
        self.assertEqual((r.get('state'), r.get('preempt')), ('pulled', None))

    def test_a_not_offered_refusal_without_a_collision_names_who_may_pre_empt(self):
        self.seed(priced('FOO', scope='kitlib/backlog/scope.py', session='other'))
        with self.assertRaises(Refusal) as cm:
            self.verb('pull', 'FOO')
        text = str(cm.exception)
        self.assertIn('is not in `next`\'s offer', text)
        self.assertIn('is a pre-emption: a lead runs `pull FOO --reason "<why>"` (recorded); a '
                      'worker stops and reports', text)
        self.assertNotIn('collides', text)

    def test_an_unpriced_record_that_holds_up_priced_work_pulls_plainly(self):
        # It inherits the price of the work it holds up, so `next` offers it ("next: the rank").
        self.seed(rec('FOO', scope='kitlib/backlog/scope.py'),
                  priced('TOP', priority='1', state='blocked', blocked_on='item:FOO',
                         scope='kitlib/backlog/offer.py'))
        self.verb('pull', 'FOO')
        r = self.get('FOO')
        self.assertEqual((r.get('state'), r.get('priority'), r.get('preempt')),
                         ('pulled', '-', None))

    def test_an_unpriced_record_pulls_as_a_pre_emption(self):
        # An unpriced record that holds up no priced work has no rank, so `next` never offers it:
        # a plain pull is not-offered, `--reason` takes it.
        self.seed(rec('FOO', scope='kitlib/backlog/scope.py'))
        with self.assertRaises(Refusal) as cm:
            self.verb('pull', 'FOO')
        self.assertIn('is not in `next`\'s offer', str(cm.exception))
        self.verb('pull', 'FOO', reason='the owner asked for it today')
        r = self.get('FOO')
        self.assertEqual((r.get('state'), r.get('priority')), ('pulled', '-'))
        self.assertIn('the owner asked for it today', r.get('preempt'))


if __name__ == '__main__':
    unittest.main()
