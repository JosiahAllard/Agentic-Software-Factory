"""kitlib.demosite.sites: a demo site's zip unpacks into a fresh folder, or is refused with
nothing written: zip-slip names, bombs, links, case-blind clashes, encrypted or unreadable
members, and a central directory past its cap (plain and zip64 end records)."""
import os
import shutil
import stat
import struct
import tempfile
import unittest
import warnings
import zipfile
from unittest import mock

from kitlib.demosite import sites

LOCAL = b'PK\x03\x04'          # a member's local header
CENTRAL = b'PK\x01\x02'        # a member's central directory entry
END = b'PK\x05\x06'            # the end record
END64 = b'PK\x06\x06'          # the zip64 end record
CAP = 1 << 20


def info(name, unix_mode=None, system=None):
    """A ZipInfo whose name is written exactly as `name` (ZipInfo would turn a backslash into
    `/` on Windows and cut at a NUL)."""
    zi = zipfile.ZipInfo('x')
    zi.filename = name
    if system is not None:
        zi.create_system = system
    if unix_mode is not None:
        zi.external_attr = unix_mode << 16
    return zi


def patch_field(path, signature, at, fmt, value, count=1):
    """Set the struct field `fmt` at offset `at` of every one of `count` records that start with
    `signature` in the file at `path`."""
    with open(path, 'rb') as f:
        data = bytearray(f.read())
    start, seen = 0, 0
    while True:
        i = data.find(signature, start)
        if i < 0:
            break
        struct.pack_into(fmt, data, i + at, value)
        seen += 1
        start = i + 4
    assert seen == count, (signature, seen)
    with open(path, 'wb') as f:
        f.write(bytes(data))


def patch_bytes(path, old, new, count=2):
    with open(path, 'rb') as f:
        data = f.read()
    assert data.count(old) == count, (old, data.count(old))
    with open(path, 'wb') as f:
        f.write(data.replace(old, new))


class SiteCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='kit-sites-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.box = os.path.join(self.tmp, 'box')          # dest's parent: nothing may escape
        os.mkdir(self.box)
        self.dest = os.path.join(self.box, 'site')
        self.zip = os.path.join(self.tmp, 'site.zip')

    def make(self, members, compression=zipfile.ZIP_STORED, path=None):
        """Write the zip; `members` is [(name or ZipInfo, bytes)]."""
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')                # a duplicate name warns
            with zipfile.ZipFile(path or self.zip, 'w', compression) as zf:
                for name, data in members:
                    zf.writestr(name, data)
        return path or self.zip

    def unpack(self, max_bytes=CAP):
        return sites.unpack(self.zip, self.dest, max_bytes)

    def refused(self, max_bytes=CAP):
        """The zip is refused, dest is gone, and nothing was written beside it or above it."""
        before = sorted(os.listdir(self.tmp))
        with self.assertRaises(sites.SiteRefused) as cm:
            self.unpack(max_bytes)
        self.assertFalse(os.path.exists(self.dest), 'dest is removed on a refusal')
        self.assertEqual(os.listdir(self.box), [])
        self.assertEqual(sorted(os.listdir(self.tmp)), before)
        return str(cm.exception)

    def tree(self):
        out = []
        for top, dirs, files in os.walk(self.dest):
            rel = os.path.relpath(top, self.dest).replace(os.sep, '/')
            out += [('' if rel == '.' else rel + '/') + n + '/' for n in dirs]
            out += [('' if rel == '.' else rel + '/') + n for n in files]
        return sorted(out)


class Unpacks(SiteCase):
    def test_files_and_folder_entries_unpack_with_their_bytes_counted(self):
        self.make([('web/', b''), ('web/index.html', b'<p>hi</p>'), ('web/img/', b''),
                   ('web/img/a.png', b'png!'), ('empty/', b''), ('c++.js', b'js')],
                  zipfile.ZIP_DEFLATED)
        self.assertEqual(self.unpack(), len(b'<p>hi</p>') + 4 + 2)
        self.assertEqual(self.tree(), ['c++.js', 'empty/', 'web/', 'web/img/', 'web/img/a.png',
                                       'web/index.html'])
        with open(os.path.join(self.dest, 'web', 'index.html'), 'rb') as f:
            self.assertEqual(f.read(), b'<p>hi</p>')

    def test_parents_need_no_folder_entry(self):
        self.make([('a/b/c.txt', b'c'), ('a/d.txt', b'd')])
        self.assertEqual(self.unpack(), 2)
        self.assertEqual(self.tree(), ['a/', 'a/b/', 'a/b/c.txt', 'a/d.txt'])

    def test_dest_that_exists_already_is_an_oserror_and_is_kept(self):
        self.make([('a.txt', b'a')])
        os.mkdir(self.dest)
        with self.assertRaises(OSError):
            self.unpack()
        self.assertTrue(os.path.isdir(self.dest))


