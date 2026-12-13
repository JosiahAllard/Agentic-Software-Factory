"""The demo artifact store: versioned artifacts of any kind, outside pm_data and every git work
tree, for the demo listener to list and stream and the upload route to publish
(docs/modules/hub-design.md "The split").

Layout under the store's root:

  <project>/<version>/manifest.json   {project, version, kind, filename, size, sha256, changes,
                                       created_at, repo, entry, unpacked}
  <project>/<version>/payload         the artifact's bytes
  <project>/<version>/site/           a site's zip unpacked (kitlib.demosite.sites); `entry`
                                       names its entry page there, `unpacked` its bytes
  .staging/                           uploads in progress, one fresh folder each
  .lock                               the write lock (kitlib.fs.writelock)
  .feedback/                          the reviewers' feedback (kitlib.demosite.feedback)

A site's payload is a zip that kitlib.demosite.sites unpacks in staging, under the per-file
cap: a zip it refuses, or an entry that names no file it unpacked, refuses the publish. The
total cap counts each version's payload and its unpacked bytes (`unpacked`, None for a download).

A project is its folder and its repo is in its manifests: every manifest of a project names the
same repo (publish checks it), so a reviewer's feedback on (project, version) routes to that
repo's coordinator. A published version is never changed: republishing it, or a name equal to it
case-blind, is refused.

Reads take no lock: a version folder is made whole in staging and appears by one rename. A
manifest is read only when it is valid, names its own folders exactly, and its kind is enabled
(Limits.kinds); a kind the owner switched off is hidden from projects(), open_payload() and
open_site_file(), yet its payloads still count toward the total cap and still bind the project's
repo. open_site_file() opens one file of a site version's `site/` folder for the view listener
(kitlib.hubsite.view), by a kitlib.fs.names plain path that kitlib.fs.below finds inside it.

The day bound. A project publishes at most Limits.max_per_day versions in any 24 hours, by their
manifests' created_at and of every kind, a switched-off one too: a further publish is TooMany,
with the seconds until the oldest of them leaves the window. It is checked before the upload is
staged, so a refused one is not read to disk, and again under the write lock, so two at once
cannot both pass. A bound by count and not a least interval: a fix can follow a broken build at
once, and a runaway publisher still stops within the day.
"""
import calendar
import collections
import errno
import math
import hashlib
import json
import os
import re
import time
import uuid

from kitlib import ident
from kitlib.fs import atomic, below, names, replace, rmtree, writelock
from kitlib.git import repo as gitrepo

from . import sites

KINDS = ('download', 'site')
CHUNK = 64 << 10              # one read of an upload's stream
LOCK_WAIT = 10.0              # seconds a publish waits for another to finish
MANIFEST = 'manifest.json'
PAYLOAD = 'payload'
STAGING = '.staging'
SITE = 'site'
LOCK = '.lock'

PROJECT = re.compile(r'[a-z0-9][a-z0-9-]{0,63}')
VERSION = re.compile(r'[A-Za-z0-9][A-Za-z0-9._+-]{0,63}')
FILENAME = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.+-]{0,127}')
# kitlib.ownerfiles.approvals.repo_id's shape: a host with a dot, an optional port, a path
REPO = re.compile(r'[a-z0-9-]+(?:\.[a-z0-9-]+)+(?::[0-9]{1,5})?(?:/[A-Za-z0-9_][A-Za-z0-9_.-]*)+')
MAX_REPO = 200
MAX_CHANGES = 100
MAX_CHANGE = 500
CONTROL = re.compile(r'[\x00-\x08\x0a-\x1f\x7f]')
STAMP = '%Y-%m-%dT%H:%M:%SZ'  # a manifest's created_at, UTC
DAY_S = 24 * 3600             # the day bound's rolling window
MAX_PER_DAY = 3

# max_file and max_total in bytes; kinds a tuple of KINDS words, or None for every kind;
# max_per_day the versions one project may publish in any 24 hours ("The day bound")
Limits = collections.namedtuple('Limits', 'max_file max_total kinds max_per_day',
                                defaults=(MAX_PER_DAY,))


class StoreRefused(Exception):
    """The store cannot open at that root with those limits; the message says why."""


class PublishRefused(Exception):
    """A publish refused; `field` names the argument at fault (or 'store')."""

    def __init__(self, field, message):
        Exception.__init__(self, '%s: %s' % (field, message))
        self.field = field
        self.message = message


class VersionExists(PublishRefused):
    """The version, or one equal to it case-blind, is published already."""

    def __init__(self, project, version):
        PublishRefused.__init__(self, 'version', '%s %s is published already' % (project, version))


