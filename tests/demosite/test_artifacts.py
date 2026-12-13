"""kitlib.demosite.artifacts: the demo artifact store, on temp folders outside every git work
tree (one test makes a repository to show the store refuses it)."""
import hashlib
import io
import json
import os
import tempfile
import time
import unittest
import zipfile
from unittest import mock

from kitlib.demosite import artifacts
from kitlib.fs.rmtree import rmtree_force
from kitlib.git import cmd

REPO = 'example.invalid/owner/game'
OTHER_REPO = 'example.invalid/owner/other'
LIMITS = artifacts.Limits(1 << 20, 4 << 20, None)


class Reader(object):
    """A stream that records every read size it was asked for."""

    def __init__(self, data):
        self._data = io.BytesIO(data)
        self.asked = []

    def read(self, n=-1):
        self.asked.append(n)
        return self._data.read(n)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def site_zip(members=(('web/', b''), ('web/index.html', b'<p>play</p>'), ('web/app.js', b'js'))):
    """The bytes of a site's zip of `members`, [(name, bytes)], deflated."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as zf:
        for name, data in members:
            zf.writestr(name, data)
    return out.getvalue()


SITE = site_zip()
SITE_BYTES = len(b'<p>play</p>') + len(b'js')


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp(prefix='kit-demoart-')
        self.addCleanup(rmtree_force, self.base, True)
        self.root = os.path.join(self.base, 'store')
        self.store = artifacts.Store(self.root, LIMITS)

    def publish(self, version='1.0', data=b'game bytes', store=None, **kw):
        args = dict(project='puzzlebox', version=version, kind='download',
                    filename='puzzlebox-setup.exe', stream=io.BytesIO(data), size=len(data),
                    sha256=sha(data), changes=['First playable'], repo=REPO,
                    now=kw.pop('now', 1765400000.0))
        args.update(kw)
        return (store or self.store).publish(**args)

    def folders(self):
        """Every folder under the store root but its staging area's own folder."""
        out = []
        for top, dirs, _ in os.walk(self.store.root):
            out += [os.path.relpath(os.path.join(top, d), self.store.root) for d in dirs]
        return sorted(out)


