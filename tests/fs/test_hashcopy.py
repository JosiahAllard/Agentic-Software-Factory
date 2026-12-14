"""kitlib.fs.hashcopy: a stream of a stated size copied to a file while it is hashed, never read
past one byte beyond that size."""
import hashlib
import io
import os
import tempfile
import unittest
from unittest import mock

from kitlib.fs import hashcopy, rmtree


class Reader(object):
    """A stream that records every read size it was asked for."""

    def __init__(self, data):
        self._data = io.BytesIO(data)
        self.asked = []

    def read(self, n=-1):
        self.asked.append(n)
        return self._data.read(n)


class CopyTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='kit-hashcopy-')
        self.addCleanup(rmtree.rmtree_force, self.root, True)
        self.path = os.path.join(self.root, 'out')

    def written(self):
        with open(self.path, 'rb') as f:
            return f.read()

    def test_an_exact_stream_is_written_whole_with_its_digest_and_fsynced(self):
        data = b'payload bytes'
        with mock.patch.object(hashcopy.os, 'fsync', wraps=os.fsync) as fsync:
            got = hashcopy.copy(io.BytesIO(data), len(data), self.path)
        self.assertEqual(got, (len(data), hashlib.sha256(data).hexdigest()))
        self.assertEqual(self.written(), data)
        self.assertEqual(fsync.call_count, 1)

    def test_a_short_or_long_stream_reports_what_came_and_is_not_fsynced(self):
        for data, size in ((b'short', 9), (b'longer than ten', 10)):
            with self.subTest(size=size):
                if os.path.exists(self.path):
                    os.remove(self.path)
                with mock.patch.object(hashcopy.os, 'fsync') as fsync:
                    got, digest = hashcopy.copy(io.BytesIO(data), size, self.path)
                self.assertEqual(got, min(len(data), size + 1))
                self.assertEqual(digest, hashlib.sha256(data[:got]).hexdigest())
                self.assertEqual(self.written(), data[:got])
                fsync.assert_not_called()

    def test_a_long_stream_is_never_read_past_one_byte_beyond_its_size(self):
        size = 100 << 10
        reader = Reader(b'x' * (300 << 10))
        got, _ = hashcopy.copy(reader, size, self.path)
        self.assertEqual(got, size + 1)
        self.assertLessEqual(sum(reader.asked), size + 1)
        self.assertTrue(all(0 < n <= hashcopy.CHUNK for n in reader.asked), reader.asked)

    def test_an_existing_file_is_never_written_over(self):
        with open(self.path, 'wb') as f:
            f.write(b'kept')
        with self.assertRaises(FileExistsError):
            hashcopy.copy(io.BytesIO(b'new'), 3, self.path)
        self.assertEqual(self.written(), b'kept')


if __name__ == '__main__':
    unittest.main()
