"""kitlib.hubvalidate.mailbox: the message id, the status projection and cursor validity. Imports
the library only, except kitlib.hubsite.schema.check_id: a test-only import for the one assertion
that message_id passes the store's id check."""
import base64
import datetime
import json
import unittest

from kitlib.hubsite import schema
from kitlib.hubvalidate import mailbox

UTC = datetime.timezone.utc
T0 = datetime.datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC)
SEC = datetime.timedelta(seconds=1)
ID = mailbox.message_id('a', 'c1')
QUERY = {'key': 'a', 'direction': 'in', 'id': None, 'status': None}
GOOD_TIME = '2026-12-04T12:00:00.000000Z'


def token(**changes):
    """A hand-made token: a valid cursor document with `changes`, in the issued encoding."""
    doc = {'v': 1, 'q': QUERY, 'rev': 7, 'at': GOOD_TIME, 'until': None, 'last': None}
    doc.update(changes)
    return raw_token(json.dumps(doc).encode())


def raw_token(raw):
    return base64.urlsafe_b64encode(raw).decode().rstrip('=')


def sized(n_bytes):
    """(query, token) of a valid cursor whose JSON is exactly n_bytes: the query is padded to fit."""
    for pad in range(n_bytes):
        q = {'p': 'x' * pad}
        raw = json.dumps({'v': 1, 'q': q, 'rev': 7, 'at': GOOD_TIME, 'until': None, 'last': None},
                         separators=(',', ':')).encode()
        if len(raw) == n_bytes:
            return q, raw_token(raw)
    raise AssertionError('no padding fits')


class MessageId(unittest.TestCase):
    def test_deterministic_and_a_valid_store_id(self):
        self.assertEqual(ID, mailbox.message_id('a', 'c1'))
        self.assertRegex(ID, r'\Amail-[0-9a-f]{64}\Z')
        self.assertIsNone(schema.check_id(ID))

    def test_is_the_sha256_of_the_canonical_json(self):
        # sha256 of ["a","c1"], and of ["sénder","c1"] with the sender escaped (ensure_ascii)
        self.assertEqual(ID, 'mail-2ce3f5bdf9cee5cc8285dd2b1a3875f2916302c45dfac2e69dad14d738f9c8a3')
        self.assertEqual(mailbox.message_id('séndér', 'c1'),
                         'mail-6d2b17624bc1f88fdbc29fa350d4bf8741ca96be3807180c24d2ddcd29c69a9d')

    def test_differs_by_each_part_with_no_concatenation_collision(self):
        ids = {mailbox.message_id(s, c) for s, c in
               (('a', 'bc'), ('ab', 'c'), ('a', 'c1'), ('b', 'c1'), ('a', 'c2'))}
        self.assertEqual(len(ids), 5)

    def test_refuses_a_non_string_or_empty_part_naming_it(self):
        for args, field in (((None, 'c'), 'sender'), (('', 'c'), 'sender'), (('a', ''), 'client_id'),
                            (('a', 5), 'client_id')):
            with self.assertRaises(mailbox.MailboxError) as cm:
                mailbox.message_id(*args)
            self.assertEqual(cm.exception.field, field)


class Expiry(unittest.TestCase):
    def test_open_before_expired_at_and_after(self):
        self.assertFalse(mailbox.is_expired(T0, T0 - SEC))
        self.assertTrue(mailbox.is_expired(T0, T0))
        self.assertTrue(mailbox.is_expired(T0, T0 + SEC))

    def test_naive_datetime_refused_naming_the_field(self):
        naive = datetime.datetime(2026, 12, 4)
        for args, field in (((naive, T0), 'expires_at'), ((T0, naive), 'now'),
                            (('2026-12-04T12:00:00Z', T0), 'expires_at')):
            with self.assertRaises(mailbox.MailboxError) as cm:
                mailbox.is_expired(*args)
            self.assertEqual(cm.exception.field, field)