class PublishTest(StoreCase):
    def test_a_published_version_reads_back_with_every_manifest_field(self):
        m = self.publish(changes=['First playable', 'Sound\tfixed'])
        self.assertEqual(m, {
            'project': 'puzzlebox', 'version': '1.0', 'kind': 'download',
            'filename': 'puzzlebox-setup.exe', 'size': 10, 'sha256': sha(b'game bytes'),
            'changes': ['First playable', 'Sound\tfixed'], 'created_at': '2025-12-10T20:53:20Z',
            'repo': REPO, 'entry': None, 'unpacked': None})
        f, size, got = self.store.open_payload('puzzlebox', '1.0')
        with f:
            self.assertEqual((f.read(), size, got), (b'game bytes', 10, m))
        with open(os.path.join(self.store.root, 'puzzlebox', '1.0', 'manifest.json'),
                  encoding='utf-8') as fh:
            self.assertEqual(json.load(fh), m)
        self.assertEqual(self.store.projects(), [('puzzlebox', REPO, [m])])

    def test_republishing_a_version_is_refused_and_leaves_the_first_untouched(self):
        self.publish(data=b'first')
        for version in ('1.0', '1.0'.upper()):
            with self.assertRaises(artifacts.VersionExists):
                self.publish(version=version, data=b'second')
        self.publish(version='V1', data=b'v')
        with self.assertRaises(artifacts.VersionExists):
            self.publish(version='v1', data=b'v')        # case-blind duplicate
        f, _, _ = self.store.open_payload('puzzlebox', '1.0')
        with f:
            self.assertEqual(f.read(), b'first')
        self.assertEqual(self.folders(), ['.staging', 'puzzlebox', os.path.join('puzzlebox', '1.0'),
                                          os.path.join('puzzlebox', 'V1')])

    def test_a_short_or_long_stream_or_another_digest_is_refused_and_leaves_nothing(self):
        cases = (dict(size=11), dict(size=9), dict(sha256=sha(b'other')))
        for kw in cases:
            with self.subTest(kw=kw):
                with self.assertRaises(artifacts.PublishRefused) as cm:
                    self.publish(**kw)
                self.assertNotIsInstance(cm.exception, artifacts.VersionExists)
        self.assertEqual(self.folders(), ['.staging'])
        self.assertEqual(os.listdir(os.path.join(self.store.root, '.staging')), [])

    def test_a_stream_that_raises_leaves_no_staging_folder(self):
        class Broken(object):
            def read(self, n=-1):
                raise ValueError('the upload broke')

        with self.assertRaises(ValueError):
            self.publish(stream=Broken())
        self.assertEqual(os.listdir(os.path.join(self.store.root, '.staging')), [])

    def test_the_payload_and_the_manifest_reach_the_disk_before_the_rename(self):
        synced = []
        real_fsync, real_replace = os.fsync, artifacts.replace.replace

        def fsync(fd):
            st = os.fstat(fd)
            synced.append((st.st_dev, st.st_ino))
            return real_fsync(fd)

        at_rename = []

        def replace(src, dst, **kw):
            if os.path.isdir(src):          # the staging folder's rename into the version
                for name in (artifacts.PAYLOAD, artifacts.MANIFEST):
                    st = os.stat(os.path.join(src, name))
                    at_rename.append((name, (st.st_dev, st.st_ino) in synced))
            return real_replace(src, dst, **kw)

        with mock.patch.object(os, 'fsync', fsync), \
                mock.patch.object(artifacts.replace, 'replace', replace):
            self.publish()
        self.assertEqual(at_rename, [(artifacts.PAYLOAD, True), (artifacts.MANIFEST, True)])

    def test_a_long_stream_is_never_read_past_one_byte_beyond_its_size(self):
        reader = Reader(b'x' * (300 << 10))
        with self.assertRaises(artifacts.PublishRefused):
            self.publish(stream=reader, size=100 << 10, sha256=sha(b'x' * (100 << 10)))
        self.assertLessEqual(sum(n for n in reader.asked), (100 << 10) + 1)
        self.assertTrue(all(0 < n <= artifacts.CHUNK for n in reader.asked), reader.asked)

    def test_a_file_over_the_cap_is_refused_before_its_stream_is_read(self):
        reader = Reader(b'x')
        with self.assertRaises(artifacts.PublishRefused) as cm:
            self.publish(stream=reader, size=(1 << 20) + 1, sha256=sha(b'x'))
        self.assertEqual((cm.exception.field, reader.asked), ('size', []))

    def test_the_total_cap_counts_every_version(self):
        store = artifacts.Store(self.root, artifacts.Limits(1 << 20, 25, None))
        self.publish(version='1', data=b'x' * 10, store=store)
        self.publish(version='2', data=b'x' * 10, store=store)
        with self.assertRaises(artifacts.PublishRefused) as cm:
            self.publish(version='3', data=b'x' * 10, store=store)
        self.assertEqual(cm.exception.field, 'size')
        self.publish(version='3', data=b'x' * 5, store=store)

    def test_a_switched_off_kind_is_hidden_yet_still_counts_and_binds_the_repo(self):
        self.publish(version='site-1', kind='site', entry='web/index.html', filename='site.zip',
                     data=SITE)
        held = len(SITE) + SITE_BYTES
        off = artifacts.Store(self.root, artifacts.Limits(1 << 20, held + 5, ('download',)))
        self.assertEqual(off.projects(), [])
        self.assertIsNone(off.open_payload('puzzlebox', 'site-1'))
        with self.assertRaises(artifacts.PublishRefused) as cm:
            self.publish(version='2', data=b'x' * 10, store=off)       # held hidden + 10 > held + 5
        self.assertEqual(cm.exception.field, 'size')
        with self.assertRaises(artifacts.PublishRefused) as cm:
            self.publish(version='2', data=b'x', repo=OTHER_REPO, store=off)
        self.assertEqual(cm.exception.field, 'repo')
        with self.assertRaises(artifacts.PublishRefused) as cm:
            self.publish(version='3', kind='site', entry='index.html', store=off)
        self.assertEqual(cm.exception.field, 'kind')

    def test_a_project_belongs_to_one_repo(self):
        self.publish()
        with self.assertRaises(artifacts.PublishRefused) as cm:
            self.publish(version='2.0', repo=OTHER_REPO)
        self.assertEqual(cm.exception.field, 'repo')
        self.publish(project='other-game', repo=OTHER_REPO)

    def test_a_site_needs_an_entry_and_a_download_takes_none(self):
        m = self.publish(kind='site', entry='web/index.html', filename='site.zip', data=SITE)
        self.assertEqual((m['kind'], m['entry']), ('site', 'web/index.html'))
        for kw in (dict(version='2', kind='site'), dict(version='2', kind='site', entry='../x'),
                   dict(version='2', kind='site', entry='/abs.html'),
                   dict(version='2', kind='site', entry='a//b'),
                   dict(version='2', kind='site', entry='con.html'),
                   dict(version='2', entry='index.html')):
            with self.subTest(kw=kw):
                with self.assertRaises(artifacts.PublishRefused) as cm:
                    self.publish(**kw)
                self.assertEqual(cm.exception.field, 'entry')

    def test_a_site_is_unpacked_beside_its_payload_and_counts_its_bytes(self):
        m = self.publish(kind='site', entry='web/index.html', filename='site.zip', data=SITE)
        version = os.path.join(self.store.root, 'puzzlebox', '1.0')
        self.assertEqual(sorted(os.listdir(version)), ['manifest.json', 'payload', 'site'])
        self.assertEqual((m['size'], m.get('unpacked')), (len(SITE), SITE_BYTES))
        with open(os.path.join(version, 'site', 'web', 'index.html'), 'rb') as f:
            self.assertEqual(f.read(), b'<p>play</p>')
        f, size, got = self.store.open_payload('puzzlebox', '1.0')
        with f:
            self.assertEqual((f.read(), size, got), (SITE, len(SITE), m))
        self.assertEqual(self.store.projects(), [('puzzlebox', REPO, [m])])
        self.assertEqual(os.listdir(os.path.join(self.store.root, '.staging')), [])

    def test_a_refused_zip_or_an_entry_it_lacks_refuses_the_publish_and_leaves_nothing(self):
        cases = ((site_zip((('../escape.html', b'x'), ('index.html', b'x'))), 'index.html',
                  'payload'),
                 (b'not a zip', 'index.html', 'payload'),
                 (site_zip((('big.html', b'\0' * ((1 << 20) + 1)),)), 'big.html', 'payload'),
                 (SITE, 'index.html', 'entry'),
                 (SITE, 'WEB/index.html', 'entry'),                     # spelled exactly
                 (SITE, 'web', 'entry'))                                # a folder, not a file
        for data, entry, field in cases:
            with self.subTest(entry=entry, field=field):
                with self.assertRaises(artifacts.PublishRefused) as cm:
                    self.publish(kind='site', entry=entry, filename='site.zip', data=data)
                self.assertEqual(cm.exception.field, field)
                self.assertEqual(self.folders(), ['.staging'])
                self.assertEqual(os.listdir(os.path.join(self.store.root, '.staging')), [])
        self.assertFalse(os.path.exists(os.path.join(self.base, 'escape.html')))

    def test_the_total_cap_counts_a_sites_unpacked_bytes(self):
        store = artifacts.Store(self.root, artifacts.Limits(1 << 20, len(SITE) + SITE_BYTES - 1,
                                                            None))
        with self.assertRaises(artifacts.PublishRefused) as cm:
            self.publish(kind='site', entry='web/index.html', filename='site.zip', data=SITE,
                         store=store)
        self.assertEqual(cm.exception.field, 'size')
        store = artifacts.Store(self.root, artifacts.Limits(1 << 20, len(SITE) + SITE_BYTES,
                                                            None))
        self.publish(kind='site', entry='web/index.html', filename='site.zip', data=SITE,
                     store=store)

    def test_bad_names_and_fields_are_refused(self):
        bad = (('project', 'Puzzlebox'), ('project', '-x'), ('project', 'a' * 65),
               ('project', 'con'), ('project', '.staging'),
               ('version', '..'), ('version', 'a/b'), ('version', 'a\\b'), ('version', '1.'),
               ('version', 'con'), ('version', 'con.txt'), ('version', ''),
               ('filename', 'a/b.exe'), ('filename', 'nul.exe'), ('filename', '.hidden'),
               ('filename', 'x"y'), ('kind', 'zip'), ('repo', 'not a repo'), ('repo', ''),
               ('changes', []), ('changes', 'one'), ('changes', ['x' * 501]),
               ('changes', ['a\nb']), ('changes', ['x'] * 101), ('sha256', 'ABC'),
               ('size', True))
        for field, value in bad:
            with self.subTest(field=field, value=value):
                with self.assertRaises(artifacts.PublishRefused) as cm:
                    self.publish(**{field: value})
                self.assertEqual(cm.exception.field, field)
        self.assertEqual(self.folders(), [])


