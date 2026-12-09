"""The verdict queue: reviewed branches waiting to land, one file per branch.

A coordinator queues a branch after reading its review (tools/verdict.py add); a reviewer never
does, so no reviewer can queue its own verdict. After a main sync of a queued branch the
coordinator carries the verdict to the new head (tools/verdict.py carry) when the sync is all that
changed (kitlib.landing.carry). A landing reads its branch's entry and never removes it;
tools/verdict.py list drops each entry that landed or whose branch is gone (expire()).

An entry's place and keys, its check and its expiry are kitlib.records.verdict_entry's (ve), and
so are VerdictError and BadEntry. Every write is a temp file in the same folder, then os.replace; a
re-add for the same branch replaces its entry.

The queue lock: add, drop, mark_failed and scan each run whole (read, check, then write or
remove) holding `<queue folder>/.queue.lock`, a file made with O_CREAT|O_EXCL and removed when
the call ends, so none of them acts on an entry another replaced between its read and its write.
carry() runs its git check between two holds and writes only when the entry and the branch's head
are, in the second, what they were in the first. A call waits up to LOCK_WAIT_S for the lock, then raises VerdictError and does nothing. A
PermissionError making the lock file is waited out the same way (on Windows a lock file being
removed refuses a new one for a moment), the VerdictError then naming it; any other OSError is a
VerdictError at once, naming the cause. Stale-lock
rule: a holder keeps the lock for milliseconds, so a lock file last written more than
LOCK_STALE_S ago was left by a holder that died (a killed process skips its finally) and the
next caller removes it and takes the lock. A lock file that cannot be removed when a call ends is
left to that rule. Temp files are made only under the lock, so one that scan (holding it) sees
was left by a write that died: scan reports it among the files that are not entries, which stops
entries(); nothing here deletes it.

Errors (all VerdictError): BadEntry for a malformed entry or branch name given, nothing read or
written; SelfReview (a BadEntry) when add() is given a verdict, of any risk, the coordinator
queueing it reviewed itself (self_review_why), nothing read or written; ModelMismatch (a BadEntry) when
add() is given the models the reviewer's transcript shows (seen_models, the host's reader) and one
is not the reviewer_model stated (model_mismatch_why), nothing written; ReviewerSaid (a BadEntry)
when add() is given what the reviewer's transcript says (seen_verdicts, the host's reader) and its
final report says SEND BACK or has no `Verdict:` line, or a transcript found cannot be read
(reviewer_verdict_why), or it does not name the tip (tip_why), or the report's `Checks:` and `Done-when:` lines, the follow-ups or the
branch's design review for a new source file or class fail (checks_why, done_when_why,
follow_up_why, approval_why), nothing written;
LightReview (a BadEntry)
when add() is given a High-risk verdict whose reviewer_model is not a strong-tier model (tier_why),
nothing written; TipMismatch when the tip is not the branch's head, or there is no such branch;
CarryRefused when carry() finds the head does not carry the verdict, nothing written;
OtherBranch when the file for the branch named holds another branch's entry (names that differ
only in case share one file on Windows); VerdictError itself for a queue file that cannot be read
or written, or is not an entry, the queue lock not had in time, git giving no answer, or (add())
hosts.json "tiers" unread when the tier rule needs them, nothing written. Nothing here prints.

A branch's design review is named, not recorded: the coordinator writes the approving analyst's agent
id to kit-design-review in the git dir of the linked worktree that has the branch checked out
(kitlib.records.design_review, which git removes with the worktree). design_go judges the report that
id leads to, for the guard before a source write (kitlib.guard.design_first.design_first,
docs/guard-rules.md `design-first`) and, through design_approval, for add(). A publish naming the
branch's record also writes the approval onto it (`design_by`, `design_sha`: the backlog verb
`design-approve`), which then decides for both instead of the pointer while the record's
`## Design` is the text approved (kitlib.backlog.opener.branch_designs; docs/backlog.md "Design
pulls").

Residual race (inference, not tested): two callers that find the same stale lock at once can
both remove it, the second removing the lock the first just made; that needs a holder to have
died first. A wall-clock jump of more than LOCK_STALE_S can make a held lock look stale.
"""
import contextlib
import datetime
import json
import os
import re
import secrets
import time

from kitlib.fs import replace as fsreplace
from kitlib.landing import carry as carrymod
from kitlib.git import batch as gitbatch
from kitlib.git import cmd as gitcmd
from kitlib.git import refs
from kitlib.git import repo
from kitlib.host import agentname, registry
from kitlib.records import design_review as dr
from kitlib.records import verdict_entry as ve

# The check ids a reviewer's `Checks:` line gives (skill specialty-review "Report"), each PASS,
# FAIL or N/A: a code review lists every CODE_CHECKS id (home, reuse, size and layering N/A when an
# approved design came), a design review every DESIGN_CHECKS id, its checks 1-7 in order.
CODE_CHECKS = ('scope', 'done-when', 'defects', 'tests', 'copies', 'home', 'reuse', 'size',
               'layering')
DESIGN_CHECKS = ('home', 'reuse', 'cause', 'scope', 'size', 'contract', 'layering')
DESIGN_REVIEWER = 'analyst'         # the agent type whose design review approves a branch (design_go)
CHECK_STATES = ('PASS', 'FAIL', 'N/A')
RETRIES = 5                 # tries of a read, replace or remove while it fails with PermissionError
RETRY_SLEEP = 0.2           # seconds between them
# RETRIES as a wait for kitlib.fs.replace: try k starts at least k-1 pauses in, so the last (at
# 0.8 s or later) is past this bound and the one before it (at 0.6 s) is not; the half pause is
# the margin for a slow try.
REPLACE_WAIT = (RETRIES - 1.5) * RETRY_SLEEP
LOCK_NAME = '.queue.lock'
LOCK_WAIT_S = 10.0          # how long add, drop and mark_failed wait for the queue lock
LOCK_STALE_S = 60.0         # a lock file older than this was left by a crash
LOCK_POLL_S = 0.05
BY_HAND = 'remove it by hand'


class SelfReview(ve.BadEntry):
    """A verdict, of any risk, whose reviewer is the coordinator queueing it (self_review_why): its
    text ends with the Instead: line (SELF_REVIEW_INSTEAD). Nothing was read or written."""


class ModelMismatch(ve.BadEntry):
    """The reviewer's transcript shows a model other than the reviewer_model given
    (model_mismatch_why): its text ends with an Instead: line. Nothing was read or written."""


class ReviewerSaid(ve.BadEntry):
    """The reviewer's final report says SEND BACK, has no `Verdict:` line, or its transcript was
    found and cannot be read (reviewer_verdict_why); it has no full `Checks:` line (checks_why) or
    reports a Done-when item UNMET under a plain LAND (done_when_why); the follow-ups are wrong
    (follow_up_why); or a new source file or class has no approved design review (approval_why).
    Its text ends with an Instead: line. Nothing was read or written."""


class LightReview(ve.BadEntry):
    """A High-risk verdict whose reviewer_model is not a strong-tier model (tier_why): its text
    ends with the Instead: line (TIER_INSTEAD). Nothing was read or written."""


class TipMismatch(ve.VerdictError):
    """The tip to queue is not the branch's head (or the branch does not exist)."""


class OtherBranch(ve.VerdictError):
    """The file for the branch named holds another branch's entry."""


class CarryRefused(ve.VerdictError):
    """The branch's head does not carry its queued verdict (carry()): nothing was written."""


def utc(when=None):
    return (when or datetime.datetime.now(datetime.timezone.utc)).strftime('%Y-%m-%dT%H:%M:%SZ')


SELF_REVIEW_INSTEAD = ('Instead: dispatch a fresh analyst to review the branch (skill branch-review, '
                       'step 3), then queue its verdict with --reviewer pm-kit:analyst '
                       '--reviewer-id <its agent id>')
COORDINATOR_RE = re.compile(r'(?<![a-z0-9])coordinator(?![a-z0-9])')


def _reviewer_ids(text):
    """The ids a verdict's `reviewer_id` lists, split as is_author splits them. Pure."""
    return [i for i in re.split(r'[/,;\s]+', text) if i]


def names_session(ids, session):
    """True when an id the text `ids` lists (_reviewer_ids) is `session`, case and outer space
    aside: the coordinator naming itself as the reviewer of a verdict or a design. Pure."""
    own = session.strip().casefold()
    return any(i.casefold() == own for i in _reviewer_ids(ids))


