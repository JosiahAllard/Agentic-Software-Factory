"""kitlib.ledger.read: the one reader of the rulings ledger's entries."""
import os
import tempfile
import unittest

from kitlib import ledger
from kitlib.ledger import read

TEXT = """# Rulings ledger

## R-9001 | 2026-10-01 08:00Z | alpha | selected
Q: q
A: a
Decides: First.
Decides: Second wins.
Source: s
Supersedes: -
Items: FOO, BAR

## R-9002 | 2026-10-02 08:00Z | ALPHA | Typed
Q: q
Items: FOO, not an id

## R-9003 | 2026-10-03 | all | delegated
Decides: Header without a time.

## R-9004 | 2026-10-04 08:00Z | alpha | selected
Retired: spent - done (see R-9001)

## R-9005 | 2026-10-05 08:00Z | alpha | selected
Q: q
Retired: spent - not alone (see -)
Items: FOO

not a header ## R-9006 | x | y | z
## R-9006
"""

IDS = ['R-9001', 'R-9002', 'R-9003', 'R-9004', 'R-9005']


class ParseTest(unittest.TestCase):
    def setUp(self):
        self.by = {e.id: e for e in read.parse(TEXT)}

    def test_every_header_is_read_in_order(self):
        self.assertEqual([e.id for e in read.parse(TEXT)], IDS)

    def test_fields_of_a_full_entry(self):
        e = self.by['R-9001']
        self.assertEqual((e.date, e.repo, e.kind, e.decides, e.items, e.malformed, e.retired,
                          e.strict, e.dead),
                         ('2026-10-01', 'alpha', 'selected', 'Second wins.', ('FOO', 'BAR'), None,
                          None, True, False))

    def test_repo_and_kind_are_lower_cased_and_a_loose_header_is_not_strict(self):
        e = self.by['R-9002']
        self.assertEqual((e.repo, e.kind, e.strict), ('alpha', 'typed', False))
        self.assertEqual((e.items, e.malformed), (None, 'Items: FOO, not an id'))

    def test_a_header_without_a_time_is_read_but_not_strict(self):
        e = self.by['R-9003']
        self.assertEqual((e.date, e.strict, e.decides), ('2026-10-03', False, 'Header without a time.'))

    def test_tombstone_is_the_whole_body_only(self):
        self.assertEqual(self.by['R-9004'].retired, ('spent', 'R-9001'))
        self.assertIsNone(self.by['R-9005'].retired)
        self.assertTrue(self.by['R-9005'].dead)

    def test_read_entries_needs_a_header_and_a_readable_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'L.md')
            with open(path, 'w', encoding='utf-8') as f:
                f.write('nothing here\n')
            got, why = read.read_entries(path)
            self.assertIsNone(got)
            self.assertIn('holds no `## R-nnnn', why)
            got, why = read.read_entries(os.path.join(d, 'absent.md'))
            self.assertIsNone(got)
            self.assertIn('cannot read', why)
            with open(path, 'wb') as f:
                f.write(b'\xef\xbb\xbf' + TEXT.encode('utf-8'))
            got, why = read.read_entries(path)
            self.assertEqual((sorted(got), why), (IDS, None))


class SharedTest(unittest.TestCase):
    def test_the_digest_feed_is_a_view_of_the_same_parse(self):
        self.assertEqual(list(ledger.entries(TEXT)),
                         [('R-9001', '2026-10-01', 'selected', 'Second wins.')])


SUPERSEDING = """## R-9010 | 2026-10-10 08:00Z | alpha | selected
Q: q
A: a
Decides: Later.
Source: s
Supersedes: R-9001,
  R-9003
Items: FOO

## H-alpha-9001 | 2026-10-11 08:00Z | alpha | selected
Q: q
Supersedes: R-9010
"""


class SupersedesTest(unittest.TestCase):
    """An entry's `Supersedes:` line, read over its continuation lines."""

    def setUp(self):
        self.entries = {e.id: e for e in read.parse(TEXT + '\n' + SUPERSEDING)}

    def test_supersedes_reads_every_id_over_continuation_lines(self):
        self.assertEqual(self.entries['R-9010'].supersedes, ('R-9001', 'R-9003'))
        self.assertEqual(self.entries['R-9001'].supersedes, ())       # `Supersedes: -`
        self.assertEqual(self.entries['R-9002'].supersedes, ())       # no line


if __name__ == '__main__':
    unittest.main()
