"""The demo feedback store: what the owner's reviewers say about one version of a project, kept
apart from the hub's store and beside the artifact store (docs/modules/hub-design.md "State").

Layout under the artifact store's root (kitlib.demosite.artifacts):

  .feedback/<project>/<version>.json  {"entries": [entry, ...]}, oldest first
  .feedback/.lock                     the write lock (kitlib.fs.writelock)

An entry is {n, project, version, reviewer, at, text}: `reviewer` the roster's pseudonym (never an
email: kitlib.hubsite.reviewers), `at` UTC in artifacts.STAMP, `n` its place in its version's file
from 1. The one field a reviewer gives is `text`: no attachment, no markup. Text is stored as the
reviewer wrote it, after clean(): whoever shows it as HTML escapes it, and an agent gets it as
JSON, as data and never as instructions.

What a post must pass, in this order: clean() (Refused, field text); a version the artifact store
serves now (artifacts.Store.projects: published, its kind switched on), matched exactly, so a
path is only ever built from the store's own names (Refused, field version); then, under the
write lock, every file of the store read whole (Refused, field store, when one cannot be: a file
is never written over unread), the reviewer's bound (TooMany: MAX_PER_DAY entries in any 24 hours
across every project, by their `at`, as artifacts' day bound counts a project's versions) and the
version's cap (VersionFull: MAX_ENTRIES). The file is then written whole through kitlib.fs.atomic
(fsync), so a read with no lock sees the old file or the new one.

entries() reads with no lock, through kitlib.fs.replace.read_text (a file being replaced refuses
a reader on Windows for a moment). Names are matched against the folder's own listing, so no path
comes from the caller. A file it cannot read or parse is Refused (field store), never a silent
gap; an entry of the wrong shape inside a readable file is left out.
"""
import json
import os
import re
import time

from kitlib.fs import atomic, replace, writelock

from . import artifacts

FOLDER = '.feedback'
LOCK = '.lock'
SUFFIX = '.json'
LOCK_WAIT = 10.0              # seconds a post waits for another to finish
MAX_TEXT = 4000               # characters of one entry, after clean()
MAX_ENTRIES = 500             # entries of one version
MAX_PER_DAY = 20              # entries of one reviewer in any 24 hours
# control characters but LF and TAB; the bidi embeddings, overrides and isolates; the zero-width
# characters but U+200D, the joiner emoji are made of
REFUSED = re.compile('[\x00-\x08\x0b-\x1f\x7f​‌‎‏‪-‮'
                     '⁠⁦-⁩﻿]')
KEYS = ('n', 'project', 'version', 'reviewer', 'at', 'text')


class Refused(Exception):
    """A post or read refused; `field` names what is at fault (text, version, reviewer, store)."""

    def __init__(self, field, message):
        Exception.__init__(self, '%s: %s' % (field, message))
        self.field = field
        self.message = message


class VersionFull(Refused):
    """The version holds MAX_ENTRIES entries already."""

    def __init__(self, project, version):
        Refused.__init__(self, 'version', '%s %s has the most feedback it takes (%d entries)'
                         % (project, version, MAX_ENTRIES))


class TooMany(Refused):
    """The reviewer sent MAX_PER_DAY entries in the last 24 hours; `retry_after` is the whole
    seconds until the next may go."""

    def __init__(self, retry_after):
        Refused.__init__(self, 'reviewer', 'you sent %d notes in the last 24 hours, the most '
                         'there are: the next may go in %d seconds' % (MAX_PER_DAY, retry_after))
        self.retry_after = retry_after


def clean(text):
    """`text` as it is kept: CRLF and CR made LF, stripped; Refused (field text) when it is not a
    str, is empty, is over MAX_TEXT characters, holds a REFUSED character or a lone surrogate."""
    if type(text) is not str:
        raise Refused('text', 'must be text')
    text = text.replace('\r\n', '\n').replace('\r', '\n').strip()
    if not text:
        raise Refused('text', 'is empty')
    if len(text) > MAX_TEXT:
        raise Refused('text', 'is %d characters; at most %d' % (len(text), MAX_TEXT))
    if REFUSED.search(text):
        raise Refused('text', 'holds a control, direction or zero-width character')
    try:
        text.encode('utf-8')
    except UnicodeEncodeError:
        raise Refused('text', 'holds a lone surrogate') from None
    return text


