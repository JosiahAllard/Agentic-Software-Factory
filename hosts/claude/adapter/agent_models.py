"""CLAUDE-SPECIFIC: the models a subagent ran on, read from its transcript (tools/verdict.py add
checks a verdict's --reviewer-model with them through ADAPTER.agent_models(), hosts.claude.adapter.
host: kitlib.landing.verdicts.model_mismatch_why).

Claude Code writes each subagent's transcript to
`<config folder>/projects/<project>/<parent session id>/subagents/agent-<agent id>.jsonl`, one
JSON record a line; each assistant turn is a record `{"type": "assistant", "message": {"model":
"claude-haiku-5-5", ...}}`. An agent id is `a` and 16 hex digits (AGENT_ID_RE: every one of the
12436 subagent transcripts on the kit machine on 2026-10-30). Observed there: a pm-kit:analyst
dispatched with no model override ran on claude-haiku-5-5, its role's light tier.

The config folders searched: CLAUDE_CONFIG_DIR, then each `~/.claude*` folder
(claude_host.project_roots), a folder reached twice counted once. Only the model strings are
read: a file is read a line at a time, only a line holding `"assistant"` is parsed, and a file is
read no further once it shows MAX_MODELS distinct models. A host's task `.output` file is never
read. Nothing here prints or writes.

verdict() reads the same transcripts for the reviewer's final `Verdict:` line and its final
report's text (tools/verdict.py add, through ADAPTER.agent_verdict():
kitlib.landing.verdicts.reviewer_verdict_why, checks_why, done_when_why, design_why). A subagent's
final report is the `message` of its SubagentHandback call, a tool_use block of an assistant
record (observed in the kit machine's transcripts on 2026-10-31), or, where it has no such tool,
the text of its last assistant turn.

callers() finds the shell call that runs the kit tool asking: while a subagent's Bash call runs,
its tool_use record is already in that subagent's transcript, with no tool_result after it
(observed 2026-11-29); `agent-<id>.meta.json` beside the transcript holds its "agentType". A main
session's transcript is read the same way (inferred from its records' order, not probed).
"""
import datetime
import glob
import json
import os
import re
import time

from hosts.claude.adapter import claude_host
from kitlib.landing.verdicts import report_head

AGENT_ID_RE = re.compile(r'^a[0-9a-f]{16}$')
SKIP = frozenset(['<synthetic>'])     # a turn Claude Code made itself, no model ran
MAX_MODELS = 2                        # more than one model already says the reviewer was not one
HANDBACK = 'SubagentHandback'         # the tool a subagent hands its final report back with
# A report's verdict line starts `Verdict:` at the line start, markdown decoration allowed
# (`**Verdict:** LAND`, a list dash, backticks: `Verdict: SEND BACK` in code quotes). VERDICT_HEAD_RE
# finds such a line (kitlib.landing.verdicts.report_head, the rule every report line shares);
# VERDICT_RE reads its verdict, LAND WITH FOLLOW-UP tried before LAND.
VERDICT_HEAD_RE = report_head('verdict')
VERDICT_RE = re.compile(VERDICT_HEAD_RE.pattern + r'[*_`\s]*'
                        r'(land\s+with\s+follow[- ]?up|land|send\s+back)(?![\w-])', re.IGNORECASE)
# A verdict word in the text after the verdict read: `Verdict: LAND or SEND BACK` names two.
OTHER_VERDICT_RE = re.compile(r'(?<![\w-])(land|send\s+back)(?![\w-])', re.IGNORECASE)
UNREAD = 'unread'                     # verdict(): a transcript was found and cannot be read
RECENT_S = 300                        # callers(): the age past which a call is no longer taken as running
TAIL_BYTES = 4 * 1024 * 1024          # callers(): how much of a transcript's end is read
SHELL_TOOLS = ('Bash', 'PowerShell')  # the tools a pending shell call is made through


def is_agent_id(text):
    """True when `text` is a Claude subagent id (AGENT_ID_RE). Pure."""
    return isinstance(text, str) and bool(AGENT_ID_RE.match(text))


def projects_dirs(environ=None, home=None):
    """The `projects` folder of CLAUDE_CONFIG_DIR (in `environ`, default os.environ), then of each
    `~/.claude*` folder under `home` (default the user's), each real folder once."""
    environ = os.environ if environ is None else environ
    out, seen = [], set()
    first = (environ.get('CLAUDE_CONFIG_DIR') or '').strip()
    try:
        roots = claude_host.project_roots(home)
    except OSError:                    # no home folder to list
        roots = []
    for d in ([os.path.join(first, 'projects')] if first else []) + roots:
        real = os.path.normcase(os.path.realpath(d))
        if real not in seen and os.path.isdir(d):
            seen.add(real)
            out.append(d)
    return out