class ReadTest(StoreCase):
    def test_versions_are_listed_newest_first_and_a_broken_manifest_is_left_out(self):
        a = self.publish(version='1.0', now=1765400000.0)
        c = self.publish(version='0.9', now=1765400100.0)      # later, whatever its name
        b = self.publish(version='1.1', now=1765400100.0)      # same time: the name breaks it
        self.publish(project='aaa', now=1765400000.0)
        broken = os.path.join(self.store.root, 'puzzlebox', '2.0')
        os.makedirs(broken)
        with open(os.path.join(broken, 'manifest.json'), 'w', encoding='utf-8') as f:
            f.write('{not json')
        projects = self.store.projects()
        self.assertEqual([p[0] for p in projects], ['aaa', 'puzzlebox'])
        self.assertEqual(projects[1][2], [b, c, a])
        self.assertIsNone(self.store.open_payload('puzzlebox', '2.0'))

    def test_a_manifest_must_name_its_own_folder(self):
        m = self.publish(version='1.0')
        moved = os.path.join(self.store.root, 'puzzlebox', '1.1')
        os.rename(os.path.join(self.store.root, 'puzzlebox', '1.0'), moved)
        self.assertEqual(self.store.projects(), [])
        self.assertIsNone(self.store.open_payload('puzzlebox', '1.1'))
        self.assertEqual(m['version'], '1.0')

    def test_a_payload_of_another_size_than_its_manifest_is_not_opened(self):
        self.publish()
        with open(os.path.join(self.store.root, 'puzzlebox', '1.0', 'payload'), 'ab') as f:
            f.write(b'!')
        self.assertIsNone(self.store.open_payload('puzzlebox', '1.0'))
        self.assertIsNone(self.store.open_payload('puzzlebox', '9.9'))
        self.assertIsNone(self.store.open_payload('../x', '1.0'))


