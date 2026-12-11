"""Codex only: the design review reader (docs/new-host.md `agent_review`, its contract and the default
host's reader; ADAPTER.agent_review(), hosts.codex.adapter.host): what a Codex agent's rollout says of
it, for a design review publish (tools/verdict.py design, the kit-coord tool design_review_publish;
kitlib.landing.verdicts.design_said judges the answer).

Codex writes each thread's rollout to `<codex home>/sessions/YYYY/MM/DD/rollout-<time>-<thread
id>.jsonl`, compressed as `.jsonl.zst` (every one of the 218 on the kit machine on 2026-12-02;
the layout optional/bridge/hosts/codex/context.py `_walk` reads). Its first record is
`{"type": "session_meta", "payload": {...}}`: the thread `id`, `thread_source` ("subagent" for a
spawned child) and, on a spawned child only, `agent_role` and `source.subagent.thread_spawn`
naming the same role (the provenance hosts.codex.adapter.runtime `_parent` checks over the
app-server). Each turn ends with an `event_msg` record whose payload is `{"type": "task_complete",
"last_agent_message": <the turn's final reply>}`: the last one is the agent's final report.

The Codex home is CODEX_HOME, else `<home>/.codex`, else the user's: the default host's
order for its config folder, so the guard (which passes `home`) and verdict.py (which passes none) read one
folder. Only `sessions/` is searched: an archived rollout reads as none. JSON is parsed only for
the first record and the lines holding `"task_complete"` (the hook's deadline). A rollout still
being written can end in a partial zstd frame: it reads as unreadable, refused, until the thread
closes it. Nothing here prints or writes.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
import fnmatch
import glob
import io
import json
import os
import re
import stat

THREAD_ID_RE = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')
PLAIN, ZST = '.jsonl', '.jsonl.zst'
TASK_COMPLETE = '"task_complete"'
BAD = (OSError, ValueError, RecursionError)     # a read or a parse that failed (UnicodeDecodeError is a ValueError)


def is_thread_id(text):
    """True when `text` is a Codex thread id (THREAD_ID_RE). Pure."""
    return isinstance(text, str) and bool(THREAD_ID_RE.match(text))


def codex_home(environ=None, home=None):
    """CODEX_HOME in `environ` (default os.environ), else `<home>/.codex`, else the user's ~/.codex."""
    from hosts.codex.adapter import plugin_copy
    env = os.environ if environ is None else environ
    return plugin_copy.codex_home(None if env.get('CODEX_HOME') else home, env)


def rollouts(thread_id, environ=None, home=None):
    """Every rollout file named for `thread_id` (a thread id) under the Codex home's sessions/."""
    root = os.path.join(codex_home(environ, home), 'sessions')
    return sorted(p for ext in (PLAIN, ZST)
                  for p in glob.glob(os.path.join(root, '*', '*', '*', 'rollout-*-%s%s' % (thread_id, ext))))


def _physical_rollouts(thread_id, environ=None, home=None):
    """The code-review lookup: each rollout named for `thread_id` under the real sessions/ folder,
    as (path, parent folder identities, file stamp). Only physical folders are walked and a match
    must be one physical file (_Ineligible otherwise); a folder I/O error raises, where glob would
    hide it as absence."""
    root = os.path.join(os.path.realpath(codex_home(environ, home)), 'sessions')
    names = ['rollout-*-%s%s' % (thread_id, ext) for ext in (PLAIN, ZST)]

    def walk(folder, folder_stat, depth, parents):
        # A sibling rollout can change directory times without replacing the directory.
        parents += ((folder_stat.st_dev, folder_stat.st_ino),)
        with os.scandir(folder) as entries:
            for entry in entries:
                if depth:
                    if not re.fullmatch(r'[0-9]{4}' if depth == 3 else r'[0-9]{2}', entry.name):
                        continue
                    child = os.lstat(entry.path)
                    if stat.S_ISDIR(child.st_mode) and not _reparse(child):
                        yield from walk(entry.path, child, depth - 1, parents)
                elif any(fnmatch.fnmatchcase(entry.name, name) for name in names):
                    child = os.lstat(entry.path)
                    if not _physical_file(child):
                        raise _Ineligible('rollout is not a physical session file')
                    real = os.path.realpath(entry.path, strict=True)
                    if os.path.normcase(real) != os.path.normcase(entry.path):
                        raise _Ineligible('rollout is not a physical session file')
                    yield entry.path, parents, _identity(child)
    try:
        top = os.lstat(root)
    except FileNotFoundError:
        return []
    if not stat.S_ISDIR(top.st_mode) or _reparse(top):
        raise _Ineligible('sessions root is not a physical directory')
    return sorted(walk(root, top, 3, ()))