class Status(unittest.TestCase):
    def test_projection_table(self):
        end = T0 + 10 * SEC
        for msg, now, answered, want in (
                ({'expires_at': end}, T0, False, 'queued'),
                ({'expires_at': end, 'delivered_at': T0}, T0, False, 'delivered'),
                ({'expires_at': end, 'read_at': T0}, T0, False, 'read'),
                ({'expires_at': end, 'delivered_at': T0, 'read_at': T0}, T0, False, 'read'),
                ({'expires_at': end}, T0, True, 'answered'),
                ({'expires_at': end}, end + SEC, True, 'answered'),
                ({'expires_at': end}, end + SEC, False, 'expired'),
                ({'expires_at': end}, end, False, 'expired'),
                ({'expires_at': end, 'read_at': T0}, end + SEC, False, 'expired'),
                ({'expires_at': end, 'read_at': T0}, T0, True, 'answered'),
        ):
            with self.subTest(msg=msg, answered=answered, now=now):
                got = mailbox.status(msg, now, answered)
                self.assertEqual(got, want)
                self.assertIn(got, mailbox.PROJECTED_STATUSES)

    def test_projection_writes_nothing(self):
        msg = {'expires_at': T0, 'read_at': T0 - SEC}
        mailbox.status(msg, T0 + SEC)
        self.assertEqual(msg, {'expires_at': T0, 'read_at': T0 - SEC})

    def test_refuses_a_missing_expiry_a_naive_stamp_and_a_naive_now(self):
        naive = datetime.datetime(2026, 12, 4)
        for msg, now, answered, field in (
                ({}, T0, False, 'expires_at'), ({'expires_at': None}, T0, False, 'expires_at'),
                ({'expires_at': T0, 'read_at': naive}, T0 - SEC, False, 'read_at'),
                ({'expires_at': T0, 'delivered_at': naive}, T0 - SEC, True, 'delivered_at'),
                ({'expires_at': T0}, naive, False, 'now'),
                ({'expires_at': T0}, naive, True, 'now')):
            with self.assertRaises(mailbox.MailboxError) as cm:
                mailbox.status(msg, now, answered)
            self.assertEqual(cm.exception.field, field)


class OrderKey(unittest.TestCase):
    def test_same_instant_in_two_offsets_is_one_key(self):
        plus2 = datetime.timezone(datetime.timedelta(hours=2))
        self.assertEqual(mailbox.order_key(T0, 'x'),
                         mailbox.order_key(T0.astimezone(plus2), 'x'))
        self.assertEqual(mailbox.order_key(T0, 'x')[0], '2026-12-04T12:00:00.000000Z')

    def test_sorts_by_instant_not_by_local_text_then_by_id(self):
        plus14 = datetime.timezone(datetime.timedelta(hours=14))
        early = datetime.datetime(2026, 12, 4, 23, 0, tzinfo=plus14)    # 09:00Z, later local text
        late = datetime.datetime(2026, 12, 4, 10, 0, tzinfo=UTC)
        self.assertLess(mailbox.order_key(early, 'z'), mailbox.order_key(late, 'a'))
        self.assertLess(mailbox.order_key(T0, 'a'), mailbox.order_key(T0, 'b'))

    def test_refuses_a_naive_time_an_empty_id_and_a_year_outside_1000_to_9999(self):
        plus5 = datetime.timezone(datetime.timedelta(hours=5))
        minus5 = datetime.timezone(datetime.timedelta(hours=-5))
        self.assertEqual(mailbox.order_key(datetime.datetime(1000, 1, 1, tzinfo=UTC), 'x')[0],
                         '1000-01-01T00:00:00.000000Z')
        self.assertEqual(mailbox.order_key(datetime.datetime(9999, 12, 31, 23, tzinfo=UTC), 'x')[0],
                         '9999-12-31T23:00:00.000000Z')
        for args, field in (((datetime.datetime(2026, 1, 1), 'x'), 'created_at'), ((T0, ''), 'id'),
                            ((datetime.datetime(999, 12, 31, tzinfo=UTC), 'x'), 'created_at'),
                            ((datetime.datetime(1, 1, 1, tzinfo=plus5), 'x'), 'created_at'),
                            ((datetime.datetime(9999, 12, 31, 23, tzinfo=minus5), 'x'),
                             'created_at')):
            with self.assertRaises(mailbox.MailboxError) as cm:
                mailbox.order_key(*args)
            self.assertEqual(cm.exception.field, field)