class SiteFileTest(StoreCase):
    """open_site_file: one file of a site's unpacked folder, for the view listener."""

    def setUp(self):
        StoreCase.setUp(self)
        self.publish(version='site-1', kind='site', entry='web/index.html', filename='site.zip',
                     data=SITE)

    def read(self, found):
        f, size, m = found
        with f:
            return f.read(), size, m['version']

    def test_a_file_under_site_is_opened_with_its_size(self):
        self.assertEqual(self.read(self.store.open_site_file('puzzlebox', 'site-1',
                                                             'web/index.html')),
                         (b'<p>play</p>', len(b'<p>play</p>'), 'site-1'))
        self.assertEqual(self.read(self.store.open_site_file('puzzlebox', 'site-1',
                                                             'web/app.js'))[0], b'js')

    def test_a_download_a_switched_off_kind_and_a_missing_version_name_no_file(self):
        self.publish(version='1.0')
        os.makedirs(os.path.join(self.store.root, 'puzzlebox', '1.0', 'site'))
        with open(os.path.join(self.store.root, 'puzzlebox', '1.0', 'site', 'a.html'), 'wb') as f:
            f.write(b'x')
        self.assertIsNone(self.store.open_site_file('puzzlebox', '1.0', 'a.html'))
        off = artifacts.Store(self.root, artifacts.Limits(1 << 20, 4 << 20, ('download',)))
        self.assertIsNone(off.open_site_file('puzzlebox', 'site-1', 'web/index.html'))
        self.assertIsNone(self.store.open_site_file('puzzlebox', 'site-9', 'web/index.html'))
        self.assertIsNone(self.store.open_site_file('../x', 'site-1', 'web/index.html'))
        self.assertIsNone(self.store.open_site_file('puzzlebox', '..', 'web/index.html'))

    def test_a_path_that_is_not_plain_or_leaves_site_names_no_file(self):
        for path in ('../manifest.json', '../payload', 'web/../../payload', '/web/index.html',
                     'web\\index.html', 'web//index.html', 'web', 'web/', '', None, 7,
                     'web/missing.html', 'web/%2e%2e/index.html', 'web/index.html::$DATA',
                     'web/nul.html', 'web/.hidden.html', 'C:/web/index.html'):
            with self.subTest(path=path):
                self.assertIsNone(self.store.open_site_file('puzzlebox', 'site-1', path))