def _scan(f):
    """(session_meta payload, final report) of the open rollout `f`: the report is the last
    task_complete's last_agent_message, '' when none. ValueError when the first record is no
    session_meta or a line holding TASK_COMPLETE does not parse (a cut last line is refused, as a
    partial zstd frame is)."""
    rec = json.loads(f.readline())
    meta = rec.get('payload') if isinstance(rec, dict) and rec.get('type') == 'session_meta' else None
    if not isinstance(meta, dict):
        raise ValueError('no session_meta first')
    report = ''
    for line in f:
        if TASK_COMPLETE not in line:
            continue
        rec = json.loads(line)
        got = rec.get('payload') if isinstance(rec, dict) else None
        if (isinstance(got, dict) and got.get('type') == 'task_complete'
                and isinstance(got.get('last_agent_message'), str)):
            report = got['last_agent_message']
    return meta, report


@contextmanager
def _open_text(raw, path):
    if path.endswith(ZST):
        from compression import zstd
        try:
            with zstd.open(raw, 'rt', encoding='utf-8') as f:
                yield f
        except zstd.ZstdError as exc:
            raise ValueError('invalid compressed rollout') from exc
    else:
        with io.TextIOWrapper(raw, encoding='utf-8') as f:
            yield f


def _read(path):
    """_scan of the rollout `path`, or None when it cannot be read: a plain one's OSError or parse
    error; a compressed one's too, or no compression.zstd (Python before 3.14), a ZstdError or an
    EOFError (a partial frame)."""
    try:
        with open(path, 'rb') as raw, _open_text(raw, path) as f:
            return _scan(f)
    except (ImportError, EOFError) + BAD:
        return None


def _agent_type(meta):
    """The kit role a spawned child's session_meta `meta` names (kit-analyst: analyst): only when
    thread_source is "subagent" and source.subagent.thread_spawn.agent_role is its agent_role;
    None otherwise, or when that role is no kit role."""
    role = meta.get('agent_role')
    source = meta.get('source')
    sub = source.get('subagent') if isinstance(source, dict) else None
    spawn = sub.get('thread_spawn') if isinstance(sub, dict) else None
    if (meta.get('thread_source') != 'subagent' or not isinstance(role, str) or not isinstance(spawn, dict)
            or spawn.get('agent_role') != role):
        return None
    from hosts.codex.adapter import kit
    try:
        return kit.native_role(role)
    except ValueError:
        return None


def agent_review(agent_id, environ=None, home=None):
    """The design review reader: None when `agent_id` is not a Codex thread id; `(False, None,
    None)` when no rollout of it is found; `(True, None, None)` when the one found cannot be read,
    is not that thread's, or more than one is found (fail closed); else `(True, type, report)`,
    `type` its kit role (_agent_type, None when it shows none) and `report` its final report."""
    rid = agent_id.strip() if isinstance(agent_id, str) else agent_id
    if not is_thread_id(rid):
        return None
    found = rollouts(rid, environ, home)
    if not found:
        return (False, None, None)
    got = _read(found[0]) if len(found) == 1 else None
    if got is None or got[0].get('id') != rid:
        return (True, None, None)
    return (True, _agent_type(got[0]), got[1])


