"""kitlib.hubsite.attachments: the upload and read routes over a real loopback listener, an
add's entries bound and its unattached local files warned of, and the blobs a withdrawal and
the sweep remove (docs/hub-records.md "Attachments"). The type, size and name rules are
tests/hubvalidate/test_attachcheck.py."""
import hashlib
import os
import time
import unittest
import urllib.parse
from unittest import mock

from kitlib.hubsite import attachments
from kitlib.hubsite.api import AGENT, OWNER
from kitlib.hubsite.store import HubError
from kitlib.hubvalidate import attachcheck
from tests.hubsite import httpfix, test_api
from tests.hubsite.httpfix import send

PATH = attachments.PATH
OCTETS = attachments.UPLOAD_TYPE
PNG = b'\x89PNG\r\n\x1a\n' + bytes(range(64))
PDF = b'%PDF-1.4\n%%EOF\n'
TEXT = 'a log line\n'.encode('utf-8')
OLD = attachments.MAX_AGE_S + 60

CHURN = httpfix.ChurnGuard(__name__, 64)


def setUpModule():
    CHURN.start()


def tearDownModule():
    CHURN.check()


def blob_id(data, ext):
    return '%s.%s' % (hashlib.sha256(data).hexdigest(), ext)


def age(path, seconds):
    t = time.time() - seconds
    os.utime(path, (t, t))


class RouteCase(httpfix.ListenerCase):
    def setUp(self):
        httpfix.ListenerCase.setUp(self)
        self.lis = self.listener()
        self.lis.routes.update(attachments.routes(self.api, upload=True))
        self.where = attachments.folder(self.api)

    def upload(self, data, name, token=None, length=None):
        head = [('Content-Type', OCTETS), ('Origin', 'http://127.0.0.1:%d' % self.lis.port)]
        if token is not False:
            head.append(httpfix.bearer(token or self.agent))
        if length is not None:
            head.append(('Content-Length', str(length)))
        return send(self.lis.port, 'POST', '%s?%s' % (PATH, urllib.parse.urlencode(
            {'name': name})), head, data)

    def read(self, blob, token=None, method='GET'):
        head = [] if token is False else [httpfix.bearer(token or self.agent)]
        return send(self.lis.port, method, '%s?%s' % (PATH, urllib.parse.urlencode(
            {'id': blob})), head)

    def kept(self):
        """The files of FOLDER other than its .gitignore."""
        if not os.path.isdir(self.where):
            return []
        return sorted(n for n in os.listdir(self.where) if n != attachments.GITIGNORE)


class UploadTest(RouteCase):
    def test_an_upload_keeps_one_blob_named_by_its_content(self):
        r = self.upload(PNG, 'shot.png')
        self.assertEqual(r.status, 200, r.body)
        self.assertEqual(r.json(), {'ok': True, 'id': blob_id(PNG, 'png'), 'bytes': len(PNG),
                                    'type': 'image'})
        with open(os.path.join(self.where, blob_id(PNG, 'png')), 'rb') as f:
            self.assertEqual(f.read(), PNG)
        with open(os.path.join(self.where, attachments.GITIGNORE), encoding='utf-8') as f:
            self.assertEqual(f.read(), '*\n')
        # the same bytes again, by the owner: the one blob, its time set to now
        path = os.path.join(self.where, blob_id(PNG, 'png'))
        age(path, OLD)
        r = self.upload(PNG, 'other.png', token=self.owner)
        self.assertEqual((r.status, r.json()['id']), (200, blob_id(PNG, 'png')))
        self.assertEqual(self.kept(), [blob_id(PNG, 'png')])
        self.assertLess(time.time() - os.stat(path).st_mtime, 60)

    def test_a_sweep_that_cannot_read_the_store_leaves_the_upload_kept(self):
        with mock.patch.object(attachments, '_named', side_effect=HubError('store', 'closed')):
            r = self.upload(PNG, 'shot.png')
        self.assertEqual((r.status, r.json()['id']), (200, blob_id(PNG, 'png')))
        self.assertEqual(self.kept(), [blob_id(PNG, 'png')])

    def test_a_refused_upload_keeps_nothing(self):
        for name, data, status, field in (
                ('a.png', b'GIF89a' + b'x' * 10, 400, 'type'),
                ('a.svg', b'<svg onload="x()"/>', 400, 'name'),
                ('a.txt', b'a\x00b', 400, 'type'),
                ('a.txt', b'\xff\xfe', 400, 'type'),
                ('../a.png', PNG, 400, 'name'),
                ('a.png', b'', 400, 'size'),
                ('a.txt', b'a' * ((1 << 20) + 1), 400, 'size')):
            with self.subTest(name=name, data=data[:8]):
                r = self.upload(data, name)
                self.assertEqual((r.status, r.code(), r.json()['error']['field']),
                                 (status, 'invalid', field))
                self.assertEqual(self.kept(), [])

    def test_over_the_largest_cap_and_with_no_role_are_refused_unread(self):
        r = send(self.lis.port, 'POST', PATH + '?name=a.png', [
            ('Content-Type', OCTETS), ('Origin', 'http://127.0.0.1:%d' % self.lis.port),
            httpfix.bearer(self.agent), ('Content-Length', str(attachcheck.MAX_BYTES + 1))])
        self.assertEqual((r.status, r.json()['error']['field']), (413, 'body'))
        r = self.upload(PNG, 'a.png', token=False)
        self.assertEqual((r.status, r.code(), r.json()['error']['field']),
                         (403, 'forbidden', 'role'))
        self.assertEqual(self.kept(), [])

    def test_a_disk_that_refuses_is_503_store_and_leaves_no_temp_file(self):
        def broken(stream, size, path):
            open(path, 'wb').close()
            raise OSError('disk full')
        with mock.patch.object(attachments.hashcopy, 'copy', broken):
            r = self.upload(PNG, 'a.png')
        self.assertEqual((r.status, r.code(), r.json()['error']['message']),
                         (503, 'store', attachments.STORE_SAYS))
        self.assertEqual(self.kept(), [])