class ZipSlip(SiteCase):
    def test_a_name_that_is_not_a_plain_relative_path_is_refused(self):
        for name in ('../escape.txt', 'a/../../escape.txt', '/abs.txt', 'C:/escape.txt',
                     'C:escape.txt', '..\\escape.txt', 'a\\..\\..\\escape.txt', '\\abs.txt',
                     'a//b.txt', 'a/./b.txt', './a.txt', '.git/config', 'a.txt.', 'con.txt',
                     'web/nul', 'a.txt\x00../escape.txt', 'a.txt:stream', 'a b.txt',
                     'a' * 129, '/'.join(['a' * 100] * 6), '..', '../'):
            with self.subTest(name=name):
                self.make([('ok.txt', b'ok'), (info(name), b'bad')])
                self.assertIn('plain names', self.refused())


class Bombs(SiteCase):
    def test_declared_sizes_past_the_cap_are_refused_before_any_write(self):
        self.make([('big.txt', b'\0' * 5000)], zipfile.ZIP_DEFLATED)
        self.assertIn('cap of 4999', self.refused(max_bytes=4999))
        self.make([('a.txt', b'\0' * 3000), ('b.txt', b'\0' * 3000)], zipfile.ZIP_DEFLATED)
        self.refused(max_bytes=5999)
        self.assertEqual(self.unpack(max_bytes=6000), 6000)

    def test_a_header_that_understates_its_size_is_refused(self):
        self.make([('bomb.txt', b'\0' * 50000)], zipfile.ZIP_DEFLATED)
        patch_field(self.zip, LOCAL, 22, '<L', 10)        # declared size: local header
        patch_field(self.zip, CENTRAL, 24, '<L', 10)      # and central directory
        self.refused(max_bytes=1000)

    def test_real_bytes_are_counted_against_the_cap(self):
        # past the declared-size check (as a header that lies would be), the copy still stops
        self.make([('a.txt', b'x' * 600), ('b.txt', b'y' * 600)])
        plan = sites._plan
        with mock.patch.object(sites, '_plan', lambda zf, cap: plan(zf, CAP)):
            self.assertIn('cap of 1000', self.refused(max_bytes=1000))


class Links(SiteCase):
    def test_a_unix_link_or_special_file_is_refused(self):
        for mode in (stat.S_IFLNK | 0o777, stat.S_IFIFO | 0o644, stat.S_IFCHR | 0o644,
                     stat.S_IFSOCK | 0o644):
            with self.subTest(mode=oct(mode)):
                self.make([('ok.txt', b'ok'), (info('link.html', mode, 3), b'../../etc/passwd')])
                self.refused()

    def test_the_same_bits_from_another_system_are_not_read(self):
        self.make([(info('link.html', stat.S_IFLNK | 0o777, 0), b'not a link')])
        self.assertEqual(self.unpack(), 10)
        self.assertTrue(os.path.isfile(os.path.join(self.dest, 'link.html')))

    def test_a_unix_file_and_folder_and_a_zero_mode_unpack(self):
        self.make([(info('d/', stat.S_IFDIR | 0o755, 3), b''),
                   (info('d/f.txt', stat.S_IFREG | 0o644, 3), b'f'),
                   (info('g.txt', 0, 3), b'g')])
        self.assertEqual(self.unpack(), 2)
        self.assertEqual(self.tree(), ['d/', 'd/f.txt', 'g.txt'])


class Clashes(SiteCase):
    def test_two_names_for_one_path_case_blind_are_refused(self):
        for names in (('Index.html', 'index.html'), ('a.txt', 'a.txt'), ('a', 'a/b.txt'),
                      ('a/b.txt', 'a'), ('a/', 'a'), ('A/x.txt', 'a/y.txt'),
                      ('A/', 'a/y.txt'), ('web/A.js', 'WEB/b.js')):
            with self.subTest(names=names):
                self.make([(n, b'' if n.endswith('/') else b'x') for n in names])
                self.refused()

    def test_one_folder_named_by_an_entry_and_as_a_parent_is_one_folder(self):
        self.make([('a/b.txt', b'b'), ('a/', b''), ('a/', b'')])
        self.assertEqual(self.unpack(), 1)
        self.assertEqual(self.tree(), ['a/', 'a/b.txt'])


