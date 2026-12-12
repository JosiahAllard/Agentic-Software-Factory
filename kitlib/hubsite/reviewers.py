"""kitlib.hubsite.reviewers: the demo reviewer roster, the hub's inner gate to the demo listener.

  Roster(path)          the roster in the file `path` (FILE_NAME in the hub token folder), read
                        once; `note` is '' or why the file could not be read (it then starts
                        empty). find(email), emails(), listing(), add(email, projects),
                        remove(name), set_projects(name, projects).
  Reviewer(name, projects)  who a reviewer is to everything but the owner: a pseudonym and the
                        projects that reviewer may see (a frozenset). It holds no email.
  FILE_NAME, NAME, MAX_REVIEWERS, MAX_PROJECTS, MAX_BYTES

A project name is the artifact store's (kitlib.demosite.artifacts.PROJECT), so a roster names a
project the way the store files it.

A reviewer reaches the demo listener only through two locks: the demo's own Cloudflare Access
application (its email list, which the owner edits in Cloudflare) and this roster (which the
owner edits on the hub: kitlib.hubsite.apidemo). The roster maps each reviewer's email to a
pseudonym drawn here (NAME: chosen by nobody, so it cannot carry a real name) and to that
reviewer's projects. It is the one place a reviewer's email is kept on this machine: the file
lives in the hub token folder, machine-local, git-ignored and never synced, and only listing()
gives an email back, for the owner's own routes.

Emails are compared as kitlib.hubsite.access compares them (access.address). Every write is the
whole file through kitlib.fs.atomic (fsync, mode 0600 on Linux). remove() takes effect in
memory first and holds even when the write fails (the reviewer is refused from that moment;
the error says the removal lasts only until the hub restarts); add() and set_projects() write
first and change nothing in memory when the write fails. A missing file is an empty roster; a
file that cannot be read or does not hold a valid roster is an empty roster too, with `note`
saying so (fail closed: nobody gets in), and the owner's next add() writes over it.

A refused change raises kitlib.hubsite.store.HubError: invalid (a field, named), conflict (an
email already on the roster, a roster that is full), not_found (no such pseudonym), store (the
file could not be written). Its message never holds an email.
"""
import collections
import json
import re
import secrets
import threading

from kitlib.demosite.artifacts import PROJECT
from kitlib.fs import atomic

from .access import address
from .store import HubError

FILE_NAME = 'demo-reviewers.json'
MAX_REVIEWERS = 200
MAX_PROJECTS = 50                       # a reviewer's projects
MAX_BYTES = 1024 * 1024                 # a roster file larger than this is not read
NAME_ALPHABET = 'abcdefghijklmnopqrstuvwxyz234567'
NAME = re.compile(r'reviewer-[a-z2-7]{6}\Z')
_EMAIL = re.compile(r'[^@\s]+@[^@\s]+\Z')
DRAWS = 100                             # pseudonyms drawn before add() gives up
EMAIL_MAX = 320

UNREADABLE_NOTE = ('the demo reviewer list cannot be read (%s): it started empty, so no reviewer '
                   'gets in; the owner\'s next add on the hub writes over it')
SAVE_FAILED = 'the reviewer list could not be written (%s): nothing was changed'
REMOVE_UNSAVED = ('%s is removed and refused from now on, but the reviewer list could not be '
                  'written (%s): the removal lasts only until the hub restarts; remove it again '
                  'then')

Reviewer = collections.namedtuple('Reviewer', 'name projects')


def _draw():
    return 'reviewer-' + ''.join(secrets.choice(NAME_ALPHABET) for _ in range(6))


def _email(value):
    """`value` as the roster keeps an email (access.address); HubError invalid unless it is one
    address (some text, an @, some text, no white space)."""
    a = address(value) if isinstance(value, str) else ''
    if not a or len(a) > EMAIL_MAX or not _EMAIL.match(a):
        raise HubError('invalid', 'email is one email address (name@domain)', 'email')
    return a


def _projects(value):
    """`value` (a list of project names) as a frozenset; HubError invalid otherwise."""
    if not isinstance(value, list) or not all(isinstance(p, str) and PROJECT.fullmatch(p)
                                              for p in value):
        raise HubError('invalid', 'projects is a list of project names (lower-case letters, '
                       'digits and -, at most 64)', 'projects')
    out = frozenset(value)
    if len(out) > MAX_PROJECTS:
        raise HubError('invalid', 'a reviewer has at most %d projects' % MAX_PROJECTS,
                       'projects')
    return out