def transcripts(agent_id, environ=None, home=None):
    """Every transcript file of the subagent `agent_id` (an agent id: is_agent_id), each real file
    once, in folder order."""
    out, seen = [], set()
    for d in projects_dirs(environ, home):
        for p in sorted(glob.glob(os.path.join(d, '*', '*', 'subagents', 'agent-%s.jsonl' % agent_id))):
            real = os.path.normcase(os.path.realpath(p))
            if real not in seen:
                seen.add(real)
                out.append(p)
    return out


def file_models(path):
    """The distinct models the assistant records of the transcript `path` name, at most MAX_MODELS
    (the read stops there), SKIP left out; None when the file cannot be read."""
    found = set()
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            for line in f:
                if '"assistant"' not in line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(rec, dict) or rec.get('type') != 'assistant':
                    continue
                msg = rec.get('message')
                if not isinstance(msg, dict):
                    continue
                model = msg.get('model')
                if isinstance(model, str) and model.strip() and model not in SKIP:
                    found.add(model.strip())
                    if len(found) >= MAX_MODELS:
                        break
    except OSError:
        return None
    return found


def report_verdict(text):
    """The verdict of the last `Verdict:` line of `text` (VERDICT_HEAD_RE), spelled LAND, LAND
    WITH FOLLOW-UP or SEND BACK whatever its case; None when there is no such line, or the last
    one names no verdict (VERDICT_RE) or more than one (a verdict word after the one read,
    OTHER_VERDICT_RE: `Verdict: LAND or SEND BACK`). An earlier line never stands in for the last
    one: a last line that cannot be read gives None. Pure."""
    found = None
    for line in (text or '').splitlines():
        if not VERDICT_HEAD_RE.match(line):
            continue
        m = VERDICT_RE.match(line)
        if not m or OTHER_VERDICT_RE.search(line, m.end()):
            found = None
            continue
        said = m.group(1).upper()
        found = ('LAND WITH FOLLOW-UP' if said.startswith('LAND WITH')
                 else 'SEND BACK' if said.startswith('SEND') else 'LAND')
    return found


def _report_text(rec):
    """The report text an assistant record carries: its text blocks, or the message of its
    SubagentHandback call (how a subagent hands its final report back); None when it carries
    neither (a tool call, thinking)."""
    msg = rec.get('message')
    content = msg.get('content') if isinstance(msg, dict) else None
    if isinstance(content, str):
        return content if content.strip() else None
    if not isinstance(content, list):
        return None
    parts = []
    for b in content:
        if not isinstance(b, dict):
            continue
        if b.get('type') == 'text' and isinstance(b.get('text'), str):
            parts.append(b['text'])
        elif (b.get('type') == 'tool_use' and b.get('name') == HANDBACK
              and isinstance(b.get('input'), dict) and isinstance(b['input'].get('message'), str)):
            parts.append(b['input']['message'])
    text = '\n'.join(parts)
    return text if text.strip() else None


def file_final_report(path):
    """The report text of the last assistant record of the transcript `path` that carries one
    (_report_text): '' when none does; None when the file cannot be read."""
    last = ''
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            for line in f:
                if '"assistant"' not in line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(rec, dict) or rec.get('type') != 'assistant':
                    continue
                text = _report_text(rec)
                if text is not None:
                    last = text
    except OSError:
        return None
    return last


def _newest(agent_id, environ=None, home=None):
    """The transcript of the subagent `agent_id` last written and its final report
    (file_final_report): `(path, report)`. `report` is None when a transcript found cannot be read,
    its time or its text (fail closed: the one unread may be the newest), `path` then that one.
    None when no transcript is found."""
    best = None
    for p in transcripts(agent_id, environ, home):
        try:
            when = os.path.getmtime(p)
        except OSError:
            return (p, None)
        text = file_final_report(p)
        if text is None:
            return (p, None)
        if best is None or when >= best[0]:
            best = (when, p, text)
    return None if best is None else best[1:]


def verdict(agent_id, environ=None, home=None):
    """What the subagent `agent_id` said in its final report: `(found, verdict, report)`. `found`
    is True when a transcript of it was found; `verdict` is the final report's last `Verdict:` line
    (report_verdict) or None, or UNREAD when a transcript found cannot be read (its time or its
    text): fail closed, since the one unread may be the newest; `report` is the final report's
    text (kitlib.landing.verdicts reads its `Checks:` and `Done-when:` lines), None when
    none was read. The final report is the last assistant turn carrying text or a SubagentHandback
    call, in the transcript last written when there is more than one (a resumed subagent appends
    to its own: _newest). `(False, None, None)` when no transcript is found; None when `agent_id` is
    not a Claude agent id."""
    rid = agent_id.strip() if isinstance(agent_id, str) else agent_id
    if not is_agent_id(rid):
        return None
    got = _newest(rid, environ, home)
    if got is None:
        return (False, None, None)
    if got[1] is None:
        return (True, UNREAD, None)
    return (True, report_verdict(got[1]), got[1])