class TooMany(PublishRefused):
    """The project published its max_per_day versions in the last 24 hours; `retry_after` is
    the whole seconds until the next may publish."""

    def __init__(self, project, limit, retry_after):
        PublishRefused.__init__(self, 'version', '%s published %d versions in the last 24 hours, '
                                'its bound: the next may publish in %d seconds'
                                % (project, limit, retry_after))
        self.retry_after = retry_after


def stamp(text):
    """The seconds since the epoch of a STAMP text (a manifest's created_at, a feedback entry's
    at), or None when it is not one."""
    try:
        return calendar.timegm(time.strptime(text, STAMP))
    except (TypeError, ValueError):
        return None


def retry_after(stamps, limit, now):
    """The whole seconds (at least 1) until the next may go when `limit` of `stamps` (STAMP
    texts) fall in the DAY_S seconds before `now`, else None. One that is unreadable counts
    as `now`; one in the future counts at its own time, so it stays in the window."""
    times = []
    for text in stamps:
        t = stamp(text)
        t = now if t is None else t
        if t > now - DAY_S:
            times.append(t)
    if len(times) < limit:
        return None
    times.sort()
    leaves = times[len(times) - limit] + DAY_S      # then one fewer than the bound is left
    return max(1, int(math.ceil(leaves - now)))


def list_names(path):
    """The sorted names in the folder `path`; [] when it cannot be listed (gone, not a folder)."""
    try:
        return sorted(os.listdir(path))
    except OSError:
        return []


def _plain(pattern, value):
    """True when `value` is a str matching `pattern` whole and is no Windows device name."""
    return (type(value) is str and pattern.fullmatch(value) is not None
            and not names.device_name(value))


def _project_ok(value):
    return _plain(PROJECT, value)


def _version_ok(value):
    return _plain(VERSION, value) and not value.endswith('.')


def _filename_ok(value):
    return _plain(FILENAME, value) and not value.endswith('.')


def _entry_ok(value):
    return names.plain_path(value)


def _changes_ok(value):
    return (type(value) is list and 0 < len(value) <= MAX_CHANGES
            and all(type(c) is str and 0 < len(c) <= MAX_CHANGE and not CONTROL.search(c)
                    for c in value))


def _repo_ok(value):
    return type(value) is str and len(value) <= MAX_REPO and REPO.fullmatch(value) is not None


def _sha_ok(value):
    try:
        ident.digest(value)
    except ident.IdentError:
        return False
    return True


def _size_ok(value):
    return type(value) is int and value >= 0


def _why(project, version, kind, filename, size, sha256, changes, repo, entry):
    """(field, message) of the first field at fault, or None; kind against KINDS only."""
    checks = (
        ('project', _project_ok(project), 'must be lower-case letters, digits and dashes'),
        ('version', _version_ok(version), 'must be letters, digits and . _ + -, not ending in .'),
        ('kind', kind in KINDS, 'must be one of %s' % ', '.join(KINDS)),
        ('filename', _filename_ok(filename), 'must be one plain file name'),
        ('size', _size_ok(size), 'must be a whole number of bytes'),
        ('sha256', _sha_ok(sha256), 'must be a lower-case hex SHA-256'),
        ('changes', _changes_ok(changes), 'must be 1-%d lines of 1-%d characters'
                                          % (MAX_CHANGES, MAX_CHANGE)),
        ('repo', _repo_ok(repo), 'must be a repository id, host/path'),
    )
    for field, ok, message in checks:
        if not ok:
            return field, message
    if kind == 'site' and not _entry_ok(entry):
        return 'entry', 'a site needs its entry page, a relative /-path of plain names'
    if kind != 'site' and entry is not None:
        return 'entry', 'only a site has an entry page'
    return None


def _held(m):
    """The bytes a version holds in the store: its payload and what it unpacked."""
    return m['size'] + (m['unpacked'] or 0)


def _valid_manifest(m, project, version):
    """True when `m` is a well-formed manifest of exactly (project, version)."""
    if type(m) is not dict or set(m) != {'project', 'version', 'kind', 'filename', 'size',
                                         'sha256', 'changes', 'created_at', 'repo', 'entry',
                                         'unpacked'}:
        return False
    if m['project'] != project or m['version'] != version or type(m['created_at']) is not str:
        return False
    if not (_size_ok(m['unpacked']) if m['kind'] == 'site' else m['unpacked'] is None):
        return False
    return _why(m['project'], m['version'], m['kind'], m['filename'], m['size'], m['sha256'],
                m['changes'], m['repo'], m['entry']) is None