def self_reader(entry):
    """How `entry`'s reviewer is the coordinator queueing it, or None: an id `reviewer_id` lists
    is `session` (names_session), or an agent type the reviewer names (reviewer_types) holds
    `coordinator` as a word (`pm-kit:coordinator`, `kit-coordinator`). `entry` is well formed
    (check). Pure."""
    if names_session(entry['reviewer_id'], entry['session']):
        return 'its reviewer id %s is the session queueing it' % entry['reviewer_id'].strip()
    if any(COORDINATOR_RE.search(t) for t in ve.reviewer_types(entry['reviewer'])):
        return 'its reviewer %s is the coordinator role' % entry['reviewer'].strip()
    return None


def self_review_why(entry):
    """Why add() refuses `entry` as a self-review, or None. Refused, at every risk: a verdict
    whose reviewer is the coordinator queueing it (self_reader); every verdict names an analyst
    (skill branch-review, step 3). `entry` is well formed (check). Pure."""
    who = self_reader(entry)
    if not who:
        return None
    return ('a verdict needs a reviewer other than the coordinator queueing it, and %s (skill '
            'branch-review, step 3); nothing was queued\n%s' % (who, SELF_REVIEW_INSTEAD))


def seen_models(entry, reader):
    """`{id: [models]}`: for each id `entry`'s reviewer_id lists that `reader` takes as an agent
    id, the models its transcript shows. `reader` is a host's transcript reader (on Claude
    hosts.claude.adapter.agent_models.models): id -> sorted models, [] for an agent id with no
    transcript, None for an id that is not an agent id (a session name), which is left out. {}
    when there is no reader. `entry` is well formed (check)."""
    if reader is None:
        return {}
    out = {}
    for rid in _reviewer_ids(entry['reviewer_id']):
        got = reader(rid)
        if got is not None:
            out[rid] = list(got)
    return out


def strict_evidence(entry, reader):
    """Read one snapshot per distinct ID before queueing. Keep found reports with no decision."""
    ids = dict.fromkeys(_reviewer_ids(entry['reviewer_id']))
    instead = ('Instead: dispatch a fresh independent analyst in a supported read-only session '
               'and queue its completed code review')
    if not ids:
        raise ReviewerSaid('no reviewer IDs; nothing was queued\n' + instead)
    seen, said = {}, {}
    claimed = {part.strip() for part in re.split(r'[/,;]', entry['reviewer'])}
    snapshots = {rid: reader(rid) for rid in ids}
    for rid, review in snapshots.items():
        if review.status != 'verified':
            if review.unavailable:
                raise ve.VerdictError('reviewer %s: %s; retry when readable; nothing was queued'
                                      % (rid, review.reason))
            raise ReviewerSaid('reviewer %s: %s; nothing was queued\n%s' % (rid, review.reason, instead))
        if review.role != 'analyst' or any(name != review.native_role and agentname.bare(name) != review.role
                                          for name in claimed):
            raise ReviewerSaid('reviewer %s is a verified %s; the claimed reviewer type does not match; '
                               'nothing was queued\n%s' % (rid, review.role, instead))
        seen[rid], said[rid] = review.model_result(), review.verdict_result()
    actual = sorted({model for models in seen.values() for model in models})
    if len(actual) != 1 or not all(seen.values()):
        raise ModelMismatch('reviewer IDs %s must share one distinct actual model, observed %s; '
                            'nothing was queued\n%s' % (', '.join(ids), ', '.join(actual) or 'none', instead))
    for rid, (_, decision, _) in said.items():
        if decision in ve.VERDICTS and decision != entry['verdict']:
            raise ReviewerSaid('--verdict %s, but the reviewer %s said %s; nothing was queued\n'
                               'Instead: queue the exact reviewed decision with its required follow-ups, '
                               'or obtain a fresh review' % (entry['verdict'], rid, decision))
    return seen, said


def model_mismatch_why(entry, seen):
    """Why add() refuses `entry` because its reviewer ran on another model than its reviewer_model
    says, or None. `seen` is seen_models(): a model seen matches when it is reviewer_model (case
    and outer space aside) or names the same tier model of hosts.json (named_model:
    `claude-haiku-5-5` names haiku). Refused when any model seen for any id does not match; an id
    with none seen (no transcript) is not checked. The Instead: line names the one model seen, or,
    when the review ran on more than one, asks for a fresh review on reviewer_model (in place of
    each reviewer off it, when several reviewers were seen): no one reviewer_model could name it. Two reviewers (a review and an
    architecture check) on one model pass. `entry` is well formed (check)."""
    strong, weak, _ = tier_models()
    strong, weak = strong or set(), weak or set()
    typed = entry['reviewer_model'].strip()
    want = named_model(typed, strong, weak)

    def same(model):
        return (model.casefold() == typed.casefold()
                or (want is not None and named_model(model, strong, weak) == want))
    off = [(rid, models) for rid, models in sorted(seen.items())
           if models and not all(same(m) for m in models)]
    if not off:
        return None
    said = '; '.join('the reviewer %s ran on %s' % (rid, ' and '.join(models))
                     for rid, models in off)
    tier = ' or '.join(sorted(strong - weak)) or 'a strong-tier model'
    head = ('--reviewer-model %s, but %s (its transcript): an agent dispatched with no model '
            'override runs on its role\'s default tier; nothing was queued\nInstead: '
            % (typed, said))
    every = sorted(set(m for models in seen.values() for m in models))
    if len(every) > 1:
        # the review ran on more than one model: no one --reviewer-model can name it. With two
        # reviewers (an architecture check beside the review), only the one off is redone.
        which = ''
        if sum(1 for models in seen.values() if models) > 1:
            which = (' in place of the reviewer %s (one --reviewer-model covers every '
                     '--reviewer-id)' % ' and '.join(rid for rid, _ in off))
        return head + ('the review ran on more than one model (%s), which no --reviewer-model can '
                       'name: dispatch a fresh analyst with model %s%s, the model the verdict '
                       'needs (%s for a High-risk branch or one land.py --check-strict calls '
                       'STRICT; skill branch-review)' % (', '.join(every), typed, which, tier))
    use = 'queue it with --reviewer-model %s, the model it ran on' % (
        named_model(every[0], strong, weak) or every[0])
    return head + ('%s; a High-risk branch, or one land.py --check-strict calls STRICT, needs a '
                   'review on %s: dispatch a fresh analyst with model %s (skill branch-review)'
                   % (use, tier, tier))


SEND_BACK = 'SEND BACK'
UNREAD = 'unread'           # a reviewer verdict reader's verdict: a transcript found cannot be read


def seen_reports(ids, reader):
    """`{id: (found, verdict, report)}`: for each id the text `ids` lists (split as reviewer_id is)
    that `reader` takes as an agent id, what its transcript says. `reader` is a host's reviewer
    verdict reader (on Claude hosts.claude.adapter.agent_models.verdict): id -> `(found, verdict,
    report)`, `found` whether a transcript was found, `verdict` its final report's `Verdict:` line
    (LAND, LAND WITH FOLLOW-UP, SEND BACK) or None, or UNREAD when a transcript found cannot be
    read, `report` that final report's text (None when none was read); None for an id that is not
    an agent id, which is left out."""
    out = {}
    for rid in _reviewer_ids(ids):
        got = reader(rid)
        if got is not None:
            out[rid] = (bool(got[0]), got[1], got[2])
    return out


def seen_verdicts(entry, reader):
    """seen_reports() for `entry`'s reviewer_id. {} when there is no reader. `entry` is well formed."""
    if reader is None:
        return {}
    return seen_reports(entry['reviewer_id'], reader)