@dataclass(frozen=True)
class CodeReview:
    status: str
    reason: str = ''
    unavailable: bool = False
    role: str = ''
    native_role: str = ''
    models: tuple = ()
    turn: str = ''
    effort: str = ''
    report: str = ''

    def model_result(self):
        return None if self.status == 'invalid' else list(self.models)

    def verdict_result(self):
        from kitlib.landing.verdicts import UNREAD, report_verdict
        if self.status == 'invalid':
            return None
        if self.status == 'missing':
            return False, None, None
        if self.status != 'verified':
            return True, UNREAD, None
        return True, report_verdict(self.report), self.report


class _Ineligible(ValueError):
    """Only fixed, body-free explanations are passed to this exception."""


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise _Ineligible('ambiguous JSON object')
        result[key] = value
    return result


def _invalid_number(_):
    raise _Ineligible('non-JSON numeric constant')


# The observed paginated fork-none header. A projection, fork-lineage field or future
# shape needs its own evidence, even when its value is null.
_HEADER = frozenset('account_scoped creator_user_id creator_account_id session_id id parent_thread_id '
                    'timestamp cwd runtime_workspace_roots originator cli_version source thread_source '
                    'agent_nickname agent_role agent_path model_provider base_instructions history_mode '
                    'multi_agent_version context_window git'.split())
_PASSIVE = {'response_item', 'token_usage_record', 'world_state', 'inter_agent_communication_metadata'}
# A response row's `metadata` keys seen on CLI 0.167 and 0.173: ordering, budget and attribution
# fields, never read. Lineage keys (inherited_user_message, retain_across_windows) and any other key
# are refused; `retained_source` must name one of the thread's own turns.
_METADATA_IGNORED = frozenset('history_sequence sampled_through_sequence client_authored user_input_order '
                              'fallback_token_limit_override mcp_attribution'.split())
_READ_ROOT = {'path': {'type': 'special', 'value': {'kind': 'root'}}, 'access': 'read'}
_READ_PROFILE = {'type': 'managed', 'file_system': {'type': 'restricted', 'entries': [_READ_ROOT]},
                 'network': 'restricted'}
_UTC_TIME = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?Z')


def _analyst(meta, rid):
    # The shape is checked (the closed _HEADER, each row), not the CLI version: a later Codex
    # writing the same shape verifies; one that changes it is refused on that change.
    version = meta.get('cli_version')
    if (set(meta) - _HEADER or meta.get('history_mode') != 'paginated'
            or not isinstance(version, str) or not version.strip()):
        raise _Ineligible('unsupported rollout header or history')
    if meta.get('id') != rid or _agent_type(meta) != 'analyst':
        raise _Ineligible('session identity or native analyst role does not match')
    spawn = meta['source']['subagent']['thread_spawn']
    parent = meta.get('parent_thread_id')
    if (not isinstance(parent, str) or not THREAD_ID_RE.fullmatch(parent) or parent == rid
            or parent != spawn.get('parent_thread_id')):
        raise _Ineligible('unverified spawn parent')


def _context(payload):
    if (payload.get('approval_policy') != 'never' or payload.get('sandbox_policy') != {'type': 'read-only'}
            or payload.get('permission_profile') != _READ_PROFILE):
        raise _Ineligible('unsupported analyst permissions (an analyst runs its parent session\'s sandbox '
                          'and approval: hosts/codex/README.md "Code reviews")')
    model, effort = payload.get('model'), payload.get('effort')
    if not all(isinstance(s, str) and s.strip() and s == s.strip() for s in (model, effort)):
        raise _Ineligible('missing actual model or effort')
    return model, effort


def _final(payload, rid, turn):
    item = payload.get('item')
    if not isinstance(item, dict) or not isinstance(item.get('type'), str):
        raise _Ineligible('invalid completed item')
    if payload.get('thread_id') != rid or not turn or payload.get('turn_id') != turn:
        raise _Ineligible('completed item has no matching owner and turn')
    if item['type'] != 'AgentMessage' or item.get('phase') == 'commentary':
        return None
    if item.get('phase') != 'final_answer':
        raise _Ineligible('unsupported agent message phase')
    blocks = item.get('content')
    if (not isinstance(blocks, list) or len(blocks) != 1 or not isinstance(blocks[0], dict)
            or blocks[0].get('type') != 'Text' or not isinstance(blocks[0].get('text'), str)
            or not blocks[0]['text'].strip()):
        raise _Ineligible('unsupported final answer content')
    return blocks[0]['text']


