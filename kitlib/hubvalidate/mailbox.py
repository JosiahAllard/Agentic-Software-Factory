"""Hub mailbox rules (docs/modules/hub-design.md): the canonical message id, the status projection
and the validity of a listing cursor. Pure logic: nothing here prints, reads a file or calls the hub,
and nothing imports kitlib.hubsite.

  message_id(sender, client_id) -> 'mail-' + the SHA-256 of the canonical JSON [sender, client_id]
  is_expired(expires_at, now)   the one expiry predicate: open while now < expires_at, expired once
                                expires_at <= now (the reply and ack admission of the api reuse it)
  status(msg, now, answered)    the projected status, one of PROJECTED_STATUSES; never stored
  order_key(created_at, id)     the listing order: a fixed-width UTC time string, then the id
  encode_cursor(...)            a continuation token for a listing
  check_cursor(token, query, revision, now) -> ('page', last) | ('reset', None)

Every datetime is timezone-aware; a naive one, or text where a datetime is expected, is a
MailboxError naming the field. The caller parses the store's timestamps. Only the strings of a
cursor are parsed here, and only in the one TIME form: YYYY-MM-DDTHH:MM:SS.ffffffZ, UTC, six digits.
That form sorts chronologically, which the store's local-offset strings do not.
"""
import base64
import datetime
import hashlib
import json
import re

PROJECTED_STATUSES = ('queued', 'delivered', 'read', 'answered', 'expired')
MAX_CURSOR = 1024           # the longest token check_cursor decodes, characters

_TIME_FORMAT = '%Y-%m-%dT%H:%M:%S.%fZ'
# ASCII digits and fullmatch: \d matches other scripts' digits and $ matches before a newline
_TIME_RE = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z')
_ID_RE = re.compile(r'mail-[0-9a-f]{64}')
_TOKEN_RE = re.compile(r'[A-Za-z0-9_-]+')
_CURSOR_KEYS = {'v', 'q', 'rev', 'at', 'until', 'last'}
_CURSOR_VERSION = 1


class MailboxError(ValueError):
    """A value that is not what the mailbox rules take; field names it."""

    def __init__(self, message, field):
        ValueError.__init__(self, message)
        self.field = field


def _aware(field, v):
    if not isinstance(v, datetime.datetime) or v.tzinfo is None or v.utcoffset() is None:
        raise MailboxError('%s is a timezone-aware datetime, not %r' % (field, v), field)
    return v


def _time_text(field, dt):
    """dt as a UTC TIME string; MailboxError when its UTC year is outside 1000-9999 (strftime would
    issue an unpadded year, or the conversion overflows)."""
    try:
        utc = _aware(field, dt).astimezone(datetime.timezone.utc)
    except OverflowError:
        utc = None
    if utc is None or not 1000 <= utc.year <= 9999:
        raise MailboxError('%s is a time in the years 1000-9999 (UTC), not %r' % (field, dt), field)
    return utc.strftime(_TIME_FORMAT)


def _parse_time(field, s):
    """The aware UTC datetime of a cursor time string; MailboxError unless it is in the TIME form."""
    if not isinstance(s, str) or not _TIME_RE.fullmatch(s):
        raise MailboxError('%s is a UTC time like 2026-01-02T03:04:05.000006Z, not %r' % (field, s),
                           field)
    try:
        return datetime.datetime.strptime(s, _TIME_FORMAT).replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        raise MailboxError('%s is not a real time: %r' % (field, s), field)


def _last(field, v):
    """v when it is None or an order_key pair (TIME text, mail- id), else MailboxError."""
    if v is None:
        return None
    if not (isinstance(v, (list, tuple)) and len(v) == 2):
        raise MailboxError('%s is None or a [time, id] pair' % field, field)
    _parse_time(field, v[0])
    if not isinstance(v[1], str) or not _ID_RE.fullmatch(v[1]):
        raise MailboxError('%s holds an id that is not a mail- id: %r' % (field, v[1]), field)
    return (v[0], v[1])


def _int(field, v):
    if type(v) is not int:
        raise MailboxError('%s is a whole number, not %r' % (field, v), field)
    return v


def message_id(sender, client_id):
    """The id of the message `client_id` of `sender`: mail- and the SHA-256 (hex) of the canonical
    JSON [sender, client_id]. The same pair always gives the same id, so a retry finds its message.
    MailboxError when either is not a non-empty string."""
    for field, v in (('sender', sender), ('client_id', client_id)):
        if not isinstance(v, str) or not v:
            raise MailboxError('%s is a non-empty string, not %r' % (field, v), field)
    canon = json.dumps([sender, client_id], separators=(',', ':'), ensure_ascii=True)
    return 'mail-' + hashlib.sha256(canon.encode('utf-8')).hexdigest()


def is_expired(expires_at, now):
    """The one expiry predicate: open while now < expires_at, expired once expires_at <= now."""
    return _aware('expires_at', expires_at) <= _aware('now', now)