def reviewer_verdict_why(entry, said):
    """Why add() refuses `entry` because of what its reviewer said, or None. `said` is
    seen_verdicts(). Every verdict queued lands (VERDICTS), so a reviewer whose final `Verdict:`
    line is SEND BACK refuses it: the Instead: line asks for a fresh review of the tip, never the
    coordinator's own reading over it. A reviewer whose transcript was found but whose final
    report has no `Verdict:` line refuses it too (docs/gate-landing-policy.md "Strict paths"): the Instead:
    line asks to resume that reviewer for its line. So does one whose transcript was found but
    cannot be read (UNREAD): fail closed, the Instead: line asks to retry or re-ask the reviewer.
    An id with no transcript is not checked. `entry` is well formed (check). Pure."""
    back = [rid for rid, (found, v, _) in sorted(said.items()) if found and v == SEND_BACK]
    mute = [rid for rid, (found, v, _) in sorted(said.items()) if found and v is None]
    unread = [rid for rid, (found, v, _) in sorted(said.items()) if found and v == UNREAD]
    if not back and not mute and not unread:
        return None
    parts = (['the reviewer %s said SEND BACK (its final Verdict: line)' % rid for rid in back]
             + ['the reviewer %s gave no final Verdict: line (its transcript)' % rid for rid in mute]
             + ['a transcript of the reviewer %s was found but cannot be read' % rid
                for rid in unread])
    head = '--verdict %s, but %s; nothing was queued\nInstead: ' % (entry['verdict'], '; '.join(parts))
    if back:
        return head + ('dispatch a fresh review of the tip %s (skill branch-review) and queue its '
                       'verdict: a disputed blocking claim is settled by a fresh strong-tier review, '
                       'not by the coordinator\'s own reading' % entry['tip'])
    if mute:
        return head + ('resume the reviewer %s (SendMessage to its id), ask for its final Verdict: '
                       'line, then queue again' % ', '.join(mute))
    return head + ('run verdict.py add again once the transcript can be read, or resume the '
                   'reviewer %s (SendMessage to its id) and ask for its final Verdict: line again'
                   % ', '.join(unread))


TIP_SHOWN = 10              # the tip's hex characters a reviewer's final report must name


def tip_why(entry, said):
    """Why add() refuses `entry` because a reviewer's final report does not name its tip, or
    None: the report must hold the tip's first TIP_SHOWN hex characters, case aside, at the start
    of a hex run (a full sha, `<tip10>` or `<base>..<tip10>`), so `reviewer <id> said <verdict> at
    <tip>` is true. A report naming only an older tip, or none, is refused alike. `said` is
    seen_verdicts(); an id with no transcript or no report read is not checked. Pure."""
    want = re.compile(r'(?<![0-9a-f])' + re.escape(entry['tip'][:TIP_SHOWN].lower()))
    off = [rid for rid, (found, _, text) in sorted(said.items())
           if found and text is not None and not want.search(text.lower())]
    if not off:
        return None
    return ('--verdict %s, but %s; nothing was queued\nInstead: %s' % (
        entry['verdict'], '; '.join("the reviewer %s's final report does not name the tip %s"
                                    % (rid, entry['tip'][:TIP_SHOWN]) for rid in off),
        '; '.join('resume reviewer %s to review %s; its report must name the tip'
                  % (rid, entry['tip']) for rid in off)))


def said_lines(entry, said):
    """`reviewer <id> said <verdict> at <tip>`, one per id of `said` (seen_verdicts) whose final
    report has a `Verdict:` line, sorted by id. Pure."""
    return ['reviewer %s said %s at %s' % (rid, v, entry['tip'])
            for rid, (found, v, _) in sorted(said.items()) if found and v and v != UNREAD]


def report_head(word):
    """The pattern of a report line headed `<word>:` at the line start, markdown decoration
    allowed (`**Verdict:** LAND`, a list dash, backticks), case aside: the one rule for the
    `Verdict:`, `Checks:`, `Done-when:`, `Branch:` and `Design:` lines of a reviewer's final report."""
    return re.compile(r'^[\s>*_#`-]*' + re.escape(word) + r'[*_`]*\s*:', re.IGNORECASE)


# A report's verdict line starts `Verdict:` at the line start, markdown decoration allowed
# (`**Verdict:** LAND`, a list dash, backticks: `Verdict: SEND BACK` in code quotes). VERDICT_HEAD_RE
# finds such a line (kitlib.landing.verdicts.report_head, the rule every report line shares);
# VERDICT_RE reads its verdict by the alternative that matched (any spacing between the words),
# LAND WITH FOLLOW-UP tried before LAND; a LAND followed by `with` and no follow-up matches none.
VERDICT_HEAD_RE = report_head('verdict')
VERDICT_RE = re.compile(VERDICT_HEAD_RE.pattern + r'[*_`\s]*'
                        r'(?:(?P<cond>land\s+with\s+follow(?:-|\s+)?up)|(?P<land>land(?!\s+with(?![\w-])))'
                        r'|(?P<back>send\s+back))(?![\w-])', re.IGNORECASE)
# A verdict word in the text after the verdict read: `Verdict: LAND or SEND BACK` names two.
OTHER_VERDICT_RE = re.compile(r'(?<![\w-])(land|send\s+back)(?![\w-])', re.IGNORECASE)
# A follow-up word after a plain LAND (`Verdict: LAND (with follow-up X)`): a conditional
# approval not spelled as one, so it is read as no verdict rather than as LAND.
FOLLOW_UP_WORD_RE = re.compile(r'(?<![\w-])follow(?:-|\s+)?ups?(?![\w-])', re.IGNORECASE)


def report_verdict(text):
    """The verdict of the last `Verdict:` line of `text` (VERDICT_HEAD_RE), spelled LAND, LAND
    WITH FOLLOW-UP or SEND BACK whatever its case and spacing; None when there is no such line,
    or the last one names no verdict (VERDICT_RE: `LAND WITH` and no follow-up names none), more
    than one (a verdict word after the one read, OTHER_VERDICT_RE: `Verdict: LAND or SEND BACK`),
    or a plain LAND with a follow-up word after it (FOLLOW_UP_WORD_RE). An earlier line never
    stands in for the last one: a last line that cannot be read gives None. Every host reads a
    report with this one function. Pure."""
    found = None
    for line in (text or '').splitlines():
        if not VERDICT_HEAD_RE.match(line):
            continue
        m = VERDICT_RE.match(line)
        if (not m or OTHER_VERDICT_RE.search(line, m.end())
                or (m.group('land') and FOLLOW_UP_WORD_RE.search(line, m.end()))):
            found = None
            continue
        found = ('LAND WITH FOLLOW-UP' if m.group('cond')
                 else 'SEND BACK' if m.group('back') else 'LAND')
    return found


CHECKS_HEAD = report_head('checks')
DONE_HEAD = report_head('done-when')
DESIGN_HEAD = report_head('design')
BRANCH_HEAD = report_head('branch')
ITEM_RE = re.compile(r'^([a-z][\w-]*)\s*[:=]?\s*(.*)$', re.IGNORECASE)     # a Checks: item: id, state
STATE_RE = re.compile(r'^(pass|fail|n/a)$', re.IGNORECASE)
# A Done-when line's status, where the form puts it (`<ID> (<item>) UNMET - <evidence>`): first after
# the head but for decoration, separators, one id-like token and one item in parentheses (one level
# nested), so prose before it (`my earlier UNMET item is now MET`) makes no status.
_DECOR, _SEP = r'[\s*_`]*', r'[\s*_`:,–—-]*'
DONE_STATUS_RE = re.compile(_SEP + r'(?:[A-Za-z0-9][\w.-]*' + _SEP + r')?(?:\((?:[^()]|\([^()]*\))*\)'
                            + _DECOR + r')?' + _SEP + r'(?<![\w-])(met|unmet)(?![\w-])',
                            re.IGNORECASE)
DESIGN_RE = re.compile(DESIGN_HEAD.pattern + r'[*_`\s]*(approve|revise)(?![\w-])', re.IGNORECASE)


def _last_line(head, text):
    """The last line of `text` that `head` matches, or None. Pure."""
    found = None
    for line in (text or '').splitlines():
        if head.match(line):
            found = line
    return found


def checks_of(text):
    """`{id: state}` from the last `Checks:` line of `text`: its items split on `,` or `;`, each
    trimmed of `.`, backticks, `*` and `_` at either end, then `<id> <state>`, `<id>: <state>` or
    `<id>=<state>` (ITEM_RE, case aside; the id casefolded). The state is PASS, FAIL or N/A when it
    is exactly one of them, else as written (`PASS (conditional)`); an id given more than once
    maps to the tuple of its states. An item with no leading id is left out. None when `text` has
    no `Checks:` line. Pure."""
    line = _last_line(CHECKS_HEAD, text)
    if line is None:
        return None
    out = {}
    for part in re.split(r'[,;]', line[CHECKS_HEAD.match(line).end():]):
        m = ITEM_RE.match(part.strip(' \t*_`.'))
        if m:
            cid, state = m.group(1).casefold(), m.group(2)
            state = state.upper() if STATE_RE.match(state) else state
            had = out.get(cid)
            out[cid] = state if had is None else (had if isinstance(had, tuple) else (had,)) + (state,)
    return out