def _retained_turn(metadata):
    """The turn a response row's metadata says it was kept from, or None; refuses lineage and
    unknown keys."""
    if not isinstance(metadata, dict) or set(metadata) - _METADATA_IGNORED - {'retained_source'}:
        raise _Ineligible('unsupported response metadata')
    if 'retained_source' not in metadata:
        return None
    source = metadata['retained_source']
    turn = source.get('id').get('turn_id') if isinstance(source, dict) and isinstance(source.get('id'), dict) else None
    if not isinstance(turn, str):
        raise _Ineligible('unsupported response metadata')
    return turn


def _code_scan(stream, rid):
    turns, models, retained = set(), set(), set()
    turn = root = context = applied = final = latest = None
    for ordinal, line in enumerate(stream):
        if not line.endswith('\n'):
            raise _Ineligible('incomplete rollout line')
        row = json.loads(line, object_pairs_hook=_unique_fields, parse_constant=_invalid_number)
        if (not isinstance(row, dict) or set(row) - {'ordinal', 'type', 'timestamp', 'payload', 'metadata'}
                or not isinstance(row.get('payload'), dict)
                or type(row.get('ordinal')) is not int or row['ordinal'] != ordinal):
            raise _Ineligible('missing or discontinuous native envelope')
        if 'metadata' in row:
            if row.get('type') != 'response_item':
                raise _Ineligible('unsupported response metadata')
            retained.add(_retained_turn(row['metadata']))
        when = row.get('timestamp')
        if not isinstance(when, str) or not _UTC_TIME.fullmatch(when):
            raise _Ineligible('invalid native envelope timestamp')
        datetime.fromisoformat(when[:-1])  # Reject impossible calendar dates and clock times.
        kind, payload = row.get('type'), row['payload']
        if not ordinal:
            if kind != 'session_meta':
                raise _Ineligible('missing initial session header')
            _analyst(payload, rid)
            native_role = payload['agent_role']
            continue
        if kind in _PASSIVE:
            continue
        if kind == 'turn_context':
            if not turn or payload.get('turn_id') != turn or payload.get('thread_id', rid) != rid:
                raise _Ineligible('context outside its own turn')
            fields = _context(payload)
            if (context and context != fields) or (applied and applied != fields):
                raise _Ineligible('conflicting turn contexts')
            context = fields
            continue
        if kind != 'event_msg':
            raise _Ineligible('unsupported native envelope or additional header')
        event = payload.get('type')
        tid = payload.get('turn_id')
        if event in ('task_started', 'task_complete') and payload.get('thread_id', rid) != rid:
            raise _Ineligible('lifecycle belongs to another thread')
        if event == 'task_started':
            if turn or not isinstance(tid, str) or not THREAD_ID_RE.fullmatch(tid) or tid in turns:
                raise _Ineligible('overlapping or ambiguous task start')
            turns.add(tid)
            turn, root, context, applied, final = tid, payload.get('root_turn_id'), None, None, None
        elif event == 'thread_settings_applied':
            settings = payload.get('thread_settings')
            if (not turn or payload.get('thread_id') != rid or ('turn_id' in payload and tid != turn)
                    or not isinstance(settings, dict) or settings.get('permission_profile') != _READ_PROFILE
                    or settings.get('approval_policy') != 'never'):
                raise _Ineligible('contradictory applied thread settings')
            fields = (settings.get('model'), settings.get('reasoning_effort'))
            if 'collaboration_mode' in settings:
                mode = settings['collaboration_mode']
                nested = mode.get('settings') if isinstance(mode, dict) else None
                if not isinstance(nested, dict) or (nested.get('model'), nested.get('reasoning_effort')) != fields:
                    raise _Ineligible('conflicting collaboration settings')
            if (context and context != fields) or (applied and applied != fields):
                raise _Ineligible('conflicting applied model or effort')
            applied = fields
        elif event == 'item_completed':
            text = _final(payload, rid, turn)
            if text is not None:
                if not context:
                    raise _Ineligible('final answer precedes verified turn context')
                if final is not None:
                    raise _Ineligible('duplicate final answer')
                final = text
        elif event == 'task_complete':
            if not turn or tid != turn or not context or not final or payload.get('last_agent_message') != final:
                raise _Ineligible('completion does not match its context and owned final answer')
            models.add(context[0])
            latest = (turn, context[1], final)
            turn = None
        elif event == 'turn_aborted':
            # A plain interrupt of the open turn after its context and before its answer: the
            # turn ran (its model counts), and the review needs a later completed turn.
            if (not turn or tid != turn or payload.get('reason') != 'interrupted' or not context
                    or final is not None or not isinstance(root, str) or not THREAD_ID_RE.fullmatch(root)
                    or payload.get('root_turn_id') != root or payload.get('thread_id', rid) != rid):
                raise _Ineligible('unsupported turn abort')
            models.add(context[0])
            turn = latest = None
        elif event != 'token_count':
            raise _Ineligible('unsupported native event')
    if turn or not latest:
        raise _Ineligible('rollout has an incomplete turn or no completed review')
    if retained - {None} - turns:
        raise _Ineligible('retained message names another thread')
    return CodeReview('verified', role='analyst', native_role=native_role, models=tuple(sorted(models)),
                      turn=latest[0], effort=latest[1], report=latest[2])