def status(msg, now, answered=False):
    """The projected status of msg (a mapping with expires_at, and delivered_at and read_at, each
    an aware datetime or None); `answered` is the caller's fact that a valid reply exists. First
    match wins: answered (terminal, even past its own expiry, and needing no receipt stamp);
    expired (the deadline reached with no answer, even when read); read; delivered (a read message
    is delivered too); queued. Nothing is written: read_at stays as stored. MailboxError for a
    message with no expires_at or a naive time."""
    expires_at = msg.get('expires_at')
    if expires_at is None:
        raise MailboxError('the message has no expires_at', 'expires_at')
    expired = is_expired(expires_at, now)
    stamps = {k: msg.get(k) for k in ('delivered_at', 'read_at')}
    for k, v in stamps.items():
        if v is not None:
            _aware(k, v)
    if answered:
        return 'answered'
    if expired:
        return 'expired'
    if stamps['read_at'] is not None:
        return 'read'
    if stamps['delivered_at'] is not None:
        return 'delivered'
    return 'queued'


def order_key(created_at, msg_id):
    """(created_at as a UTC TIME string, msg_id): listings order by it, and a cursor's `last` is
    one. The strings are fixed-width UTC, so they sort chronologically."""
    if not isinstance(msg_id, str) or not msg_id:
        raise MailboxError('id is a non-empty string, not %r' % (msg_id,), 'id')
    return (_time_text('created_at', created_at), msg_id)


def encode_cursor(query, revision, observed_at, valid_until, last):
    """The token that continues a listing: `query` (a dict of JSON values naming the key, direction,
    id and status scope), the store `revision` (an int) and `observed_at` (an aware datetime) the page was read
    at, `valid_until` (the nearest relevant future expiry, an aware datetime, or None) and `last` (the
    order_key of the last row sent, or None on a first page). Urlsafe base64 of compact JSON, padding
    stripped. MailboxError for any other type."""
    if not isinstance(query, dict):
        raise MailboxError('query is a dict', 'query')
    doc = {'v': _CURSOR_VERSION, 'q': query, 'rev': _int('revision', revision),
           'at': _time_text('observed_at', observed_at),
           'until': None if valid_until is None else _time_text('valid_until', valid_until),
           'last': _last('last', last)}
    try:
        raw = json.dumps(doc, separators=(',', ':'), sort_keys=True, allow_nan=False)
    except (TypeError, ValueError):
        raise MailboxError('query holds a value that is not JSON', 'query')
    token = base64.urlsafe_b64encode(raw.encode('utf-8')).decode('ascii').rstrip('=')
    if len(token) > MAX_CURSOR:
        raise MailboxError('the cursor would be %d characters, more than %d: the query is too '
                           'long' % (len(token), MAX_CURSOR), 'query')
    return token


def _decode(token):
    if not isinstance(token, str) or not 0 < len(token) <= MAX_CURSOR \
            or not _TOKEN_RE.fullmatch(token) or len(token) % 4 == 1:
        raise MailboxError('the cursor is not a token this server issued', 'cursor')
    try:
        raw = base64.urlsafe_b64decode(token + '=' * (-len(token) % 4))
        if base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=') != token:
            raise ValueError('non-canonical base64')   # trailing bits that re-encode differently
        doc = json.loads(raw.decode('utf-8'))
    except ValueError:
        raise MailboxError('the cursor is not a token this server issued', 'cursor')
    if not isinstance(doc, dict) or set(doc) != _CURSOR_KEYS:
        raise MailboxError('the cursor is not a token this server issued', 'cursor')
    return doc


def check_cursor(token, query, revision, now):
    """('page', last) when token continues the listing of `query` (continue after the order_key
    `last`, None for the start), or ('reset', None) when it no longer can: the store revision is
    not the one it was read at (any write, even an unrelated one), `now` is at or past its
    valid_until (a status changed with no write), or `now` is before its observed_at (the clock
    went back). The caller then restarts the first page and de-duplicates by message id.
    MailboxError (field cursor) for a token that is oversize, not urlsafe base64 without padding,
    not a JSON object of the six fields, of another version, mistyped, or made for another query:
    never read as some other traversal.

    The fields are client-editable. Tampering can force a reset, or skip or repeat rows of the
    caller's own query; it cannot widen the key scope (the query is compared with the request's own),
    reveal other rows or grant access, and the revision and time are judged against the server's own
    store and clock. A cursor is continuation state, never authority. The comparison of `query`
    assumes JSON-equal values (lists, not tuples): the token round-trips through JSON."""
    _aware('now', now)
    doc = _decode(token)
    try:
        if doc['v'] != _CURSOR_VERSION or type(doc['v']) is not int:
            raise MailboxError('the cursor is of another version', 'cursor')
        rev = _int('cursor', doc['rev'])
        at = _parse_time('cursor', doc['at'])
        until = None if doc['until'] is None else _parse_time('cursor', doc['until'])
        last = _last('cursor', doc['last'])
    except MailboxError as e:
        raise MailboxError('the cursor is not a token this server issued: %s' % e, 'cursor')
    if doc['q'] != query:
        raise MailboxError('the cursor belongs to another query', 'cursor')
    if revision != rev or (until is not None and is_expired(until, now)) or now < at:
        return 'reset', None
    return 'page', last