def item_problem(checks, cid):
    """Why the item `cid` of checks_of()'s `checks` is not one state of CHECK_STATES, or None:
    `<id> missing`, `<id>: state '<text>' is not PASS, FAIL or N/A` or `<id> is given <n> times
    (<states>)`. Pure."""
    state = (checks or {}).get(cid)
    if state is None:
        return '%s missing' % cid
    if isinstance(state, tuple):
        return '%s is given %d times (%s)' % (cid, len(state), ', '.join(state))
    if state not in CHECK_STATES:
        return "%s: state '%s' is not PASS, FAIL or N/A" % (cid, state)
    return None


def unmet_lines(text):
    """The `Done-when:` lines of `text` whose status (DONE_STATUS_RE: the MET or UNMET word first
    after an optional `<ID>` and `(<item>)`, `Done-when: <ID> (<x>) UNMET - <evidence>`) is UNMET,
    stripped: the item or evidence may name the word (`MET - was UNMET`) without counting, and a
    line with prose before any status has none. Pure."""
    out = []
    for line in (text or '').splitlines():
        head = DONE_HEAD.match(line)
        m = DONE_STATUS_RE.match(line, head.end()) if head else None
        if m and m.group(1).upper() == 'UNMET':
            out.append(line.strip())
    return out


def design_of(text):
    """APPROVE or REVISE from the last `Design:` line of `text`; None when there is none or it
    names neither. Pure."""
    line = _last_line(DESIGN_HEAD, text)
    m = DESIGN_RE.match(line) if line is not None else None
    return m.group(1).upper() if m else None


def branch_block(text, branch):
    """The blocks of a design review's report `text` for `branch`, each block's text. A report with
    one `Branch: <b>` line (its value without markdown decoration and backticks) is that line's block
    whole, so its lines may come in any order (`Design-file:` above `Branch:`). In a report with two
    or more, each opens a block that runs to the next such line or the end; text before the first is
    in none. Only a value that is exactly `branch`, case included, counts: [] when there is none, two
    or more when the report repeats it. Pure."""
    blocks = []
    for line in (text or '').splitlines():
        head = BRANCH_HEAD.match(line)
        if head:
            # `_` may end a branch's name, so one counts as decoration only right after the head
            value = re.sub(r'^[*_`]+(?=\s)', '', line[head.end():])
            blocks.append((value.strip(' \t*`'), []))
        if blocks:
            blocks[-1][1].append(line)
    if len(blocks) == 1:
        return [text] if blocks[0][0] == branch else []
    return ['\n'.join(lines) for value, lines in blocks if value == branch]


# A design review block's `Design-file: <absolute path> sha256:<64 hex>` line (design_go, check i)
DESIGN_FILE_HEAD = report_head('design-file')
DESIGN_FILE_RE = re.compile(DESIGN_FILE_HEAD.pattern + r'[*_`\s]*(.+?)[*_`\s]+sha256:([0-9a-f]{64})'
                            r'[*_`\s.]*$', re.IGNORECASE)
NO_READER = 'no-reader'     # the guard's answer for a host with no design review reader (Ctx.agent_review)


def design_go(rid, said, branch, writer=None, sha=None):
    """Whether the design review `rid` names approves `branch` (docs/guard-rules.md `design-first`,
    checks a-i): `(design, None)` on a pass, `design` the `(path, sha256)` its `Design-file:` line
    names (None when `sha` is None and it names none); else `(None, why)`. `rid`: the pointer's one
    token, None when it holds none (a). `said`: the host's review reader's answer for `rid`
    (docs/new-host.md `agent_review`): NO_READER when the host has none (b); None for a token that
    is not an agent id, `(False, None, None)` for no transcript, `(True, type, None)` for one that
    cannot be read (c), else `(True, type, report)`. The agent's bare type must be DESIGN_REVIEWER
    (d) and the id not `writer`'s, the agent asking to write (e). The report must hold exactly one
    block for `branch` (f: branch_block; a report with one `Branch:` line is its block whole, in
    any order; in one with more, another block's lines never count) whose `Design:` line
    is APPROVE (g), whose `Checks:` line gives every DESIGN_CHECKS id PASS (h: FAIL, N/A or a
    missing id blocks) and whose `Design-file:` line's hash is what `sha(path)` gives now (i:
    records.design_review.file_sha256's `(hex, why)`); with `sha` None, (i) is not checked (verdict.py
    add: the design file may be gone by landing time). Pure but for `sha`."""
    if not rid:
        return None, 'kit-design-review names no one agent id'
    if said == NO_READER:
        return None, 'this host has no design review reader (docs/new-host.md agent_review)'
    if said is None:
        return None, '%s in kit-design-review is not an agent id' % rid
    found, kind, report = said
    if not found:
        return None, 'no transcript of the agent %s is found' % rid
    if report is None:
        return None, 'a transcript of the agent %s cannot be read' % rid
    if agentname.bare(kind) != DESIGN_REVIEWER:
        return None, 'the agent %s is of type %s, not %s' % (rid, kind or 'unknown', DESIGN_REVIEWER)
    if writer and rid == writer:
        return None, 'the agent %s is the one writing, not its reviewer' % rid
    blocks = branch_block(report, branch)
    if len(blocks) != 1:
        return None, 'the final report of %s has %s for %s' % (
            rid, '%d Branch: blocks' % len(blocks) if blocks else 'no Branch: block', branch)
    said_design = design_of(blocks[0])
    if said_design != 'APPROVE':
        return None, 'the design review %s %s' % (rid, 'said REVISE' if said_design else 'gave no Design: line')
    checks = checks_of(blocks[0])
    if checks is None:
        return None, 'the design review %s has no Checks: line in its Branch: %s block' % (rid, branch)
    short = [item_problem(checks, c) or '%s %s' % (c, checks[c]) for c in DESIGN_CHECKS if checks.get(c) != 'PASS']
    if short:
        return None, 'the design review %s\'s Checks: line has %s' % (rid, ', '.join(short))
    m = DESIGN_FILE_RE.match(_last_line(DESIGN_FILE_HEAD, blocks[0]) or '')
    design = (m.group(1).strip('`"\' '), m.group(2).lower()) if m else None
    if sha is None:
        return design, None
    if design is None:
        return None, ('the design review %s\'s Branch: %s block has no Design-file: <absolute path> '
                      'sha256:<hex> line' % (rid, branch))
    now, why = sha(design[0])
    if why:
        return None, 'the design file %s it reviewed (sha256:%s): %s' % (design[0], design[1], why)
    if now != design[1]:
        return None, 'the design file %s changed since its review: sha256:%s reviewed, sha256:%s now' % (
            design[0], design[1], now)
    return design, None


def checks_why(entry, said):
    """Why add() refuses `entry` because a reviewer's final report has no `Checks:` line, or one
    whose CODE_CHECKS item is missing, given twice or not one state of CHECK_STATES (item_problem;
    FAIL is a state: done_when_why and the verdict judge it), or None. `said` is seen_verdicts();
    an id with no transcript, or one whose transcript cannot be read (reviewer_verdict_why refuses
    it first), is not checked. Pure."""
    parts, ids = [], []
    for rid, (found, v, report) in sorted(said.items()):
        if not found or v == UNREAD:
            continue
        checks = checks_of(report)
        problems = [p for p in (item_problem(checks, c) for c in CODE_CHECKS) if p]
        if checks is None:
            parts.append('the reviewer %s gave no Checks: line (its final report)' % rid)
        elif problems:
            parts.append('the reviewer %s\'s Checks: line has %s' % (rid, ', '.join(problems)))
        else:
            continue
        ids.append(rid)
    if not parts:
        return None
    return ('--verdict %s, but %s; nothing was queued\nInstead: resume the reviewer %s (SendMessage '
            'to its id) and ask it to give its full final lines again: each Done-when: line, the '
            'Checks: line giving each of %s as PASS, FAIL or N/A, and the Verdict: line (skill '
            'specialty-review "Report"), then queue again'
            % (entry['verdict'], '; '.join(parts), ', '.join(ids), ', '.join(CODE_CHECKS)))