class ReadTest(RouteCase):
    def test_each_kind_is_served_as_its_type_under_the_sandbox(self):
        for data, name, ext, disposition in ((PNG, 'a.png', 'png', []),
                                             (PDF, 'a.pdf', 'pdf', ['attachment']),
                                             (TEXT, 'a.log', 'txt', [])):
            with self.subTest(name=name):
                self.assertEqual(self.upload(data, name).status, 200)
                for token in (self.agent, self.owner):
                    r = self.read(blob_id(data, ext), token)
                    self.assertEqual((r.status, r.body), (200, data))
                    self.assertEqual(r.header('Content-Type'), [attachcheck.TYPES[ext]])
                    self.assertEqual(r.header('Content-Security-Policy'), [attachments.CSP[1]])
                    self.assertEqual(r.header('Content-Disposition'), disposition)
                r = self.read(blob_id(data, ext), method='HEAD')
                self.assertEqual((r.status, r.body), (200, b''))

    def test_an_unknown_or_bad_id_is_one_404_naming_no_path(self):
        self.assertEqual(self.upload(PNG, 'a.png').status, 200)
        for blob in (blob_id(b'other', 'png'), '../a.png', blob_id(PNG, 'svg'),
                     blob_id(PNG, 'png').upper(), attachments.GITIGNORE):
            with self.subTest(blob=blob):
                r = self.read(blob)
                self.assertEqual((r.status, r.code(), r.json()['error']['message']),
                                 (404, 'not_found', attachments.NOT_FOUND))
                self.assertNotIn(self.root.encode('utf-8'), r.body)
        r = self.read(blob_id(PNG, 'png'), token=False)
        self.assertEqual((r.status, r.code()), (403, 'forbidden'))


class BindCase(test_api.ApiCase):
    def blob(self, data, ext, old=False):
        where = attachments._made(self.api)
        blob = blob_id(data, ext)
        with open(os.path.join(where, blob), 'wb') as f:
            f.write(data)
        if old:
            age(os.path.join(where, blob), OLD)
        return blob

    def stored(self, coll, doc_id):
        return self.store.get(coll, doc_id).get(attachments.FIELD)

    def codes(self, obj):
        return [w for w in obj['warnings'] if w['code'] == attachments.CODE]


class BindTest(BindCase):
    def test_a_question_and_a_to_do_store_each_entry_with_its_type_and_bytes(self):
        shot, log = self.blob(PNG, 'png'), self.blob(TEXT, 'txt')
        given = [{'name': 'shot.png', 'id': shot}, {'name': 'run.log', 'id': log}]
        want = [{'name': 'shot.png', 'id': shot, 'type': 'image', 'bytes': len(PNG)},
                {'name': 'run.log', 'id': log, 'type': 'text', 'bytes': len(TEXT)}]
        self.assertEqual(self.stored('questions', self.question(attachments=given)), want)
        obj = self.ok('POST', '/todos', AGENT, {'title': 't', 'commands': ['dir'],
                                                'attachments': given})
        self.assertEqual(self.stored('todos', obj['id']), want)
        obj = self.ok('POST', '/todos', OWNER, {'title': 'mine', 'attachments': given[:1]})
        self.assertEqual(self.stored('todos', obj['id']), want[:1])
        self.assertIsNone(self.stored('questions', self.question(attachments=[])))

    def test_a_bad_entry_is_refused_invalid_attachments(self):
        shot = self.blob(PNG, 'png')
        good = {'name': 'shot.png', 'id': shot}
        for given in ('shot.png', [good] * (attachcheck.MAX_ITEM + 1), [dict(good, bytes=3)],
                      [{'name': 'shot.png'}], [{'name': 'shot.svg', 'id': shot}],
                      [{'name': 'shot.pdf', 'id': shot}], [{'name': 'shot.png', 'id': 'x.png'}],
                      [{'name': 'shot.png', 'id': blob_id(b'never uploaded', 'png')}]):
            with self.subTest(given=str(given)[:60]):
                self.refused('invalid', 'attachments', 'POST', '/questions', AGENT,
                             {'title': 't', 'repo': 'kit', 'options': test_api.OPTIONS,
                              'class': 'go', 'attachments': given})

    def test_a_named_local_file_left_unattached_is_warned_of(self):
        where = attachments._made(self.api)
        local = os.path.join(where, 'shot.png')
        if any(c.isspace() for c in local):
            self.skipTest('the temp folder has white space in its path')
        with open(local, 'wb') as f:
            f.write(PNG)
        gone = os.path.join(where, 'gone.png')
        context = 'see %s and %s, or \\\\host\\share\\a.png' % (local, gone)
        obj = self.ok('POST', '/questions', AGENT, {
            'title': 't', 'repo': 'kit', 'options': test_api.OPTIONS, 'class': 'go',
            'context': context})
        warned = self.codes(obj)
        self.assertEqual([(w['field'], w['level']) for w in warned], [('context', 'warn')])
        self.assertIn('--attach %s' % local, warned[0]['message'])
        # attached under the same base name: no warning
        given = [{'name': 'shot.png', 'id': self.blob(PNG, 'png')}]
        obj = self.ok('POST', '/questions', AGENT, {
            'title': 't', 'repo': 'kit', 'options': test_api.OPTIONS, 'class': 'go',
            'context': context, 'attachments': given})
        self.assertEqual(self.codes(obj), [])
        obj = self.ok('POST', '/todos', AGENT, {'title': 't', 'commands': ['dir'],
                                                'detail': 'look at ' + local})
        self.assertEqual([w['field'] for w in self.codes(obj)], ['detail'])