class RootTest(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp(prefix='kit-demoart-')
        self.addCleanup(rmtree_force, self.base, True)

    def test_a_root_in_a_git_work_tree_is_refused_and_never_made(self):
        checkout = os.path.join(self.base, 'checkout')
        os.makedirs(checkout)
        self.assertIsNotNone(cmd.run_text(['init', '-q'], checkout)[0])
        for root in (checkout, os.path.join(checkout, 'artifacts', 'deeper')):
            with self.subTest(root=root):
                with self.assertRaises(artifacts.StoreRefused):
                    artifacts.Store(root, LIMITS)
        self.assertFalse(os.path.exists(os.path.join(checkout, 'artifacts')))

    def test_a_link_into_a_git_work_tree_is_refused(self):
        checkout = os.path.join(self.base, 'checkout')
        os.makedirs(os.path.join(checkout, 'inside'))
        self.assertIsNotNone(cmd.run_text(['init', '-q'], checkout)[0])
        link = os.path.join(self.base, 'link')
        target = os.path.join(checkout, 'inside')
        if os.name == 'nt':
            # a junction needs no symlink privilege, so this case runs on every Windows machine;
            # os.rmdir removes the link and never what it points at
            import _winapi
            _winapi.CreateJunction(target, link)
            self.addCleanup(os.rmdir, link)
        else:
            os.symlink(target, link, target_is_directory=True)
        with self.assertRaises(artifacts.StoreRefused):
            artifacts.Store(link, LIMITS)

    def test_a_relative_root_a_file_at_the_root_and_an_unknown_kind_are_refused(self):
        path = os.path.join(self.base, 'a-file')
        with open(path, 'w') as f:
            f.write('x')
        for root, limits in (('relative', LIMITS), (path, LIMITS),
                             (os.path.join(self.base, 'ok'),
                              artifacts.Limits(1, 1, ('download', 'zip')))):
            with self.subTest(root=root):
                with self.assertRaises(artifacts.StoreRefused):
                    artifacts.Store(root, limits)

    def test_a_good_root_is_made_and_kinds_default_to_every_kind(self):
        root = os.path.join(self.base, 'new', 'store')
        store = artifacts.Store(root, LIMITS)
        self.assertTrue(os.path.isdir(root))
        self.assertEqual(store.limits.kinds, artifacts.KINDS)


class DayBoundTest(StoreCase):
    NOW = 1765400000.0

    def test_the_bound_counts_a_rolling_day_and_says_when_the_next_may_go(self):
        for i in range(3):
            self.publish(version='1.%d' % i, now=self.NOW + i * 3600)
        with self.assertRaises(artifacts.TooMany) as cm:
            self.publish(version='1.3', now=self.NOW + 5 * 3600)
        self.assertEqual(cm.exception.field, 'version')
        self.assertIsInstance(cm.exception, artifacts.PublishRefused)
        self.assertEqual(cm.exception.retry_after, artifacts.DAY_S - 5 * 3600)
        self.assertIsNone(self.store.open_payload('puzzlebox', '1.3'))
        # another project has its own bound
        self.publish(project='other', version='1.0', now=self.NOW + 5 * 3600)
        # the oldest leaves the window a day after it was made: one more may go then
        self.publish(version='1.3', now=self.NOW + artifacts.DAY_S + 1)
        with self.assertRaises(artifacts.TooMany):
            self.publish(version='1.4', now=self.NOW + artifacts.DAY_S + 2)
        self.assertEqual(artifacts.Limits(1, 1, None).max_per_day, 3)

    def test_a_refused_upload_is_not_read(self):
        store = artifacts.Store(self.root, artifacts.Limits(1 << 20, 4 << 20, None, 1))
        self.publish(store=store, now=self.NOW)
        reader = Reader(b'game bytes')
        with self.assertRaises(artifacts.TooMany):
            self.publish(version='2.0', store=store, stream=reader, now=self.NOW + 60)
        self.assertEqual(reader.asked, [])
        self.assertEqual(self.folders(), ['.staging', 'puzzlebox',
                                          os.path.join('puzzlebox', '1.0')])

    def test_the_bound_is_checked_again_under_the_lock(self):
        store = artifacts.Store(self.root, artifacts.Limits(1 << 20, 4 << 20, None, 1))
        data = b'game bytes'

        class Racing(object):
            """A stream that lets another publish land while it is being staged."""
            def __init__(inner):
                inner.buf = io.BytesIO(data)
                inner.raced = False

            def read(inner, n=-1):
                if not inner.raced:
                    inner.raced = True
                    self.publish(version='0.9', store=store, now=self.NOW)
                return inner.buf.read(n)
        with self.assertRaises(artifacts.TooMany):
            self.publish(version='1.0', store=store, stream=Racing(), now=self.NOW + 1)
        self.assertEqual([m['version'] for _, _, ms in store.projects() for m in ms], ['0.9'])
        self.assertNotIn(os.path.join('puzzlebox', '1.0'), self.folders())

    def test_every_kind_counts_a_switched_off_one_too(self):
        self.publish(version='1.0', now=self.NOW)
        self.publish(version='1.1', now=self.NOW)
        off = artifacts.Store(self.root, artifacts.Limits(1 << 20, 4 << 20, ('site',)))
        self.publish(version='1.2', store=off, kind='site', entry='web/index.html', data=SITE,
                     filename='site.zip', now=self.NOW)
        with self.assertRaises(artifacts.TooMany):
            self.publish(version='1.3', store=off, kind='site', entry='web/index.html',
                         data=SITE, filename='site.zip', now=self.NOW)

    def test_retry_after_counts_a_future_stamp_at_its_own_time_and_a_bad_one_as_now(self):
        at = lambda t: time.strftime(artifacts.STAMP, time.gmtime(t))     # noqa: E731
        now = self.NOW
        self.assertIsNone(artifacts.retry_after([at(now - 60)], 2, now))
        self.assertEqual(artifacts.retry_after([at(now - 60), 'junk'], 2, now),
                         artifacts.DAY_S - 60)
        # a future stamp stays in the window until a day after its own time, not after now
        self.assertEqual(artifacts.retry_after([at(now + 3600)], 1, now), artifacts.DAY_S + 3600)
        self.assertIsNone(artifacts.retry_after([at(now - artifacts.DAY_S)], 1, now))
        self.assertEqual(artifacts.stamp(at(now)), int(now))
        self.assertIsNone(artifacts.stamp(None))

    def test_a_bound_under_one_is_no_store(self):
        for bad in (0, -1, 1.5, True, None, '3'):
            with self.subTest(max_per_day=bad):
                with self.assertRaises(artifacts.StoreRefused):
                    artifacts.Store(self.root, artifacts.Limits(1, 1, None, bad))


if __name__ == '__main__':
    unittest.main()