def agent_review(agent_id, environ=None, home=None):
    """The design review reader (docs/new-host.md `agent_review`; kitlib.landing.verdicts.design_go
    judges its answer): None when `agent_id` is not a Claude agent id; `(False, None, None)` when no
    transcript of it is found; `(True, type, None)` when one found cannot be read; else `(True, type,
    report)`, `type` the "agentType" of the meta file beside the newest transcript (None when it has
    none) and `report` that transcript's final report (_newest, as verdict reads it)."""
    rid = agent_id.strip() if isinstance(agent_id, str) else agent_id
    if not is_agent_id(rid):
        return None
    got = _newest(rid, environ, home)
    if got is None:
        return (False, None, None)
    return (True, _agent_type(got[0]), got[1])


def _recent(when, now):
    return abs(now - when) <= RECENT_S


def _stamp(text):
    """The epoch seconds of a record's `timestamp` (UTC, `2026-11-30T01:09:07.045Z`), or None."""
    try:
        return datetime.datetime.strptime(text, '%Y-%m-%dT%H:%M:%S.%fZ').replace(
            tzinfo=datetime.timezone.utc).timestamp()
    except (TypeError, ValueError):
        return None


def _tail(path):
    """The records (dicts) of the last TAIL_BYTES of the transcript `path`, a partial first line
    left out; [] when it cannot be read."""
    try:
        with open(path, 'rb') as f:
            start = max(0, f.seek(0, os.SEEK_END) - TAIL_BYTES)
            f.seek(start)
            lines = f.read().split(b'\n')[1 if start else 0:]
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def pending(path, now):
    """[(command, cwd, tool)] of the shell calls (SHELL_TOOLS) in the tail of the transcript `path`
    (_tail) that no later tool_result answers and whose own record is stamped within RECENT_S of
    `now` (epoch seconds)."""
    calls = {}
    for rec in _tail(path):
        msg = rec.get('message')
        content = msg.get('content') if isinstance(msg, dict) else None
        for b in content if isinstance(content, list) else ():
            if not isinstance(b, dict):
                continue
            if b.get('type') == 'tool_result':
                calls.pop(str(b.get('tool_use_id')), None)
            elif b.get('type') == 'tool_use' and b.get('name') in SHELL_TOOLS:
                command = b['input'].get('command') if isinstance(b.get('input'), dict) else None
                when = _stamp(rec.get('timestamp'))
                if isinstance(command, str) and when is not None and _recent(when, now):
                    calls[str(b.get('id'))] = (command, rec.get('cwd'), b['name'])
    return list(calls.values())


def _agent_type(path):
    """The "agentType" in the meta file beside the subagent transcript `path`, or None."""
    try:
        with open(path[:-len('.jsonl')] + '.meta.json', encoding='utf-8') as f:
            meta = json.load(f)
    except (OSError, ValueError):
        return None
    got = meta.get('agentType') if isinstance(meta, dict) else None
    return got if isinstance(got, str) else None


def callers(match, environ=None, home=None, now=None):
    """The pending shell calls of the caller's own session that `match(command, cwd, tool)` takes
    (pending), `[(kind, id, agent_type, session, report)]`, one a call: kind 'agent' for a call in a
    subagent's transcript (its agent id, its meta file's type or None, its parent session, its
    report so far: file_final_report), 'session' for one in the main session's (id and session the
    session id, agent_type None). Only the session CLAUDE_CODE_SESSION_ID under CLAUDE_CONFIG_DIR
    (`environ`, default os.environ) is read, and of its files those written within RECENT_S of `now`
    (epoch seconds, default the clock); [] when either variable or the folder is missing. `home` is
    the sibling readers' and is not read."""
    environ = os.environ if environ is None else environ
    now = time.time() if now is None else now
    config = (environ.get('CLAUDE_CONFIG_DIR') or '').strip()
    session = (environ.get('CLAUDE_CODE_SESSION_ID') or '').strip()
    if not config or not session:
        return []
    main = os.path.join(glob.escape(os.path.join(config, 'projects')), '*', glob.escape(session))
    out = []
    for p in sorted(glob.glob(main + '.jsonl')) + sorted(
            glob.glob(os.path.join(main, 'subagents', 'agent-*.jsonl'))):
        try:
            if not _recent(os.path.getmtime(p), now):
                continue
        except OSError:
            continue
        name = os.path.basename(p)[:-len('.jsonl')]
        for call in pending(p, now):
            if not match(*call):
                continue
            if name == session:
                out.append(('session', session, None, session, file_final_report(p)))
            else:
                out.append(('agent', name[len('agent-'):], _agent_type(p), session, file_final_report(p)))
    return out


def models(agent_id, environ=None, home=None):
    """The models the subagent `agent_id` ran on, sorted: the union over every transcript of it
    found (transcripts) that can be read. None when `agent_id` is not a Claude agent id (a session
    name, say): nothing to look for. [] when it is one and no readable transcript names a model."""
    rid = agent_id.strip() if isinstance(agent_id, str) else agent_id
    if not is_agent_id(rid):
        return None
    found = set()
    for p in transcripts(rid, environ, home):
        found |= file_models(p) or set()
    return sorted(found)