class ReleaseTest(BindCase):
    def withdraw(self, qid):
        self.ok('POST', '/questions/%s/delete' % qid, AGENT, {'from': 'kit', 'if_version': 1})

    def test_a_withdrawal_removes_an_old_blob_no_other_item_names(self):
        shot = self.blob(PNG, 'png', old=True)
        self.withdraw(self.question(attachments=[{'name': 'a.png', 'id': shot}]))
        self.assertFalse(os.path.exists(os.path.join(attachments.folder(self.api), shot)))

    def test_a_shared_or_young_blob_is_kept(self):
        shared, young = self.blob(PNG, 'png', old=True), self.blob(PDF, 'pdf')
        given = [{'name': 'a.png', 'id': shared}, {'name': 'b.pdf', 'id': young}]
        first = self.question(attachments=given)
        self.question(attachments=given[:1])
        self.withdraw(first)
        where = attachments.folder(self.api)
        self.assertTrue(os.path.exists(os.path.join(where, shared)))
        self.assertTrue(os.path.exists(os.path.join(where, young)))

    def test_a_remove_or_a_store_read_that_fails_leaves_the_withdrawal_done(self):
        where, real = attachments.folder(self.api), attachments.fsreplace.remove

        def busy(path, *args, **kw):    # the blob's remove fails, the store's own do not
            if os.path.dirname(path) == where:
                raise OSError('busy')
            return real(path, *args, **kw)
        closed = HubError('store', 'the hub store is closed')
        for patched in (mock.patch.object(attachments.fsreplace, 'remove', busy),
                        mock.patch.object(attachments, '_named', side_effect=closed)):
            shot = self.blob(PNG, 'png', old=True)
            qid = self.question(attachments=[{'name': 'a.png', 'id': shot}])
            with self.subTest(patched=patched.attribute), patched:
                self.withdraw(qid)
                self.assertIsNone(self.store.get('questions', qid))
                self.assertTrue(os.path.exists(os.path.join(where, shot)))
                attachments.sweep(self.api)         # and the sweep neither raises nor removes
                self.assertTrue(os.path.exists(os.path.join(where, shot)))

    def test_the_sweep_removes_only_old_files_no_item_names(self):
        named, loose, young = (self.blob(PNG, 'png', old=True), self.blob(PDF, 'pdf', old=True),
                               self.blob(TEXT, 'txt'))
        self.question(attachments=[{'name': 'a.png', 'id': named}])
        where = attachments.folder(self.api)
        temp, other = os.path.join(where, 'upload-1.tmp'), os.path.join(where, 'notes.png')
        for path in (temp, other):
            open(path, 'wb').close()
            age(path, OLD)
        attachments.sweep(self.api)
        self.assertEqual(sorted(os.listdir(where)),
                         sorted([attachments.GITIGNORE, named, young, 'notes.png']))

    def test_the_sweep_reads_each_age_again_under_the_lock_before_its_remove(self):
        # an upload of the same bytes refreshes the blob's time between the two reads: kept
        where = attachments.folder(self.api)
        blob = os.path.join(where, self.blob(PNG, 'png', old=True))
        reads, real = [], attachments._stale

        def stale(path):
            reads.append(attachments.ATTACH_LOCK.locked())
            if len(reads) == 1:
                was = real(path)
                age(path, 0)
                return was
            return real(path)
        with mock.patch.object(attachments, '_stale', stale):
            attachments.sweep(self.api)
        self.assertEqual(reads, [True, True])
        self.assertTrue(os.path.exists(blob))


if __name__ == '__main__':
    unittest.main()