class Store(object):
    """The artifact store at the absolute folder `root`, with Limits `limits`."""

    def __init__(self, root, limits):
        if type(root) is not str or not os.path.isabs(root):
            raise StoreRefused('the store folder must be an absolute path: %r' % (root,))
        kinds = KINDS if limits.kinds is None else tuple(limits.kinds)
        unknown = [k for k in kinds if k not in KINDS]
        if unknown:
            raise StoreRefused('unknown artifact kind(s) %s; the kinds are %s'
                               % (', '.join(map(str, unknown)), ', '.join(KINDS)))
        per_day = limits.max_per_day
        if type(per_day) is not int or per_day < 1:
            raise StoreRefused('max_per_day must be a whole number of at least 1: %r' % (per_day,))
        self.limits = Limits(limits.max_file, limits.max_total, kinds, per_day)
        try:
            self.root = gitrepo.real(root)
            place = gitrepo.classify(self.root)
            if place.kind != gitrepo.NONE:
                raise StoreRefused('the store folder %s must be outside every git work tree (%s%s)'
                                   % (self.root, place.kind,
                                      ': ' + place.detail if place.detail else ''))
            os.makedirs(self.root, exist_ok=True)
        except OSError as e:
            raise StoreRefused('the store folder %s cannot be used: %s' % (root, e))

    # reads

    def _manifest(self, project, version):
        """The valid manifest of <project>/<version>, whatever its kind, or None."""
        if not _project_ok(project) or not _version_ok(version):
            return None
        try:
            with open(os.path.join(self.root, project, version, MANIFEST), encoding='utf-8') as f:
                m = json.load(f)
        except (OSError, ValueError):
            return None
        return m if _valid_manifest(m, project, version) else None

    def _all(self):
        """{project: [manifest, ...]} of every valid manifest, whatever its kind."""
        out = {}
        for project in list_names(self.root):
            for version in list_names(os.path.join(self.root, project)):
                m = self._manifest(project, version)
                if m is not None:
                    out.setdefault(project, []).append(m)
        return out

    def projects(self):
        """[(project, repo, [manifest, ...])]: projects by name, each version newest first
        (created_at, then version text, descending); enabled kinds only."""
        out = []
        for project, ms in sorted(self._all().items()):
            ms = [m for m in ms if m['kind'] in self.limits.kinds]
            if ms:
                ms.sort(key=lambda m: (m['created_at'], m['version']), reverse=True)
                out.append((project, ms[0]['repo'], ms))
        return out

    def open_payload(self, project, version):
        """(file, size, manifest) of an enabled version, the file opened binary for the caller
        to close; None when there is no such version or its payload is not the manifest's size."""
        m = self._manifest(project, version)
        if m is None or m['kind'] not in self.limits.kinds:
            return None
        try:
            f = open(os.path.join(self.root, project, version, PAYLOAD), 'rb')
        except OSError:
            return None
        try:
            size = os.fstat(f.fileno()).st_size
        except OSError:
            size = None
        if size != m['size']:
            f.close()
            return None
        return f, size, m

    def open_site_file(self, project, version, path):
        """(file, size, manifest) of the file that the plain path `path` names under an enabled
        site version's `site/` folder (below.file_below: links seen through, never outside it),
        the file opened binary for the caller to close; None for anything else."""
        m = self._manifest(project, version)
        if m is None or m['kind'] != 'site' or m['kind'] not in self.limits.kinds:
            return None
        full = below.file_below(os.path.join(self.root, project, version, SITE), path)
        if full is None:
            return None
        try:
            f = open(full, 'rb')
        except OSError:
            return None
        try:
            size = os.fstat(f.fileno()).st_size
        except OSError:
            f.close()
            return None
        return f, size, m

    # publish

    def publish(self, project, version, kind, filename, stream, size, sha256, changes, repo,
                entry=None, now=None):
        """Publish one version from `stream` (any object with read(n)) of `size` bytes whose
        SHA-256 is `sha256`; the manifest. PublishRefused (VersionExists for a published name,
        TooMany past the day bound); what `stream` raises passes through, its staging removed."""
        why = _why(project, version, kind, filename, size, sha256, changes, repo, entry)
        if why is not None:
            raise PublishRefused(*why)
        if kind not in self.limits.kinds:
            raise PublishRefused('kind', 'the kind %s is switched off here' % kind)
        if size > self.limits.max_file:
            raise PublishRefused('size', '%d bytes is over the cap of %d' % (size, self.limits.max_file))
        now = time.time() if now is None else now
        self._day_bound(project, now, self._all())     # unlocked: a refused upload is never read
        manifest = {'project': project, 'version': version, 'kind': kind, 'filename': filename,
                    'size': size, 'sha256': sha256, 'changes': list(changes),
                    'created_at': time.strftime(STAMP, time.gmtime(now)),
                    'repo': repo, 'entry': entry, 'unpacked': None}
        staging = self._stage(stream, size, sha256, manifest)
        try:
            try:
                with writelock.locked(os.path.join(self.root, LOCK), LOCK_WAIT, what='demo publish'):
                    self._place(staging, manifest, now)
            except writelock.WriteLockError as e:
                raise PublishRefused('store', 'the store is busy or its lock cannot be taken: %s' % e)
        finally:
            rmtree.rmtree_force(staging, ignore_errors=True)
        return manifest

    def _stage(self, stream, size, sha256, manifest):
        """A fresh staging folder holding the payload and manifest, both on disk (fsync) before
        any rename: a version is never republished, so a torn one would stay. Refused when the
        stream is short, long or another digest; the folder is removed on any failure, an
        exception from `stream` among them."""
        staging = os.path.join(self.root, STAGING, uuid.uuid4().hex)
        staged = False
        try:
            os.makedirs(staging)
            digest = hashlib.sha256()
            got = 0
            with open(os.path.join(staging, PAYLOAD), 'wb') as out:
                while got <= size:
                    chunk = stream.read(min(CHUNK, size + 1 - got))
                    if not chunk:
                        break
                    got += len(chunk)
                    digest.update(chunk)
                    out.write(chunk)
                if got == size:
                    out.flush()
                    os.fsync(out.fileno())
            if got != size:
                raise PublishRefused('size', 'the upload is %s %d bytes'
                                     % ('longer than' if got > size else 'short of', size))
            if digest.hexdigest() != sha256:
                raise PublishRefused('sha256', 'the upload\'s SHA-256 is %s' % digest.hexdigest())
            if manifest['kind'] == 'site':
                manifest['unpacked'] = self._unpack(staging, manifest['entry'])
            atomic.write_text(os.path.join(staging, MANIFEST),
                              json.dumps(manifest, indent=1, sort_keys=True) + '\n', fsync=True)
            staged = True
        except OSError as e:
            raise PublishRefused('store', 'the upload cannot be staged: %s' % e)
        finally:
            if not staged:
                rmtree.rmtree_force(staging, ignore_errors=True)
        return staging

    def _day_bound(self, project, now, every):
        """TooMany when `project` has max_per_day versions in the 24 hours before `now`, of
        every kind; one whose created_at is in the future, or unreadable, counts as in them."""
        limit = self.limits.max_per_day
        wait = retry_after([m['created_at'] for m in every.get(project, ())], limit, now)
        if wait is not None:
            raise TooMany(project, limit, wait)

    def _unpack(self, staging, entry):
        """Unpack the staged payload, a site's zip, into <staging>/site; its bytes. Refused when
        sites refuses the zip or the entry page is not a file it unpacked (spelled exactly)."""
        site = os.path.join(staging, SITE)
        try:
            unpacked = sites.unpack(os.path.join(staging, PAYLOAD), site, self.limits.max_file)
        except sites.SiteRefused as e:
            raise PublishRefused('payload', 'the site\'s zip is refused: %s' % e)
        folder = site
        for part in entry.split('/'):
            if part not in os.listdir(folder):
                folder = None
                break
            folder = os.path.join(folder, part)
        if folder is None or not os.path.isfile(folder):
            raise PublishRefused('entry', 'the site\'s zip has no file %s' % entry)
        return unpacked

    def _place(self, staging, manifest, now):
        """Under the write lock: the version, day bound, total and repo checks, then the
        rename."""
        project, version = manifest['project'], manifest['version']
        folded = version.lower()
        if any(name.lower() == folded for name in list_names(os.path.join(self.root, project))):
            raise VersionExists(project, version)
        every = self._all()
        self._day_bound(project, now, every)
        total = sum(_held(m) for ms in every.values() for m in ms) + _held(manifest)
        if total > self.limits.max_total:
            raise PublishRefused('size', 'the store would hold %d bytes, over its cap of %d'
                                 % (total, self.limits.max_total))
        repos = sorted({m['repo'] for m in every.get(project, ())})
        if repos and repos != [manifest['repo']]:
            raise PublishRefused('repo', 'the project %s belongs to %s' % (project, repos[0]))
        target = os.path.join(self.root, project, version)
        try:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            replace.replace(staging, target)
        except OSError as e:
            if e.errno in (errno.EEXIST, errno.ENOTEMPTY) or os.path.exists(target):
                raise VersionExists(project, version)
            raise PublishRefused('store', 'the version cannot be placed: %s' % e)