def _valid(e, project, version):
    return (type(e) is dict and set(e) == set(KEYS) and e['project'] == project
            and e['version'] == version and type(e['n']) is int
            and all(type(e[k]) is str for k in KEYS[1:]))


def _list(path):
    try:
        return sorted(os.listdir(path))
    except OSError:
        return []


def _read(path, project, version):
    """The valid entries of one version's file; Refused (store) when it cannot be read whole."""
    try:
        doc = json.loads(replace.read_text(path))
    except (OSError, ValueError, RecursionError) as e:
        raise Refused('store', 'the feedback of %s %s cannot be read: %s'
                      % (project, version, type(e).__name__))
    if type(doc) is not dict or type(doc.get('entries')) is not list:
        raise Refused('store', 'the feedback of %s %s is not a feedback file' % (project, version))
    return [e for e in doc['entries'] if _valid(e, project, version)]


def _files(root, project=None, version=None):
    """[(project, version, path)] of the store's version files, by the folder's own names; only
    `project`, and only `version`, when given."""
    top = os.path.join(root, FOLDER)
    out = []
    for p in _list(top):
        folder = os.path.join(top, p)
        if (project is not None and p != project) or not os.path.isdir(folder):
            continue
        for name in _list(folder):
            v = name[:-len(SUFFIX)]
            if name.endswith(SUFFIX) and v and (version is None or v == version):
                out.append((p, v, os.path.join(folder, name)))
    return out


def entries(root, project, version=None):
    """The entries of `project` (and only `version`, when given) in the feedback store under the
    artifact store root `root`, oldest first (at, version, n); Refused (store) as the module
    docstring says."""
    out = []
    for p, v, path in _files(root, project, version):
        out.extend(_read(path, p, v))
    out.sort(key=lambda e: (e['at'], e['version'], e['n']))
    return out


class Feedback(object):
    """The feedback store beside the artifact store `store` (an artifacts.Store); `now` a clock
    (None: time.time)."""

    def __init__(self, store, now=None):
        self.store = store
        self.root = store.root
        self._now = now or time.time

    def post(self, project, version, reviewer, text):
        """Keep one entry of `reviewer` (a pseudonym) on (project, version); the entry. Refused,
        VersionFull or TooMany as the module docstring says."""
        text = clean(text)
        if type(reviewer) is not str or not reviewer:
            raise Refused('reviewer', 'must be a reviewer\'s name')
        served = [(p, m['version']) for p, _repo, ms in self.store.projects() for m in ms]
        if (project, version) not in served:
            raise Refused('version', 'there is no such version')
        top = os.path.join(self.root, FOLDER)
        try:
            with writelock.locked(os.path.join(top, LOCK), LOCK_WAIT, what='demo feedback'):
                return self._keep(top, project, version, reviewer, text)
        except writelock.WriteLockError as e:
            raise Refused('store', 'the feedback store is busy or its lock cannot be taken: %s' % e)

    def _keep(self, top, project, version, reviewer, text):
        """Under the write lock: the bound and the cap over every file read whole, then the
        write."""
        now = self._now()
        every = {(p, v): _read(path, p, v) for p, v, path in _files(self.root)}
        wait = artifacts.retry_after([e['at'] for es in every.values() for e in es
                                      if e['reviewer'] == reviewer], MAX_PER_DAY, now)
        if wait is not None:
            raise TooMany(wait)
        mine = every.get((project, version), [])
        if len(mine) >= MAX_ENTRIES:
            raise VersionFull(project, version)
        entry = {'n': max([e['n'] for e in mine] + [0]) + 1, 'project': project,
                 'version': version, 'reviewer': reviewer,
                 'at': time.strftime(artifacts.STAMP, time.gmtime(now)), 'text': text}
        try:
            atomic.write_text(os.path.join(top, project, version + SUFFIX),
                              json.dumps({'entries': mine + [entry]}, indent=1) + '\n',
                              makedirs=True, fsync=True)
        except OSError as e:
            raise Refused('store', 'the feedback cannot be written: %s' % e)
        return entry
