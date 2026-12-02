"""CODEX-SPECIFIC: the design review reader (docs/new-host.md `agent_review`; ADAPTER.agent_review(),
hosts.codex.adapter.host): what a Codex agent's rollout says of it, for the guard's design-first and
tools/verdict.py add (kitlib.landing.verdicts.design_go judges the answer). The Claude twin is
hosts.claude.adapter.agent_models.agent_review.

Codex writes each thread's rollout to `<codex home>/sessions/YYYY/MM/DD/rollout-<time>-<thread
id>.jsonl`, compressed as `.jsonl.zst` (every one of the 218 on the kit machine on 2026-12-02;
the layout optional/bridge/hosts/codex/context.py `_walk` reads). Its first record is
`{"type": "session_meta", "payload": {...}}`: the thread `id`, `thread_source` ("subagent" for a
spawned child) and, on a spawned child only, `agent_role` and `source.subagent.thread_spawn`
naming the same role (the provenance hosts.codex.adapter.runtime `_parent` checks over the
app-server). Each turn ends with an `event_msg` record whose payload is `{"type": "task_complete",
"last_agent_message": <the turn's final reply>}`: the last one is the agent's final report.

The Codex home is CODEX_HOME, else `<home>/.codex`, else the user's: the order Claude's
CLAUDE_CONFIG_DIR has, so the guard (which passes `home`) and verdict.py (which passes none) read one
folder. Only `sessions/` is searched: an archived rollout reads as none. JSON is parsed only for
the first record and the lines holding `"task_complete"` (the hook's deadline). A rollout still
being written can end in a partial zstd frame: it reads as unreadable, refused, until the thread
closes it. Nothing here prints or writes.
"""
import glob
import json
import os
import re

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


def _read(path):
    """_scan of the rollout `path`, or None when it cannot be read: a plain one's OSError or parse
    error; a compressed one's too, or no compression.zstd (Python before 3.14), a ZstdError or an
    EOFError (a partial frame)."""
    if not path.endswith(ZST):
        try:
            with open(path, encoding='utf-8') as f:
                return _scan(f)
        except BAD:
            return None
    try:
        from compression import zstd
        try:
            with zstd.open(path, 'rt', encoding='utf-8') as f:
                return _scan(f)
        except (zstd.ZstdError, EOFError) + BAD:
            return None
    except ImportError:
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