class Members(SiteCase):
    def test_more_members_than_the_cap_are_refused_folder_entries_counted(self):
        with mock.patch.object(sites, 'MAX_FILES', 3):
            self.make([('a/', b''), ('a/b.txt', b'b'), ('c.txt', b'c')])
            self.assertEqual(self.unpack(), 2)
            shutil.rmtree(self.dest)
            self.make([('a/', b''), ('a/b.txt', b'b'), ('c.txt', b'c'), ('d/', b'')])
            self.assertIn('cap of 3', self.refused())

    def test_an_encrypted_member_is_refused(self):
        self.make([('secret.txt', b'secret')])
        patch_field(self.zip, LOCAL, 6, '<H', 0x801)
        patch_field(self.zip, CENTRAL, 8, '<H', 0x801)
        # refused by the flag check, before zipfile's own read would refuse it
        self.assertEqual(self.refused(), 'the member secret.txt is encrypted')

    def test_a_bad_crc_is_refused(self):
        self.make([('a.txt', b'hello world')])
        patch_bytes(self.zip, b'hello world', b'hellO world', count=1)
        self.refused()

    def test_a_method_other_than_stored_or_deflated_is_refused_by_its_method(self):
        # 93 is zstd, whose bad data raises an error zipfile does not wrap; 99 is unknown
        for method in (93, 99):
            with self.subTest(method=method):
                self.make([('a.txt', b'hello world')])
                patch_field(self.zip, LOCAL, 8, '<H', method)
                patch_field(self.zip, CENTRAL, 10, '<H', method)
                self.assertIn('method %d' % method, self.refused())

    def test_a_bzip2_or_lzma_member_is_refused_before_it_is_read(self):
        # zipfile inflates these with no output bound and cuts to the declared size after, so
        # a member that declares 1 byte could fill memory before the byte count sees anything
        for method in (zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA):
            with self.subTest(method=method):
                self.make([('bomb.txt', b'\0' * (2 << 20))], method)
                patch_field(self.zip, LOCAL, 22, '<L', 1)
                patch_field(self.zip, CENTRAL, 24, '<L', 1)
                with mock.patch.object(sites, '_copy', side_effect=AssertionError('read')):
                    self.assertIn('method %d' % method, self.refused(max_bytes=1000))

    def test_a_name_flagged_utf8_that_is_not_is_refused(self):
        self.make([('\u00e9b.txt', b'x')])
        patch_bytes(self.zip, '\u00e9b.txt'.encode('utf-8'), b'\xc3\xc3b.txt')
        self.refused()

    def test_a_file_that_is_no_zip_is_refused(self):
        for data in (b'', b'not a zip at all', END + b'\0' * 10):
            with self.subTest(data=data):
                with open(self.zip, 'wb') as f:
                    f.write(data)
                self.refused()


class CentralDirectory(SiteCase):
    """The size read from the end record (zipfile._EndRecData, index zipfile._ECD_SIZE) is the
    real central directory's, for a plain and a zip64 end record, and a size past MAX_CD_BYTES
    is refused before zipfile.ZipFile reads it."""

    MEMBERS = [('a.txt', b'a'), ('web/', b''), ('web/index.html', b'<p>x</p>')]

    def real_size(self, end_signature):
        with open(self.zip, 'rb') as f:
            data = f.read()
        return data.index(end_signature) - data.index(CENTRAL), data

    def read_size(self):
        with open(self.zip, 'rb') as f:
            self.assertEqual(zipfile._ECD_SIZE, 5)        # the private index sites reads
            size = zipfile._EndRecData(f)[zipfile._ECD_SIZE]
            f.seek(0)
            self.assertEqual(sites._cd_size(f), size)
        return size

    def guarded(self, real):
        with mock.patch.object(sites, 'MAX_CD_BYTES', real - 1), \
                mock.patch.object(sites.zipfile, 'ZipFile',
                                  side_effect=AssertionError('ZipFile built before the cap')):
            self.assertIn('central directory is %d bytes' % real, self.refused())
        with mock.patch.object(sites, 'MAX_CD_BYTES', real):
            self.assertEqual(self.unpack(), 9)

    def test_a_plain_end_record(self):
        self.make(self.MEMBERS)
        real, data = self.real_size(END)
        self.assertNotIn(END64, data)
        self.assertEqual(self.read_size(), real)
        self.guarded(real)

    def test_a_zip64_end_record_whose_plain_record_says_zero(self):
        with mock.patch.object(zipfile, 'ZIP_FILECOUNT_LIMIT', 0):
            self.make(self.MEMBERS)
        real, data = self.real_size(END64)
        plain = data.index(END64) + 56 + 20               # zip64 record, then its locator
        self.assertEqual(data[plain:plain + 4], END)
        self.assertEqual(struct.unpack_from('<L', data, plain + 12)[0], real)
        patch_field(self.zip, END, 12, '<L', 0)           # a read that ignores zip64 sees 0
        self.assertEqual(self.read_size(), real)
        self.guarded(real)


if __name__ == '__main__':
    unittest.main()
