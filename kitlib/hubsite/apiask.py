"""kitlib.hubsite.apiask: the question handlers that list, ask, edit and withdraw a question. The
filing handlers (answer, file, log, done) stay in kitlib.hubsite.api, which
re-exports every name here."""
from kitlib import hubvalidate

from .apibase import (OWNER, _fields, _invalid, _pin, _session_from, _text, _typed, _via)
from .apipark import _park_now, _unpark_now
from . import attachments
from .apirecord import _bound, _creator, _still_open, _withdrawn


def questions_list(api, req):
    return {'items': api.items('questions', req, since=True)}


def _class(b, bound):
    """Check b's `class` for a question that is `bound` to a record or not, once the fields it
    ends with are known: refused `invalid`, field `class`, for a class on a bound question, a
    class not in QUESTION_CLASSES, and no class on an unbound one."""
    given = b.get('class')
    if bound:
        if given is not None:
            raise _invalid('a question bound to a record takes no class: its answer is filed '
                           'into the record', 'class')
        return
    if given is None:
        raise _invalid('a question needs --record REPO:ID or --class %s (one bound to no '
                       'record says what kind it is)' % '|'.join(hubvalidate.QUESTION_CLASSES), 'class')
    if given not in hubvalidate.QUESTION_CLASSES:
        raise _invalid('class is one of %s, not %s' % (', '.join(hubvalidate.QUESTION_CLASSES),
                                                      ascii(given)), 'class')


def questions_add(api, req):
    """A new open question: `record` (the backlog record its answer is filed into) or `class`
    (_class) is required. A bound question parks its record (park_item: blocked on the owner
    until it is answered), off the request when the server runs it later. A class-only question
    whose `refs` name a record pulled in a configured repository is stored, with a warning that
    the record goes on unparked (_pulled_refs). Its `attachments` are bound as it is written,
    and a local file its title, context or options name unattached is a warning
    (attachments.add)."""
    b = _fields(req, ('repo', 'from', 'title', 'context', 'options', 'recommended', 'refs',
                      'urgent', 'story', 'record', 'class', 'attachments'), required=('title',))
    for name in ('repo', 'from', 'title', 'context', 'story'):
        _text(b, name)
    # the session the answer goes back to: a launcher session key, read now; required
    b['from'] = _session_from(api, (b.get('from') or '').strip(), 'a question')
    _typed(b, 'options', (list,), 'a list of {label, description}')
    _class(b, 'record' in b)
    if 'record' in b:               # checked last: the one part that reads a backlog
        b['record'] = _bound(api, b['record'])
    b.setdefault('options', [])
    b.update(status='open', asked_at=api.clock())
    texts = [('title', b['title']), ('context', b.get('context'))] + [
        ('options', o.get(k)) for o in b['options'] if isinstance(o, dict)
        for k in ('label', 'description')]
    out = attachments.add(api, 'questions', b, req, texts)
    if 'record' in b:
        return _park_now(api, out['id'], out, _via(req))
    for rid in _pulled_refs(api, b.get('refs')):
        out['warnings'].append({
            'level': hubvalidate.WARN, 'rel': 'questions/%s' % out['id'], 'field': 'refs',
            'code': 'refs-pulled-record',
            'message': 'refs name pulled record %s: ask with --record so the hub parks it' % rid})
    return out

def _pulled_refs(api, refs):
    """The refs (`ID` or `repo:ID`) of a class-only question that name a record pulled in a
    configured repository, read from the backlog view's held answer: [record id]. Empty when the
    view is missing or fails: a warning only, never a refusal."""
    names = [r.strip() for r in (refs if isinstance(refs, list) else [])
             if isinstance(r, str) and r.strip()]
    if not names:
        return []
    try:
        entries = api._view('backlog')()
    except Exception:               # noqa: BLE001 - no backlog read: no warning
        return []
    pulled = set()
    for e in entries if isinstance(entries, list) else []:
        repo = str(e.get('repo') or '').lower() if isinstance(e, dict) else ''
        for i in (e.get('items') or []) if isinstance(e, dict) else []:
            if isinstance(i, dict) and i.get('s') == 'pulled' and isinstance(i.get('id'), str):
                pulled.add(i['id'])
                pulled.add('%s:%s' % (repo, i['id'].lower()))
    out = []
    for r in names:
        rid = r.rpartition(':')[2]
        if (r in pulled or r.lower() in pulled) and rid not in out:
            out.append(rid)
    return out


def questions_edit(api, req):
    names = ('title', 'context', 'options', 'recommended', 'refs', 'urgent', 'record', 'class')
    # record null or "" clears the binding
    b = _fields(req, names + ('from', 'if_version'), required=('from',), flags=('urgent',),
                blank=('record',))
    _pin(b, required=True)
    for name in ('from', 'title', 'context'):
        _text(b, name)
    _typed(b, 'options', (list,), 'a list of {label, description}')
    changes = {k: v for k, v in b.items() if k not in ('from', 'if_version')}
    if not changes:
        raise _invalid('give at least one of %s to change' % ', '.join(names), 'body')
    if 'title' in changes and not changes['title'].strip():
        raise _invalid('title cannot be made empty', 'title')
    doc_id = req.params['id']
    d = api.doc('questions', doc_id, b)
    _creator(b, doc_id, d, 'edit')
    _still_open(doc_id, d, 'edited')
    if changes.get('record') == '':
        changes['record'] = None
    if 'record' in changes or 'class' in changes:
        # what the question ends with: bound and classless, or unbound with a class (_class);
        # an edit of neither leaves a question asked before classes as it is
        record = changes['record'] if 'record' in changes else d.get('record')
        if record:
            _class(changes, True)
            changes['class'] = None
        else:
            _class({'class': changes['class'] if 'class' in changes else d.get('class')}, False)
    if changes.get('record'):       # only once the asker and the status passed: no git before
        changes['record'] = _bound(api, changes['record'])
    old = d.get('record') if isinstance(d.get('record'), dict) else None
    moved = 'record' in changes and changes['record'] != old
    if moved and d.get('park') is not None:
        changes['park'] = None      # parked afresh on the record it is bound to now
    out = api.change('questions', doc_id, d, changes, req, {'status': 'open'})
    if moved:
        # the old record's line goes (the last one unblocks it: `ask withdrawn`), the new one's
        # park follows; each reads the question as it is when it runs
        _unpark_now(api, doc_id, old, out)
        if changes['record']:
            _park_now(api, doc_id, out, _via(req))
    return out


def questions_delete(api, req):
    owner = req.role == OWNER
    b = _fields(req, ('if_version',) if owner else ('from', 'if_version'),
                required=() if owner else ('from',))
    _pin(b, required=not owner)
    _text(b, 'from')
    doc_id = req.params['id']
    d = api.doc('questions', doc_id, b)
    if not owner:
        _creator(b, doc_id, d, 'withdraw')
    _still_open(doc_id, d, 'withdrawn')
    out = _withdrawn(api, 'questions', doc_id, d)
    # the ask is gone, so the record it parked no longer waits on it (`ask withdrawn` when it was
    # the last); an expiry, were there one, would keep the block (there is none for questions)
    return _unpark_now(api, doc_id, d.get('record'), out)