def done_when_why(entry, said):
    """Why add() refuses a plain LAND whose reviewer reports a Done-when item UNMET (a
    `Done-when:` line saying UNMET, or `done-when FAIL` on its Checks: line), or None. `said` is
    seen_verdicts(). Pure."""
    if entry['verdict'] != 'LAND':
        return None
    parts = []
    for rid, (found, v, report) in sorted(said.items()):
        if not found or v == UNREAD:
            continue
        lines = unmet_lines(report)
        if lines:
            parts.append('the reviewer %s reports %s' % (rid, ' | '.join(l[:120] for l in lines)))
        elif (checks_of(report) or {}).get('done-when') == 'FAIL':
            parts.append('the reviewer %s gives done-when FAIL' % rid)
    if not parts:
        return None
    return ('--verdict LAND, but %s; nothing was queued\nInstead: queue it with --verdict "LAND WITH '
            'FOLLOW-UP" --follow-up <ID>, <ID> an open record for the unmet part (backlog.py add; '
            'skill branch-review, step 7)' % '; '.join(parts))


FOLLOW_UP_INSTEAD = ('Instead: file the follow-up (backlog.py add) and queue again with --follow-up '
                     '<its ID>')


def follow_up_why(entry, follow_ups):
    """Why add() refuses `entry`'s follow-ups, or None. `follow_ups`: `{id: (state, open, closes)}`
    for each --follow-up given, `state` the record's `state:` in the store, or None when the store
    holds no record of that id (a closed or retired record has none), `open` True when that state
    is one of kitlib.backlog.record.STATES (open, blocked, parked, pulled), and `closes` True when
    the branch's landing would close it (kitlib.backlog.landable.follow_up_closes: the branch holds
    it pulled, with no Part-of line in its commits above main or a Closes line naming it; the
    caller reads the store). Refused: LAND WITH FOLLOW-UP
    naming none; a plain LAND naming one; an id with no open record, one of the records the
    branch carries, or one its landing closes. Pure."""
    if entry['verdict'] == 'LAND':
        if not follow_ups:
            return None
        return ('--follow-up goes with --verdict "LAND WITH FOLLOW-UP", not LAND; nothing was '
                'queued\nInstead: drop --follow-up, or queue it with --verdict "LAND WITH FOLLOW-UP"')
    if not follow_ups:
        return ('--verdict LAND WITH FOLLOW-UP names no --follow-up; nothing was queued\n%s'
                % FOLLOW_UP_INSTEAD)
    parts, closed = [], []
    for rid, (state, is_open, closes) in sorted(follow_ups.items()):
        if rid in entry['records']:
            parts.append('--follow-up %s is a record this branch carries, which its landing closes'
                         % rid)
        elif not is_open:
            parts.append('--follow-up %s is no open record in the store (%s)'
                         % (rid, 'none of that id' if state is None else 'state: %s' % state))
        elif closes:
            closed.append(rid)
            parts.append('--follow-up %s is a record this branch holds pulled, and its landing '
                         'closes it (no Part-of line in its commits above main, or a Closes: %s '
                         'line)' % (rid, rid))
    if not parts:
        return None
    instead = FOLLOW_UP_INSTEAD if not closed else (
        'Instead: if no Closes: %s line is on it and the branch lands one part of %s, have its '
        'builder commit Part-of: %s, review the new tip and queue that; else file the rest as a '
        'new record (backlog.py add) and queue again with --follow-up <its ID>'
        % ((', '.join(closed),) * 3))
    return '%s; nothing was queued\n%s' % ('; '.join(parts), instead)


DESIGN_INSTEAD = ('Instead: have a fresh analyst review the design (skill branch-review, A.2); on APPROVE, '
                  'when the branch holds its record publish it onto the record (verdict.py design -C <worktree> '
                  '--record <ID> --review <its agent id>, or the kit-coord tool design_review_publish with '
                  'record), which decides while the record carries design_by; else write its agent id, alone, '
                  'to <worktree git dir>/kit-design-review (git -C <worktree> rev-parse --git-path '
                  'kit-design-review)')
# A refused publish onto a record: while the record carries design_by the pointer is not read.
RECORD_DESIGN_INSTEAD = ('Instead: the `## Design` of the record %s must be the text of the reviewed design file '
                         '(backlog.py set %s --body-file); a design that changed needs a fresh analyst review '
                         '(skill branch-review, A.2); on APPROVE publish it onto the record again (verdict.py '
                         'design -C <worktree> --record %s --review <its agent id>, or the kit-coord tool '
                         'design_review_publish with record). Do not write kit-design-review by hand: while %s '
                         'carries design_by the pointer is not read')


def design_instead(record=None):
    """The Instead of a refused design review publish: RECORD_DESIGN_INSTEAD for a publish onto
    `record`, else DESIGN_INSTEAD."""
    return DESIGN_INSTEAD if record is None else RECORD_DESIGN_INSTEAD % ((record,) * 4)


def approval_why(new, approval):
    """Why add() refuses a range that adds a new non-test source file or class (`new`,
    new_sources()), or None: `approval`, design_approval() of the branch, names no approving design
    review (None: none was read). Pure."""
    if not new:
        return None
    why = 'no design review was read' if approval is None else approval[1]
    if why is None:
        return None
    shown = ', '.join(new[:5]) + (' and %d more' % (len(new) - 5) if len(new) > 5 else '')
    return 'the diff adds %s, but the branch has no approved design review: %s; nothing was queued\n%s' % (
        shown, why, DESIGN_INSTEAD)


def design_path(root, branch, name):
    """`<git dir>/<name>` of the linked worktree of the repository `root` is in that has `branch`
    checked out (records.design_review's files), or None when none has. VerdictError when git gives
    no answer."""
    trees, why = repo.worktrees(root)
    if trees is None:
        raise ve.VerdictError('git worktree list: %s' % why)
    for t in trees[1:]:
        if t.branch == branch:
            path, why = repo.git_path(t.path, name)
            if path is None:
                raise ve.VerdictError('git cannot name the git dir of %s: %s' % (t.path, why))
            return path
    return None


def design_approval(root, branch, reader):
    """Whether `branch` has an approved design review, for add(): `(reviewer, None)`, else `(None, why)`.
    When a record `branch` holds carries a design approval (kitlib.backlog.opener.branch_designs, the
    live store of `root`'s records; unreadable: none), the records decide, as the guard's design-first
    does (opener.record_approval, no writer): approved when every such record's `## Design` is the
    text approved, `reviewer` its `design_by`. Otherwise the review kit-design-review names in the
    branch's linked worktree (records.design_review) is judged by design_go without the writer and the
    file hash (every guarded source write checked the hash; the design file may be gone by landing
    time), `reader` the host's review reader (None: NO_READER). VerdictError when git gives no answer."""
    from kitlib.backlog import opener
    held = opener.record_approval(opener.branch_designs(root, branch)[0] or [])
    if held:
        return (None, held[2]) if held[2] else (held[1], None)
    path = design_path(root, branch, dr.POINTER)
    rid = dr.read_pointer(os.path.dirname(path)) if path else None
    said = (reader(rid) if reader is not None else NO_READER) if rid else None
    _, why = design_go(rid, said, branch)
    return (rid, None) if why is None else (None, why)


def publish_design(worktree, rid, reader, record=None, session=None, environ=None, via='mcp'):
    """Publish `rid`'s design review into the linked worktree `worktree` (the kit-coord tool
    design_review_publish; docs/mcp-port.md F3): the worktree's branch, judged by design_go with
    checks a-i as the guard's design-first runs them (the design file's hash included, no writer),
    `reader` the host's review reader (None: NO_READER); on a pass the pointer is written
    (records.design_review.write_pointer), never the pass record. With `record` (a backlog id the
    branch holds) the approval is written onto it first: the backlog write `design-approve` of
    `rid` and the design_sha of the design file's text (kitlib.backlog.write, `session`, `environ`
    and `via` its caller's; the record's `## Design` must be that text), and a refused write writes
    no pointer. `(lines to show, None)`, or `(None, why)` when it refuses or git gives no answer
    (nothing written)."""
    why = dr.pointer_token_why(rid)
    if why:
        return None, why
    branch, why = refs.current_branch(worktree)
    if branch is None:
        return None, 'git cannot tell the branch of %s: %s' % (worktree, why)
    if not branch:
        return None, 'the worktree %s has a detached HEAD: a design review approves a branch' % worktree
    path, why = repo.git_path(worktree, dr.POINTER)
    if path is None:
        return None, 'git cannot name the git dir of %s: %s' % (worktree, why)
    said = (reader(rid) if reader is not None else NO_READER) if rid else None
    design, why = design_go(rid, said, branch, sha=dr.file_sha256)
    if why:
        return None, 'not published: %s' % why
    lines = []
    if record is not None:
        lines, why = _approve_record(worktree, record, rid, design[0], session, environ, via)
        if why:
            return None, 'not published: %s' % why
    try:
        dr.write_pointer(os.path.dirname(path), rid)
    except OSError as e:
        return None, '%s cannot be written: %s' % (path, e)
    return lines + ['published %s: %s (branch %s, design %s sha256:%s)' % (
        dr.POINTER, rid, branch, design[0], design[1])], None