def _parse(text):
    """{name: (email, projects)} of a roster file's text; ValueError when it is not a roster."""
    obj = json.loads(text)
    rows = obj.get('reviewers') if isinstance(obj, dict) else None
    if not isinstance(rows, list) or len(rows) > MAX_REVIEWERS:
        raise ValueError('no reviewers list')
    out, seen = {}, set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'name', 'email', 'projects'}:
            raise ValueError('a row that is not a reviewer')
        name = row['name']
        if not isinstance(name, str) or not NAME.match(name) or name in out:
            raise ValueError('a bad or repeated name')
        try:
            email, projects = _email(row['email']), _projects(row['projects'])
        except HubError:
            raise ValueError('a bad email or project list')
        if email in seen:
            raise ValueError('a repeated email')
        seen.add(email)
        out[name] = (email, projects)
    return out


class Roster(object):
    """The roster in `path` (module docstring). Safe to share between threads."""

    def __init__(self, path):
        self.path = path
        self.note = ''
        self._lock = threading.Lock()
        self._rows = {}                 # name -> (email as access.address gives it, projects)
        try:
            with open(path, 'r', encoding='utf-8') as f:
                text = f.read(MAX_BYTES + 1)
        except FileNotFoundError:
            return
        except (OSError, ValueError) as e:
            self.note = UNREADABLE_NOTE % type(e).__name__
            return
        try:
            if len(text) > MAX_BYTES:
                raise ValueError('too large')
            self._rows = _parse(text)
        except (ValueError, RecursionError):        # json nested too deep is no roster either
            self.note = UNREADABLE_NOTE % 'not a reviewer list'

    def find(self, email):
        """The Reviewer whose email is `email` (compared as access.address), else None."""
        if not isinstance(email, str):
            return None
        want = address(email)
        with self._lock:
            for name, (have, projects) in self._rows.items():
                if have == want:
                    return Reviewer(name, projects)
        return None

    def emails(self):
        """Every reviewer's email, as a tuple (the demo gate's allow-list)."""
        with self._lock:
            return tuple(email for email, _ in self._rows.values())

    def listing(self):
        """[{name, email, projects}] sorted by name: the owner's view, emails included."""
        with self._lock:
            return [{'name': n, 'email': e, 'projects': sorted(p)}
                    for n, (e, p) in sorted(self._rows.items())]

    def add(self, email, projects):
        """The new reviewer's pseudonym. HubError invalid, conflict or store."""
        email, projects = _email(email), _projects(projects)
        with self._lock:
            if any(e == email for e, _ in self._rows.values()):
                raise HubError('conflict', 'that email is on the reviewer list already', 'email')
            if len(self._rows) >= MAX_REVIEWERS:
                raise HubError('conflict', 'the reviewer list is full (%d)' % MAX_REVIEWERS)
            for _ in range(DRAWS):
                name = _draw()
                if name not in self._rows:
                    break
            else:
                raise HubError('conflict', 'no free pseudonym could be drawn')
            rows = dict(self._rows)
            rows[name] = (email, projects)
            self._write(rows)
            self._rows = rows
            self.note = ''
        return name

    def set_projects(self, name, projects):
        """Set the projects of reviewer `name`. HubError invalid, not_found or store."""
        projects = _projects(projects)
        with self._lock:
            email = self._row(name)[0]
            rows = dict(self._rows)
            rows[name] = (email, projects)
            self._write(rows)
            self._rows = rows

    def remove(self, name):
        """Remove reviewer `name`, in memory first. HubError not_found, or store when the file
        could not be written (the removal then holds until the hub restarts)."""
        with self._lock:
            self._row(name)
            rows = dict(self._rows)
            del rows[name]
            self._rows = rows
            try:
                self._save(rows)
            except OSError as e:
                raise HubError('store', REMOVE_UNSAVED % (name, type(e).__name__))

    def _row(self, name):
        row = self._rows.get(name) if isinstance(name, str) else None
        if row is None:
            raise HubError('not_found', 'there is no reviewer of that name', 'name')
        return row

    def _save(self, rows):
        text = json.dumps({'reviewers': [{'name': n, 'email': e, 'projects': sorted(p)}
                                         for n, (e, p) in sorted(rows.items())]},
                          indent=1, sort_keys=True) + '\n'
        atomic.write_text(self.path, text, fsync=True)

    def _write(self, rows):
        """_save, its OSError a HubError store naming the error's class (never the path)."""
        try:
            self._save(rows)
        except OSError as e:
            raise HubError('store', SAVE_FAILED % type(e).__name__)