def _identity(st):
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def _reparse(st):
    return getattr(st, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT


def _physical_file(st):
    return stat.S_ISREG(st.st_mode) and not _reparse(st) and st.st_nlink == 1


def _open_rollout(path, flags):
    return os.open(path, flags | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))


def agent_code_review(agent_id, environ=None, home=None):
    """Read a single immutable snapshot for this reviewer. Errors carry no transcript text."""
    rid = agent_id.strip() if isinstance(agent_id, str) else ''
    if not THREAD_ID_RE.fullmatch(rid):
        return CodeReview('invalid', 'invalid native thread ID')
    try:
        found = _physical_rollouts(rid, environ, home)
        if not found:
            return CodeReview('missing', 'no unarchived rollout')
        if len(found) != 1:
            raise _Ineligible('multiple unarchived rollouts')
        path, _, stamp = found[0]
        before = os.lstat(path)
        if not _physical_file(before) or _identity(before) != stamp:
            raise _Ineligible('rollout replaced before opening')
        with open(path, 'rb', opener=_open_rollout) as raw, _open_text(raw, path) as stream:
            opened = os.fstat(raw.fileno())
            # On Windows stat and fstat may report different ctimes for the same unchanged
            # file. Compare device/inode across APIs, and each complete stamp to its own API.
            if not _physical_file(opened) or not os.path.samestat(before, opened):
                raise _Ineligible('rollout replaced before reading')
            result = _code_scan(stream, rid)
            if (_identity(os.fstat(raw.fileno())) != _identity(opened)
                    or _physical_rollouts(rid, environ, home) != found):
                raise _Ineligible('rollout changed while reading')
        return result
    except _Ineligible as exc:
        return CodeReview('unverifiable', str(exc))
    except (OSError, ImportError):
        return CodeReview('unverifiable', 'rollout I/O or decompression support unavailable', unavailable=True)
    except (EOFError, ValueError, RecursionError, TypeError):
        return CodeReview('unverifiable', 'malformed or incomplete rollout')


def agent_models(agent_id, environ=None, home=None):
    return agent_code_review(agent_id, environ, home).model_result()


def agent_verdict(agent_id, environ=None, home=None):
    return agent_code_review(agent_id, environ, home).verdict_result()