def _approve_record(worktree, record, rid, design_file, session, environ, via):
    """The backlog write `design-approve` of `record` by `rid`, its sha the design_sha of the text
    of `design_file` (UTF-8): `(lines, None)`, or `(None, why)` when the file cannot be read or the
    write is refused."""
    from kitlib.backlog import opener, plan_claim, policy, write
    from kitlib.backlog.errors import Refusal
    from kitlib.worktree import quiet as wquiet
    try:
        with open(design_file, 'rb') as f:
            text = f.read().decode('utf-8')
    except (OSError, UnicodeDecodeError) as e:
        return None, 'the design file %s cannot be read as UTF-8 text: %s' % (design_file, e)
    req = policy.request('design-approve', record, reviewer=rid, sha=plan_claim.design_sha(text))
    try:
        write.inputs(req)
        ctx = opener.open_for(worktree, fetch=True, session=session, branch=None, probes=wquiet.PROBES)
        out = write.run(ctx, req, via=via, environ=environ)
    except Refusal as e:
        return None, 'the approval of %s was not written: %s' % (record, e)
    return list(out.lines), None


def _git_diff(cwd, args, base, tip):
    out, why = gitcmd.run_text(['-c', 'core.quotepath=off', 'diff', '--no-color', '--no-ext-diff',
                                '--src-prefix=a/', '--dst-prefix=b/']
                               + args + ['%s...%s' % (base, tip), '--'], cwd)
    if out is None:
        raise ve.VerdictError('git diff %s...%s: %s' % (base, tip, (why or '').strip()))
    return out


def _patch_path(row, side):
    """The path of a patch's `--- a/<path>` or `+++ b/<path>` line (`side` 'a/' or 'b/'), git's
    C-quoting undone and the tab git ends a path holding a space with dropped; None for /dev/null
    or any other shape."""
    name = gitbatch.unquote_path(row[4:].rstrip('\t'))
    return name[2:] if name.startswith(side) else None


def new_sources(cwd, rng, exts, is_test, types, main=None):
    """The new non-test source files and classes the range `rng` (`<base>..<tip>`) adds, sorted:
    `<path>` for a file the diff adds (status A of `git diff --name-status --find-renames
    <base>...<tip>`; a rename is not one) ending in one of `exts`, `<path>:<Name>` for a type an
    added line of such a file declares (`git diff --no-renames`) whose name no removed line of the
    diff declares (a moved class is not new). A path `is_test(path)` is true of is left out (the
    caller passes the repo module map's ModuleMap.is_test_source). `types`: `(suffix, regex)`
    pairs, the first whose suffix the path ends in (None: any) gives the regex whose group 2 is the
    type's name (kitlib.docs.codemap's). The prefixes are given, so diff.noprefix and the like
    change nothing. `main`: main as fetched (a rev), or None. With it, a file or type counts only
    if the diff from merge-base(tip, main) adds it too: what a sync merge brought from main is
    left out. A `main` that gives no merge-base keeps the full range. Known limit: a fetched main
    older than the sync point leaves the files main added since counted as new (refused, the safe
    direction; fetch first). Git runs in `cwd`. VerdictError when git gives no answer."""
    base, _, tip = rng.partition('..')
    for rev in (base, tip):
        why = refs.bad_rev(rev)
        if why:
            raise ve.VerdictError('the range %s: %s' % (rng, why))

    def source(p):
        return p if p and p.endswith(tuple(exts)) and not is_test(p) else None

    def type_name(path, line):
        for suffix, rx in types:
            if suffix is None or path.endswith(suffix):
                m = rx.match(line)
                return m.group(2) if m else None
        return None
    def scan(base):
        fields = _git_diff(cwd, ['--name-status', '-z', '--find-renames'], base, tip).split('\0')
        files, i = set(), 0
        while i < len(fields) and fields[i]:
            status = fields[i]
            width = 3 if status[:1] in 'RC' else 2
            if status == 'A' and source(fields[i + 1]):
                files.add(fields[i + 1])
            i += width
        added, removed = set(), set()
        old = new = None
        hunk = False
        for row in _git_diff(cwd, ['--unified=0', '--no-renames'], base, tip).splitlines():
            if row.startswith('diff --git '):
                old = new = None
                hunk = False
            elif not hunk and row.startswith('--- '):
                old = source(_patch_path(row, 'a/'))
            elif not hunk and row.startswith('+++ '):
                new = source(_patch_path(row, 'b/'))
            elif row.startswith('@@'):
                hunk = True
            elif hunk and row.startswith('+') and new:
                name = type_name(new, row[1:])
                if name:
                    added.add((new, name))
            elif hunk and row.startswith('-') and old:
                name = type_name(old, row[1:])
                if name:
                    removed.add(name)
        return files, added, removed
    files, added, removed = scan(base)
    mb, _ = refs.merge_base(tip, main, cwd) if main else (None, None)
    if mb:
        own_files, own_added, _ = scan(mb)
        files &= own_files
        added &= own_added
    return sorted(files | set('%s:%s' % (p, n) for p, n in added if n not in removed))


def tier_models(path=None):
    """`(strong, weak, None)`: the casefolded models hosts.json gives the strong or deep tier of
    any host (strong) and the light or standard tier of any host (weak); or `(None, None, why)`
    when hosts.json cannot be read. `path`: kitlib.host.registry.load's."""
    try:
        hosts = registry.load(path)
    except registry.RegistryError as e:
        return None, None, str(e)
    strong, weak = set(), set()
    for h in hosts.values():
        for tier, model in h.tiers:
            (strong if tier in ('strong', 'deep') else weak).add(model.strip().casefold())
    return strong - {''}, weak - {''}, None


def strong_models(path=None):
    """`(models, None)`: tier_models' strong models less every weak one (a model in both cannot
    show which tier ran: Codex's account-default); or `(None, why)` when hosts.json cannot be
    read."""
    strong, weak, why = tier_models(path)
    return (None, why) if strong is None else (strong - weak, None)


def named_model(model, strong, weak):
    """The one model of `strong` or `weak` that `model`, a verdict's reviewer_model, names; else
    None. `model` names it when it is that model (case and outer spaces aside), or a full model
    id holding it as a word of its own (`claude-opus-5-5` names opus) and no other model of
    `strong` or `weak`. An id naming none or two is None. Pure."""
    models, text = (strong | weak) - {''}, model.strip().casefold()
    if text in models:
        return text
    named = [m for m in models if re.search(r'(?<![0-9a-z])%s(?![0-9a-z])' % re.escape(m), text)]
    return named[0] if len(named) == 1 else None


def strong_alias(model, strong, weak):
    """The strong-only model (strong less weak, as strong_models) that `model`, a verdict's
    reviewer_model, names (named_model); else None. An id naming none, a weak one or two is
    None: fail closed. Pure."""
    named = named_model(model, strong, weak)
    return named if named in strong - weak else None


def _word_in(word, text):
    """True when `word` appears in `text` as a word of its own: no letter, digit, '_' or '-' on
    either side, so `worker` is not found in `strong-worker` nor `strong-worker` in
    `strong-worker-2`. A ':' before it (a `plugin:` prefix) is a boundary."""
    return bool(re.search(r'(?<![\w-])%s(?![\w-])' % re.escape(word), text))