class Cursor(unittest.TestCase):
    def make(self, until=None, last=None, rev=7, at=T0):
        return mailbox.encode_cursor(QUERY, rev, at, until, last)

    def test_round_trip_returns_the_last_row_and_none_on_a_first_page(self):
        last = mailbox.order_key(T0, ID)
        self.assertEqual(mailbox.check_cursor(self.make(last=last), QUERY, 7, T0 + SEC),
                         ('page', last))
        self.assertEqual(mailbox.check_cursor(self.make(), QUERY, 7, T0), ('page', None))

    def test_resets_on_a_revision_change_a_passed_expiry_or_a_clock_rollback(self):
        until = T0 + 10 * SEC
        for name, tok, rev, now in (
                ('revision', self.make(until), 8, T0 + SEC),
                ('now == valid_until', self.make(until), 7, until),
                ('past valid_until', self.make(until), 7, until + SEC),
                ('clock rollback', self.make(until), 7, T0 - SEC)):
            with self.subTest(name):
                self.assertEqual(mailbox.check_cursor(tok, QUERY, rev, now), ('reset', None))

    def test_no_valid_until_never_resets_on_time(self):
        self.assertEqual(mailbox.check_cursor(self.make(), QUERY, 7, T0 + 1000 * SEC),
                         ('page', None))

    def test_another_query_is_invalid_even_with_a_changed_revision(self):
        with self.assertRaises(mailbox.MailboxError) as cm:
            mailbox.check_cursor(self.make(), dict(QUERY, key='b'), 8, T0)
        self.assertEqual(cm.exception.field, 'cursor')

    def test_the_cap_refuses_only_a_token_over_it(self):
        cap = mailbox.MAX_CURSOR
        q, at_cap = sized(cap * 3 // 4)            # 768 bytes: exactly cap characters
        self.assertEqual(len(at_cap), cap)
        self.assertEqual(mailbox.check_cursor(at_cap, q, 7, T0), ('page', None))
        q, over = sized(cap * 3 // 4 + 1)          # cap + 2 characters, otherwise valid
        self.assertEqual((len(over), len(over) % 4), (cap + 2, 2))
        with self.assertRaises(mailbox.MailboxError) as cm:
            mailbox.check_cursor(over, q, 7, T0)
        self.assertEqual(cm.exception.field, 'cursor')

    def test_malformed_tokens_are_refused_naming_the_cursor(self):
        good = token()
        bad = {
            'not a string': 5,
            'empty': '',
            'plus': good + '+',
            'slash': good[:-1] + '/',
            'padding': good + '=',
            'length 1 mod 4': 'A' * 5,
            'trailing bits': 'QR',      # decodes to b'A' but re-encodes as 'QQ'
            'not base64 text': 'a b!',
            'not JSON': raw_token(b'not json'),
            'not UTF-8': raw_token(b'\xff\xfe'),
            'not an object': raw_token(b'[1]'),
            'missing key': raw_token(json.dumps({'v': 1}).encode()),
            'extra key': token(x=1),
            'wrong version': token(v=2),
            'version as bool': token(v=True),
            'rev as str': token(rev='7'),
            'rev as bool': token(rev=True),
            'at not a string': token(at=5),
            'last wrong shape': token(last=['x']),
            'last time not a string': token(last=[5, ID]),
            'last id not a mail id': token(last=[GOOD_TIME, 'Q-1']),
            'last id upper-case prefix': token(last=[GOOD_TIME, ID.upper()]),
            'last id upper-case hex': token(last=[GOOD_TIME, 'mail-' + ID[5:].upper()]),
            'last id 63 hex': token(last=[GOOD_TIME, ID[:-1]]),
            'last id 65 hex': token(last=[GOOD_TIME, ID + '0']),
            'year with an Arabic-Indic digit': token(at='٢026-12-04T12:00:00.000000Z'),
        }
        # another time format: +00:00, no microseconds, one to five fraction digits, a non-ASCII
        # digit (U+0663), a trailing newline, a month 13; each in at, until and last
        for what, t in (('offset', '2026-12-04T12:00:00.000000+00:00'),
                        ('no fraction', '2026-12-04T12:00:00Z'),
                        ('one digit', '2026-12-04T12:00:05.5Z'),
                        ('five digits', '2026-12-04T12:00:05.12345Z'),
                        ('arabic digit', '2026-12-04T12:00:00.00000٣Z'),
                        ('newline', GOOD_TIME + '\n'),
                        ('month 13', '2026-13-04T12:00:00.000000Z')):
            bad['at, ' + what] = token(at=t)
            bad['until, ' + what] = token(until=t)
            bad['last, ' + what] = token(last=[t, ID])
        for name, tok in bad.items():
            with self.subTest(name):
                with self.assertRaises(mailbox.MailboxError) as cm:
                    mailbox.check_cursor(tok, QUERY, 7, T0)
                self.assertEqual(cm.exception.field, 'cursor')

    def test_a_naive_now_is_refused(self):
        with self.assertRaises(mailbox.MailboxError) as cm:
            mailbox.check_cursor(self.make(), QUERY, 7, datetime.datetime(2026, 12, 4))
        self.assertEqual(cm.exception.field, 'now')

    def test_encode_refuses_a_naive_time_a_bool_revision_and_a_bad_query(self):
        naive = datetime.datetime(2026, 12, 4)
        old = datetime.datetime(999, 1, 1, tzinfo=UTC)
        for kwargs, field in (({'at': naive}, 'observed_at'), ({'until': naive}, 'valid_until'),
                              ({'at': old}, 'observed_at'), ({'until': old}, 'valid_until'),
                              ({'rev': True}, 'revision'), ({'last': ['x', ID]}, 'last')):
            with self.assertRaises(mailbox.MailboxError) as cm:
                self.make(**kwargs)
            self.assertEqual(cm.exception.field, field)
        for q in ('key', {'k': object()}, {'k': float('nan')}, {'k': float('inf')},
                  {'k': 'x' * mailbox.MAX_CURSOR}):
            with self.assertRaises(mailbox.MailboxError) as cm:
                mailbox.encode_cursor(q, 7, T0, None, None)
            self.assertEqual(cm.exception.field, 'query')

    def test_token_is_urlsafe_and_unpadded(self):
        tok = self.make(last=mailbox.order_key(T0, ID))
        self.assertRegex(tok, r'\A[A-Za-z0-9_-]+\Z')


if __name__ == '__main__':
    unittest.main()
