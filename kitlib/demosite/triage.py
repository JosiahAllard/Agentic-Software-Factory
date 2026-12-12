"""The demo feedback's triage marks: what the coordinator of a project's repo made of each entry
(docs/hub-mcp.md "Demo versions"; docs/modules/hub-design.md "State").

Layout, beside the version's entries in the feedback store (kitlib.demosite.feedback):

  .feedback/<project>/<version>.triage   {"marks": [mark, ...]}, in the order they were made

The name never ends in feedback.SUFFIX, so the feedback store never reads it as a version. A mark
is {n, at, by, outcome, ref, page, note}: `n` the entry's number in its version; `at` UTC in
artifacts.STAMP; `by` the repo name of the coordinator that triaged it; `outcome` one of
OUTCOMES: `fix` (a bug the coordinator fixes without a question: `ref` its record id), `ask` (a
feature or gameplay change, asked on the hub: `ref` the question's id; a record only once the
owner answers), `none` (no action: `note` says why); `page` the id of the hub page that quotes the
entry, the link back to it. An entry is marked once and its mark never changes; the entries
themselves are never edited.

mark() writes under the feedback store's own write lock, reading the version's entries and marks
whole first, and through kitlib.fs.atomic (fsync). Paths are built only from the folder's own
names (feedback._files), never from the caller's. annotated(), untriaged() and counts() (each
project's untriaged and total, the demo-feedback job's view, handed it by the server) read with no lock,
as feedback.entries does. Every refusal is a feedback.Refused naming its field (version, n,
outcome, ref, page, note, by, store).
"""
import json
import os
import time

from kitlib.fs import atomic, replace, writelock

from . import artifacts, feedback

SUFFIX = '.triage'
OUTCOMES = ('fix', 'ask', 'none')
MAX_FIELD = 200               # characters of by, ref and page
MAX_NOTE = 1000               # characters of a note
MAX_MARK = 500                # entries one mark call takes (feedback.MAX_ENTRIES)
KEYS = ('n', 'at', 'by', 'outcome', 'ref', 'page', 'note')


def _path(entries_path):
    return entries_path[:-len(feedback.SUFFIX)] + SUFFIX


def _valid(m):
    return (type(m) is dict and set(m) == set(KEYS) and type(m['n']) is int
            and all(type(m[k]) is str for k in KEYS[1:]))


def _marks(path, project, version):
    """{n: mark} of one version's marks file; {} when there is none; Refused (store) when it
    cannot be read whole."""
    try:
        doc = json.loads(replace.read_text(path))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError) as e:
        raise feedback.Refused('store', 'the triage of %s %s cannot be read: %s'
                               % (project, version, type(e).__name__))
    if type(doc) is not dict or type(doc.get('marks')) is not list:
        raise feedback.Refused('store', 'the triage of %s %s is not a triage file'
                               % (project, version))
    return {m['n']: m for m in doc['marks'] if _valid(m)}


def _text(field, value, cap, required=True):
    """`value` stripped; Refused (field) when it is not a str, is over `cap` characters, holds a
    control character but LF and TAB (feedback.REFUSED), or is empty while `required`."""
    if type(value) is not str:
        raise feedback.Refused(field, 'must be text')
    value = value.strip()
    if required and not value:
        raise feedback.Refused(field, 'is empty')
    if len(value) > cap:
        raise feedback.Refused(field, 'is %d characters; at most %d' % (len(value), cap))
    if feedback.REFUSED.search(value) or (field != 'note' and '\n' in value):
        raise feedback.Refused(field, 'holds a control, direction or zero-width character')
    return value


def annotated(root, project, version=None):
    """The entries of `project` (and only `version`, when given) as feedback.entries gives them,
    each with `triage`, its mark or None; Refused (store) when a file cannot be read whole."""
    marks = {v: _marks(_path(path), p, v) for p, v, path in feedback._files(root, project, version)}
    return [dict(e, triage=marks.get(e['version'], {}).get(e['n']))
            for e in feedback.entries(root, project, version)]


def counts(store):
    """[(project, repo_id, untriaged, total, problem)] of each project `store` serves
    (artifacts.Store.projects): its entries not yet marked and all its entries, problem None; a
    project whose feedback or marks cannot be read is (project, repo_id, None, None, the
    Refused's message). Reads only, with no lock."""
    out = []
    for project, repo_id, _versions in store.projects():
        try:
            entries = annotated(store.root, project)
        except feedback.Refused as e:
            out.append((project, repo_id, None, None, e.message))
            continue
        out.append((project, repo_id, sum(1 for e in entries if e['triage'] is None),
                    len(entries), None))
    return out


def untriaged(root, project, version=None):
    """annotated()'s entries that have no mark yet."""
    return [e for e in annotated(root, project, version) if e['triage'] is None]


def mark(store, project, version, ns, outcome, ref, page, note, by, now=None):
    """Mark the entries numbered `ns` of (project, version) in the feedback store beside `store`
    (an artifacts.Store); the marks written, in the order of `ns`. Refused as the module
    docstring says: n when ns is not a non-empty list of distinct entry numbers of that version,
    or one of them is marked already; ref empty for fix or ask; note empty for none."""
    if type(project) is not str or type(version) is not str or not project or not version:
        raise feedback.Refused('version', 'project and version must be names')
    if (type(ns) is not list or not ns or len(ns) > MAX_MARK
            or any(type(n) is not int for n in ns) or len(set(ns)) != len(ns)):
        raise feedback.Refused('n', 'must be a list of distinct entry numbers, at most %d'
                               % MAX_MARK)
    if outcome not in OUTCOMES:
        raise feedback.Refused('outcome', 'must be one of %s' % ', '.join(OUTCOMES))
    ref = _text('ref', ref, MAX_FIELD, outcome != 'none')
    page = _text('page', page, MAX_FIELD)
    note = _text('note', note, MAX_NOTE, outcome == 'none')
    by = _text('by', by, MAX_FIELD)
    top = os.path.join(store.root, feedback.FOLDER)
    try:
        with writelock.locked(os.path.join(top, feedback.LOCK), feedback.LOCK_WAIT,
                              what='demo feedback'):
            files = feedback._files(store.root, project, version)
            if not files:
                raise feedback.Refused('version', 'there is no feedback on %s %s'
                                       % (project, version))
            p, v, path = files[0]
            have = {e['n'] for e in feedback._read(path, p, v)}
            marks = _marks(_path(path), p, v)
            for n in ns:
                if n not in have:
                    raise feedback.Refused('n', '%s %s has no entry %d' % (p, v, n))
                if n in marks:
                    raise feedback.Refused('n', 'entry %d of %s %s is triaged already'
                                           % (n, p, v))
            at = time.strftime(artifacts.STAMP, time.gmtime(time.time() if now is None
                                                            else now))
            made = [{'n': n, 'at': at, 'by': by, 'outcome': outcome, 'ref': ref, 'page': page,
                     'note': note} for n in ns]
            try:
                atomic.write_text(_path(path), json.dumps(
                    {'marks': list(marks.values()) + made}, indent=1) + '\n', fsync=True)
            except OSError as e:
                raise feedback.Refused('store', 'the triage cannot be written: %s' % e)
            return made
    except writelock.WriteLockError as e:
        raise feedback.Refused('store', 'the feedback store is busy or its lock cannot be '
                               'taken: %s' % e)