def is_author(entry):
    """True when the verdict entry's reviewer may be the branch's author: an id its reviewer_id
    lists (split on '/', ',', ';' or white space), or an agent type its reviewer names
    (verdict_entry.reviewer_types), appears anywhere in `author` as a word of its own (_word_in),
    casefolded, whatever separates it from the rest: `Kit Test / strong-worker`,
    `Kit Test (agent) (pm-kit:strong-worker)`, `x | strong-worker` and `x strong-worker` all name
    strong-worker; `x / strong-worker` does not name worker. A reviewer naming no type is refused
    earlier, by verdict_entry.check. Pure."""
    author = entry['author'].casefold()
    ids = re.split(r'[/,;\s]+', entry['reviewer_id'].casefold())
    words = [w for w in ids if w] + sorted(ve.reviewer_types(entry['reviewer']))
    return any(_word_in(w, author) for w in words)


TIER_INSTEAD = ('Instead: dispatch a fresh analyst with a strong-tier model (hosts.json "tiers") '
                'to review the branch (skill branch-review), then queue its verdict')


def tier_why(entry, strict, tiers):
    """Why `entry`'s reviewer is too light for its branch, or None: the one tier rule add() (at
    queue time, `strict` False: strict comes from the diff, so the landing checks it) and
    kitlib.landing.checks (Lander.review_refusal, at landing) share. A branch that is High risk or
    `strict` (changes a strict path) lands only on a review whose reviewer_model names a
    strong-tier model (strong_alias), whoever built it; a Low or Medium one off the strict
    paths has no tier rule. `tiers`: called with no arguments only when the rule applies, it gives
    tier_models()'s `(strong, weak, why)`; models it cannot give refuse (fail closed), and
    an exception it raises passes through (add() raises VerdictError for unread tiers).
    `entry` is well formed (check). Pure."""
    if not (strict or entry['risk'] == 'High'):
        return None
    strong, weak, why = tiers()
    if strong is None:
        return 'the strong-tier models cannot be read: %s' % why
    model = entry['reviewer_model']
    if strong_alias(model, strong, weak) is not None:
        return None
    return ('the reviewer ran on %s, not a strong-tier model (%s, or a full model id naming it; '
            'hosts.json "tiers"): %s lands only on a strong-tier review, whoever built it (its '
            'author is %s)' % (model, ', '.join(sorted(strong - weak)) or 'none',
                               'a branch that changes a strict path' if strict
                               else 'a High-risk branch', entry['author']))


def _retry(fn, *args):
    """fn(*args), tried RETRIES times RETRY_SLEEP apart while it fails with PermissionError. Kept
    for the entry read (kitlib.fs.replace has no read) and drop()'s remove (a file already gone
    is False there, where kitlib.fs.replace.remove returns as on success)."""
    for i in range(RETRIES):
        try:
            return fn(*args)
        except PermissionError:          # Windows: another process holds the file a moment
            if i == RETRIES - 1:
                raise
            time.sleep(RETRY_SLEEP)


def _read_text(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def _load(path, branch):
    """`entry` read from `path`; None when there is no file. Raises VerdictError when the file
    cannot be read or is not a well-formed entry for `branch`."""
    try:
        text = _retry(_read_text, path)
    except FileNotFoundError:
        return None
    except OSError as e:
        raise ve.VerdictError('cannot read %s: %s' % (path, e))
    try:
        entry = json.loads(text)
    except ValueError as e:
        raise ve.VerdictError('%s is not a verdict entry: %s' % (path, e))
    why = ve.check(entry)
    if why:
        raise ve.VerdictError('%s is not a verdict entry: %s' % (path, why))
    if entry['branch'] != branch:
        raise OtherBranch('%s holds the entry of %s, not %s (names that differ only in case share '
                          'one file on Windows)' % (path, entry['branch'], branch))
    return entry


def _clear_stale(path):
    """Remove the lock file `path` when it was last written more than LOCK_STALE_S ago."""
    try:
        if time.time() - os.path.getmtime(path) > LOCK_STALE_S:
            os.remove(path)
    except OSError:                      # gone already, or its holder is removing it
        pass


@contextlib.contextmanager
def _locked(common_dir):
    """Hold the queue lock (the module docstring says how) for the `with` body."""
    folder = ve.queue_dir(common_dir)
    lock = os.path.join(folder, LOCK_NAME)
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as e:
        raise ve.VerdictError('cannot make %s: %s' % (folder, e))
    deadline = time.monotonic() + LOCK_WAIT_S
    while True:
        denied = None
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            _clear_stale(lock)
        except PermissionError as e:     # Windows: a lock file being removed, for a moment
            denied = e
        except OSError as e:
            raise ve.VerdictError('cannot make the queue lock %s: %s' % (lock, e))
        if time.monotonic() >= deadline:
            if denied is not None:
                raise ve.VerdictError('cannot make the queue lock %s in %.0f s: %s'
                                   % (lock, LOCK_WAIT_S, denied))
            raise ve.VerdictError('the verdict queue stayed locked for %.0f s (%s); it is removed by '
                               'the next call once %.0f s old' % (LOCK_WAIT_S, lock, LOCK_STALE_S))
        time.sleep(LOCK_POLL_S)
    try:
        try:
            os.write(fd, ('pid %d at %s\n' % (os.getpid(), utc())).encode('ascii'))
        except OSError:                  # the note is for a reader; the file is the lock
            pass
        finally:
            os.close(fd)
        yield
    finally:
        try:
            fsreplace.remove(lock, wait=REPLACE_WAIT, pause=RETRY_SLEEP)
        except OSError:                  # left to the stale-lock rule
            pass


def _write(path, entry):
    folder = os.path.dirname(path)
    try:
        os.makedirs(folder, exist_ok=True)
        tmp = os.path.join(folder, '.%s.%s.tmp' % (os.path.basename(path), secrets.token_hex(4)))
        try:
            with open(tmp, 'w', encoding='utf-8', newline='\n') as f:
                f.write(json.dumps(entry, sort_keys=True, indent=1) + '\n')
                f.flush()               # on disk before the replace: a crash never leaves NUL bytes
                os.fsync(f.fileno())
            fsreplace.replace(tmp, path, wait=REPLACE_WAIT, pause=RETRY_SLEEP)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
    except OSError as e:
        raise ve.VerdictError('cannot write %s: %s' % (path, e))
    return path


def head_of(common_dir, branch):
    """`refs/heads/<branch>`'s commit; '' when there is no such branch. Raises VerdictError when
    git gives no answer."""
    sha, why = refs.ref_commit('refs/heads/%s' % branch, common_dir)
    if sha is None:
        raise ve.VerdictError('git cannot say where %s is: %s' % (branch, why))
    return sha


def add(common_dir, entry, now=None, seen=None, said=None, follow_ups=None, new=None,
        approval=None):
    """Queue `entry` (the GIVEN_KEYS; nothing else) for its branch, replacing an entry already
    queued for it: `(path, stored entry)`. The tip must be `refs/heads/<branch>` in the repository
    whose common dir is `common_dir`, else TipMismatch. A self-review, of any risk, is SelfReview
    (self_review_why). `seen`:
    seen_models() for the entry; a model seen that is not its reviewer_model is ModelMismatch
    (model_mismatch_why). `said`: seen_verdicts() for the entry; a reviewer whose final report
    says SEND BACK, or has no `Verdict:` line, is ReviewerSaid (reviewer_verdict_why); so is one
    that does not name the tip (tip_why), one with no `Checks:` line or one lacking a CODE_CHECKS id (checks_why), and a plain LAND over a
    Done-when item it reports UNMET (done_when_why). `follow_ups`: `{id: (state, open, closes)}` of
    each --follow-up, `closes` whether the branch's landing would close it (follow_up_why), None
    not checked. `new`: new_sources() of the range, None not
    checked; when it lists any, `approval` (design_approval() of the branch) must name an approving
    design review (approval_why). Each refusal is ReviewerSaid. A High-risk
    verdict whose reviewer_model is not a strong-tier model is
    LightReview (tier_why); when it needs hosts.json "tiers" and they cannot be read, VerdictError
    (a configuration fault: nothing queued). Nothing seen or said is stored. `now`: a datetime for
    queued_utc."""
    why = ve.check(entry, stored=False)
    if why:
        raise ve.BadEntry(why)
    why = self_review_why(entry)
    if why:
        raise SelfReview(why)
    why = model_mismatch_why(entry, seen) if seen else None
    if why:
        raise ModelMismatch(why)
    for why in ((reviewer_verdict_why(entry, said) or tip_why(entry, said)
                 or checks_why(entry, said) or done_when_why(entry, said)) if said else None,
                follow_up_why(entry, follow_ups) if follow_ups is not None else None,
                approval_why(new, approval) if new is not None else None):
        if why:
            raise ReviewerSaid(why)

    def tiers():
        got = tier_models()
        if got[0] is None:                # a configuration fault, not a light review
            raise ve.VerdictError('the kit configuration cannot be read: hosts.json "tiers": %s; '
                               'nothing was queued' % got[2])
        return got
    why = tier_why(entry, False, tiers)
    if why:
        raise LightReview('%s; nothing was queued\n%s' % (why, TIER_INSTEAD))
    branch, tip = entry['branch'], entry['tip']
    path = ve.entry_path(common_dir, branch)
    head = head_of(common_dir, branch)
    if not head:
        raise TipMismatch('there is no branch %s' % branch)
    if head != tip:
        raise TipMismatch('%s is at %s, not the tip given %s' % (branch, head, tip))
    stored = dict(entry, records=list(entry['records']), queued_utc=utc(now), state=ve.QUEUED,
                  last_result=None)
    with _locked(common_dir):
        _load(path, branch)              # an unreadable entry, or another branch's, is not replaced
        return _write(path, stored), stored


def carry(common_dir, root, branch, base, now=None, checker=None):
    """Move `branch`'s queued verdict to the branch's head when the head carries it
    (docs/gate-landing-policy.md "Carrying a verdict forward"): `(path, stored entry)`, with tip the head
    and `carried` the facts kitlib.landing.carry.check gave for the commit first reviewed (the
    entry's carried.from, else its tip), the head and `base` (main as fetched, a full hash).
    `root`: a path in the repository, where git runs. None when nothing is queued for `branch`.

    CarryRefused, nothing written, when the entry is marked failed, is already at the head, or the
    head does not carry it; TipMismatch when there is no such branch; VerdictError when the entry
    or the branch moved while the check ran (outside the queue lock: git may be slow). `checker`:
    the check to run (default kitlib.landing.carry.check); `now`: a datetime for carried.utc."""
    path = ve.entry_path(common_dir, branch)
    with _locked(common_dir):
        entry = _load(path, branch)
    if entry is None:
        return None
    if entry['state'] != ve.QUEUED:
        raise CarryRefused('the verdict of %s is marked %s (%s): review and queue it again'
                           % (branch, entry['state'], entry['last_result'] or 'no reason given'))
    head = head_of(common_dir, branch)
    if not head:
        raise TipMismatch('there is no branch %s' % branch)
    if head == entry['tip']:
        raise CarryRefused('the verdict of %s is queued at its head %s already: nothing to carry'
                           % (branch, head[:10]))
    reviewed = entry[ve.CARRIED]['from'] if ve.CARRIED in entry else entry['tip']
    facts, why = (checker or carrymod.check)(root, reviewed, head, base)
    if facts is None:
        raise CarryRefused('%s at %s does not carry the verdict given at %s: %s'
                           % (branch, head[:10], reviewed[:10], why))
    stored = dict(entry, tip=head, carried=dict(facts, utc=utc(now)))
    why = ve.check(stored)
    if not why and (stored[ve.CARRIED]['from'] != reviewed or stored[ve.CARRIED]['main'] != base):
        why = 'carried.from or carried.main is not the commit asked about'
    if why:
        raise CarryRefused('the carry check gave facts that are not a carried record: %s' % why)
    with _locked(common_dir):
        if _load(path, branch) != entry:
            raise ve.VerdictError('the verdict of %s changed while its carry was checked: run carry '
                               'again' % branch)
        if head_of(common_dir, branch) != head:
            raise ve.VerdictError('%s moved while its carry was checked: run carry again' % branch)
        return _write(path, stored), stored


def scan(common_dir):
    """`(entries, bad)`: every well-formed entry, oldest first, and `[(path, why)]` for each file
    in the queue folder that is not one, a temp file a dead write left among them; each why ends
    with how to remove that file (tools/verdict.py drop only where drop removes it)."""
    folder = ve.queue_dir(common_dir)
    if not os.path.isdir(folder):
        return [], []
    with _locked(common_dir):
        try:
            names = sorted(os.listdir(folder))
        except OSError as e:
            raise ve.VerdictError('cannot list %s: %s' % (folder, e))
        return _scan(folder, names)


def _scan(folder, names):
    good, bad = [], []
    for name in names:
        path = os.path.join(folder, name)
        if name == LOCK_NAME:                # ours: scan holds it
            continue
        if name.startswith('.') and name.endswith('.tmp'):
            bad.append((path, 'a temp file a write that died left behind; %s' % BY_HAND))
            continue
        branch = ve.branch_of(name)
        if branch is None:
            bad.append((path, 'not a name a verdict entry file has; %s' % BY_HAND))
            continue
        try:
            entry = _load(path, branch)
        except OtherBranch as e:             # drop refuses it
            bad.append((path, '%s; %s' % (e, BY_HAND)))
            continue
        except ve.VerdictError as e:
            bad.append((path, '%s; remove it with tools/verdict.py drop %s, or by hand'
                        % (e, branch)))
            continue
        if entry is not None:
            good.append(entry)
    return order(good), bad


def entries(common_dir):
    """Every queued entry, oldest first. Raises VerdictError naming each file in the queue folder
    that is not a well-formed entry: a landing takes nothing from a queue it cannot read whole."""
    good, bad = scan(common_dir)
    if bad:
        raise ve.VerdictError('the verdict queue holds files that are not entries: %s'
                           % ' | '.join('%s: %s' % pb for pb in bad))
    return good


def order(items):
    """Oldest first; the branch name settles a tie. A malformed item sorts as text, never raises."""
    def key(e):
        e = e if isinstance(e, dict) else {}
        return str(e.get('queued_utc') or ''), str(e.get('branch') or '')
    return sorted(items, key=key)


def drop(common_dir, branch, tip=None):
    """Remove `branch`'s entry: True when one was removed, False when none is queued (or, with
    `tip`, the entry queued is for another tip and is kept). Without `tip` an unreadable entry
    file is removed too. OtherBranch, and nothing removed, when the file holds another branch's
    entry or, unreadable, has another branch's name in another case."""
    path = ve.entry_path(common_dir, branch)
    with _locked(common_dir):
        try:
            entry = _load(path, branch)
        except OtherBranch:
            raise
        except ve.VerdictError:
            if tip is not None:
                raise
            try:
                names = os.listdir(os.path.dirname(path))
            except OSError as e:
                raise ve.VerdictError('cannot list %s: %s' % (os.path.dirname(path), e))
            if os.path.basename(path) not in names:
                raise OtherBranch('%s is not named for %s (names that differ only in case share '
                                  'one file on Windows): nothing removed' % (path, branch))
        else:
            if entry is None or (tip is not None and entry['tip'] != tip):
                return False
        try:
            _retry(os.remove, path)
        except FileNotFoundError:
            return False
        except OSError as e:
            raise ve.VerdictError('cannot remove %s: %s' % (path, e))
        return True


def mark_failed(common_dir, branch, why, tip=None):
    """Mark `branch`'s entry failed with `why` (kept in last_result): True when marked, False when
    none is queued (or, with `tip`, the entry queued is for another tip and is left as is). A
    failed entry is never in a batch; a re-add queues it again."""
    if not isinstance(why, str) or not why.strip():
        raise ve.VerdictError('say why the landing failed')
    path = ve.entry_path(common_dir, branch)
    with _locked(common_dir):
        entry = _load(path, branch)
        if entry is None or (tip is not None and entry['tip'] != tip):
            return False
        entry.update(state=ve.FAILED, last_result=why.strip())
        _write(path, entry)
        return True


def expire(common_dir, items, main):
    """Drop each of the entries `items` that expired(): `[(entry, why)]` for those dropped. Git runs
    outside the queue lock; each drop is drop(tip=the entry's tip), so an entry re-added at another
    tip meanwhile is kept, and one that cannot be dropped (VerdictError) is kept too."""
    gone = []
    for e in items:
        why = ve.expired(common_dir, e, main)
        if not why:
            continue
        try:
            if drop(common_dir, e['branch'], tip=e['tip']):
                gone.append((e, why))
        except ve.VerdictError:
            continue
    return gone
