"""A submitted landing (docs/gate-landing.md "Submitting a landing"): `land.py --submit` and `gate.py land
--submit` start the same landing as a detached, windowless process and return at once.

  submit_landing  land.py --submit: its flags made into the arguments below, then submit
  submit    check the arguments (USAGE); with `reviewed_by` (both tools pass it), check that each
            branch has a verdict queued at its tip and that the submission names its reviewer
            (named_review: a missing or miscounted --reviewed-by is USAGE with an `Instead:`
            line, a wrong id or no usable verdict REFUSED, nothing written); refuse, writing
            nothing, while a branch's landing runs
            in a live process or once a branch landed at its tip (blocked); write each branch's
            `running` land record (one run_id for the batch, no pid yet), start the tool again,
            detached, with `--submitted <payload>`, wait for it to record itself (claim), and
            give a `REVIEW <branch> <tip>: ...` line for each branch with a verdict queued at
            its tip (review_lines), then the last line `SUBMITTED <branch>[+<branch>...] tip
            <sha>[,<sha>] wait: python <kit>/tools/gate.py wait-result <branch> --tip <sha>
            --kind land -C <main checkout>` (wait_line; a batch's last branch and tip), and
            prune old submissions' files (prune)
  prune     delete the payload and output files of submissions older than detached.KEEP_S
            whose run no land record has running
  restore   the payload, read back by the detached tool: the result.Run of each branch (the same
            run_id and started_at), the output file and the land records those runs replaced,
            for kitlib.landing.lander.Lander(submitted=...); it writes its own pid into the records.
            Only the payload submit wrote for this landing, read with the token submit gave the
            detached tool (else Untrusted, with nothing written: Trust, below)
  abandon   the detached tool that cannot read its payload (at the path submit names it)
            finishes the submission's records `refused`, found by the run_id in the payload's name
  again_args, child_args, restore_landing  the one copy of what both tools build and do around
            a submission: the Instead: command's arguments, the detached landing's arguments
            (each tool's order kept, named in their docstrings), and the --submitted run's
            restore, redirect and refusal
  follow    `land.py --wait-result --submit`, once submit gave OK, and result_of: wait for the
            batch's last land record to be final (result.wait), then up to EXIT_WAIT_S for the
            landing's process to exit, and give the outcome's own lines from the output file
            (those after its last `result record:` line, at most BLOCK_MAX), then each branch's
            RESULT line and record (result.result_lines, as gate.py wait-result gives them), the
            code the last record's; the one place a landing's result lines are put together
  result_of a submission's answer by its run id alone (find_submission, under the machine's
            result folder): follow, capped at RESULT_WAIT_S, only that run's records answering
            and the land ledger's line of the run when a later run replaced its record
            (ledger_reader); SUPERSEDED (4) when neither answers and another run's record is the
            branch's, PENDING (result.TIMEOUT, 7) while it runs

The detached tool is started the way `machine_lock.py run --detach` starts its wrapper
(kitlib.lock.detach, "Why WMI" and "Why the carrier"): `create` asks Win32_Process.Create, through
PowerShell's CIM cmdlets, to start detached.command's argv: the pythonw.exe beside this interpreter
running the carrier tools/no_window.py beside the tool, which starts the python.exe beside it
running the tool with CREATE_NO_WINDOW and waits for it. WMI's process is outside this process tree
and its job (it outlives the shell and the agent that submitted it); pythonw has no console, so the
tool gets a console with no window, and nothing rests on ShowWindow. The pid detached.detach gives
is the carrier's: it ends with the tool's exit code, and it runs from the same folder (a pinned
export). The tool is the python.exe the carrier started (kitlib.lock.detach.wrapper_pid finds it),
which outlives a carrier that is killed: the export is leased to both pids, and the claim watches
and records the tool's pid (the carrier's when the tool was not found). A missing pythonw.exe,
carrier or python.exe starts nothing. Its
environment is this one, less the machine lock's MACHINE_LOCK_RUN (the landing books its own slot,
never one nested in the submitter's run) and with MACHINE_LOCK_ORIGIN, this process's ancestry, so
the machine lock gives the detached slot the submitter's role. A tool run from an export of pushed
main (kitlib.gate.pin) keeps KIT_PINNED, so the detached tool runs from the same export, and
pin.lease_child leases the export for the carrier and for the tool, one lease each.

Every outcome of the detached landing ends in a final land record per branch, refusals included:
the records were written `running` before the start, and Lander.run finishes them whatever the
landing does (an exception: `error`). A start that fails finishes them `refused` here; a payload
the detached tool cannot read, `refused` there (abandon); a detached tool that dies before it
records itself, `error` here (claim); one that dies later, `error` by the first result.wait that
sees it gone. Files, in the result folder (kitlib.gate.result.result_dir:
<dev_drive>/pm-kit/kit-gate-result/<repo key>): <stem>.land.json per branch (the record), and, named by the batch's first branch and the run_id,
<stem>.<run_id>.land.submit (the payload) and <stem>.<run_id>.land.log (the detached tool's
output, the records' `log` until a merged gate names its own); each submission deletes the old
ones (prune). Nothing here prints or exits.

Folding (docs/gate-landing.md "Folding queued submissions"; the protocol at `turn` below): the payload
also keeps the landing's flags (flags_of). A submitted landing at its turn folds the submissions
queued behind it into its batch (foldable, take: their records then name its run in folded_into
and its pid), and gives back what it does not land (give_back). A folded landing's process, at
its turn or when its booking fails, finds its records folded (turn: FOLDED, or WAIT while the
folding landing runs), says so in its output and ends, writing nothing; follow then gives the
outcome from the folding landing's output. `land.py --queue` names the folds (folded).

Trust: `--submitted <payload>` is a flag any caller can pass, and the landing it runs writes the
records and the output the payload names, so restore runs only a payload submit itself wrote for
this landing. submit draws a token (secrets), writes its sha256 into the payload and gives the
token to the detached tool alone, in its environment (TOKEN_ENV; never on a command line or on
disk); restore takes it out of this process's environment first, so nothing the landing runs
inherits it. It then needs the payload at the path files() names for the landing's branches and
the run_id in the payload's name, and a token, before it opens the payload; then (untrusted_why)
the token matching the payload's hash, the payload's runs being the landing's own arguments in
order (branch, tip, --expect-main as base, the run_id of its name), its output files()'s, and each
branch's land record still running for that run_id, unclaimed or claimed by this process or its
parent (the carrier: claim's pid when the landing was not found). A payload that fails any of
these is Untrusted: no record is written and nothing is abandoned; the tool refuses on stderr
(untrusted_line), and when the payload is at the path submit names that line is also appended to
the submission's output (untrusted_refusal), which the records name as their log, so a detached
landing's reason outlives its hidden console. One at the path submit names, read with a token,
that cannot be read or has an older kit's schema is a SubmitError: abandon finishes its records.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import types

from kitlib import gate as G
from kitlib.pluginsource import layout as plugin_layout
from kitlib.fs import atomic
from kitlib.gate import detached
from kitlib.gate import pin
from kitlib.gate import result
from kitlib.landing import verdicts
from kitlib.git import repo
from kitlib.lock import detach as lockdetach
from kitlib.proc import process
from kitlib.records import gate_ok, verdict_entry

FLAG = '--submitted'
# The submission's naming of the review each branch lands on (named_review): shown on the command
# line, where the host's permission check reads it; the verdict itself is in the queue.
REVIEWED_BY = '--reviewed-by'
ID_SPLIT = re.compile(r'[/,;\s]+')
# 2: the token's hash (token_sha256) and restore's checks (Trust, above). A schema-1 payload, an
# older kit's, is a SubmitError: its records are finished refused, and it is submitted again.
SCHEMA = 2
TOKEN_ENV = 'KIT_LAND_SUBMIT_TOKEN'
PAYLOAD_EXT = '.land.submit'
OUTPUT_EXT = '.land.log'
# How long submit() waits for the detached landing to record itself (its pid in the records).
CLAIM_WAIT_S = 15.0
CLAIM_POLL_S = 0.25
LANDED = ('pass', 'landed-ungated')    # landed-ungated: an old record's (exit 9 is retired)
# follow: how long, once the last record is final, it waits for the landing's process to exit
# (after its records it appends the land ledger and posts the hub feed, 3 s an event, then prints
# its outcome lines), and the most outcome lines it gives from the output file.
EXIT_WAIT_S = 60.0
EXIT_POLL_S = 0.25
BLOCK_MAX = 60
RESULT_WAIT_S = 10.0    # result_of: the most one call waits for a landing's answer
RECORD_LINE = 'result record: '     # result.Run's progress line: the outcome's lines follow the last


class SubmitError(Exception):
    """A payload, at the path submit names it, that cannot be read back."""


class Untrusted(Exception):
    """A payload restore does not run (Trust, in the module docstring): nothing was written. Not
    a SubmitError, which abandon answers by finishing the records the payload's name points at.
    `log`: the submission's output when the payload is at the path submit names, else None."""

    def __init__(self, why, log=None):
        super().__init__(why)
        self.log = log


def untrusted_line(payload, why):
    """The tools' refusal of an Untrusted payload, written to stderr."""
    return 'REFUSED: %s %s: %s; nothing was changed' % (FLAG, payload, why)


def untrusted_refusal(payload, e):
    """untrusted_line for the Untrusted `e`, appended to its `log` too when it has one (the
    detached landing's stderr is a hidden console): the tools write it to stderr."""
    line = untrusted_line(payload, e)
    if e.log:
        _note(e.log, line)
    return line


def token_digest(token):
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def files(root, branches, run_id):
    """(payload, output): the submission's files, named by the batch's first branch and the
    submission's run_id (every record of the batch carries it), so no submission overwrites
    another's."""
    folder = result.result_dir(root)
    stem = '%s.%s' % (result.file_stem(branches[0]), run_id)
    return (os.path.join(folder, '%s%s' % (stem, PAYLOAD_EXT)),
            os.path.join(folder, '%s%s' % (stem, OUTPUT_EXT)))


def run_id_of(payload):
    """The run_id a payload file is named by (files()), or None."""
    name = os.path.basename(payload or '')
    if not name.endswith(PAYLOAD_EXT):
        return None
    rid = name[:-len(PAYLOAD_EXT)].rsplit('.', 1)[-1]
    return rid if result.RUN_ID.fullmatch(rid) else None


def prune(root, now=None, keep_s=detached.KEEP_S):
    """Delete the payload and output files (files()) in the result folder modified more than
    `keep_s` seconds before `now` (default: the time now) whose run_id no land record names with
    a verdict that is not final (running: a submitted landing's records are running from the
    submission, through its wait in the queue, until it ends; a record with no verdict counts as
    running). A land record that cannot be read may be such a run, so then nothing is deleted. A
    file that cannot be deleted (in use: the detached landing holds its output open) is left
    (detached.prune_aged). The paths deleted; never raises."""
    try:
        folder = result.result_dir(root)
        names = os.listdir(folder)
    except (OSError, result.ResultError):
        return []
    running = set()
    for name in names:
        if not name.endswith('.land.json'):
            continue
        rec, why = result.read_path(os.path.join(folder, name))
        if rec is None:
            if why == 'none':       # replaced or removed since the listing
                continue
            return []
        if rec.get('verdict') in (None, result.RUNNING):
            running.add(rec.get('run_id'))
    return detached.prune_aged(folder, (PAYLOAD_EXT, OUTPUT_EXT), running, keep_s, now)


def child_env(environ=None, token=None):
    """The detached tool's environment: detached.base_env, with the submission's `token` in
    TOKEN_ENV (never one inherited)."""
    env = detached.base_env(environ)
    env.pop(TOKEN_ENV, None)
    if token is not None:
        env[TOKEN_ENV] = token
    return env


def _arg(path):
    return '"%s"' % path if ' ' in path else path


def wait_line(branches, tips, root, kit=None):
    """The SUBMITTED line. Its wait command waits on the batch's last branch: each branch has its
    own land record, but a batch has one outcome, which Lander.run writes into the records in the
    batch's order, so the last branch's record is final only once every branch's is. The command
    names the repository with -C: the main checkout of `root` (where the landing runs, and a
    checkout no cleanup removes), or `root` itself when git cannot place it. Every checkout of the
    repository has the one result folder (kitlib.gate.result.result_dir), so any of them reads
    the same record."""
    kit = kit or plugin_layout.live_root()
    main = repo.main_checkout_toplevel(root) or root
    return 'SUBMITTED %s tip %s wait: python %s wait-result %s --tip %s --kind land -C %s' % (
        '+'.join(branches), ','.join(tips), _arg(os.path.join(kit, 'tools', 'gate.py')),
        branches[-1], tips[-1], _arg(main))


def _write_json(path, data):
    atomic.write_text(path, json.dumps(data, sort_keys=True, indent=1) + '\n', makedirs=True)


def _refused(runs, why):
    out = G.Outcome(G.REFUSED, ['REFUSED: %s; nothing was changed' % why])
    for rr in runs:
        rr.finish(out)
    return out


def blocked(root, branches, tips):
    """Why the land records of `branches` stop a submission, or None: a branch's landing is
    running and its process lives (result.running_state 'live'; a dead or unknown one does not
    count), or a branch already landed at its tip (verdict pass, or an old record's landed-ungated).
    A record in the old folder counts too (result.read): an older kit's landing writes there.
    Read only."""
    for b, t in zip(branches, tips):
        rec, _ = result.read(root, b, 'land')
        if not isinstance(rec, dict):
            continue
        if result.running_state(rec) == 'live':
            return 'a landing of %s is already running (run %s, pid %s, tip %s); wait for it ' \
                   'with gate.py wait-result %s --tip %s --kind land' % (
                       b, rec.get('run_id'), rec.get('pid') or 'not recorded yet',
                       str(rec.get('tip'))[:10], b, rec.get('tip'))
        got = rec.get('tip')
        if (rec.get('verdict') in LANDED and isinstance(got, str)
                and got.lower() == t.lower()):
            return '%s at %s already landed (run %s, %s)' % (
                b, t[:10], rec.get('run_id'), rec.get('summary'))
    return None


def reviewer_ids(entry):
    """The ids a verdict entry's `reviewer_id` lists, split as kitlib.landing.verdicts.is_author splits
    it (on `/`, `,`, `;` or white space); the whole value when that leaves none."""
    ids = [i for i in ID_SPLIT.split(entry['reviewer_id'].strip()) if i]
    return ids or [entry['reviewer_id']]


def again_line(tool, args, ids, kit=None):
    """The `Instead:` command of a submission that did not name its reviewers: `python
    <kit>/tools/<tool> <args> --reviewed-by <id> ... --submit`, in the land permission rule's form
    (docs/allow-rules.md: --submit last, nothing after it). Forward slashes in the script's path,
    since the rules deny a backslash; an argument holding a space is double-quoted."""
    kit = (kit or plugin_layout.live_root()).replace('\\', '/').rstrip('/')
    words = list(args)
    for i in ids:
        words += [REVIEWED_BY, i]
    return 'python %s/tools/%s %s --submit' % (kit, tool, ' '.join(_arg(w) for w in words))


# The two tools that submit a landing, by the name again_line gives them. Their arguments differ
# (landing_args): `gate.py land` lands one branch, `land.py` a batch.
GATE_TOOL, LAND_TOOL = 'gate.py', 'land.py'


def _landing_tail(a, log_dir):
    """The arguments after the branches, tips and base that both tools write alike, in this order:
    --summary, --wait, --log-dir (`log_dir`: as given or absolute, the caller's choice), then the
    switches --fresh, --keep-branch."""
    args = []
    if a.summary:
        args += ['--summary', a.summary]
    if a.wait is not None:
        args += ['--wait', str(a.wait)]
    if log_dir:
        args += ['--log-dir', log_dir]
    return args + [flag for flag, on in (('--fresh', a.fresh), ('--keep-branch', a.keep_branch))
                   if on]


def again_args(tool, a, root, branches, tips):
    """The submission's arguments for the Instead: command of one that did not name its
    reviewers (again_line): -C `root` absolute with forward slashes, --log-dir as given. `a`: the
    tool's parsed arguments (expect_main, summary, wait, log_dir, fresh, keep_branch, and
    for land.py wait_result). Where the two tools differ:
      gate.py  `land BRANCH -C ROOT --expect-tip SHA [--expect-main SHA]` then the tail
      land.py  `-C ROOT BRANCH... --expect-tip SHA... [--expect-main SHA]` (the land permission
               rule's order, docs/allow-rules.md), the tail, then --wait-result when given"""
    fwd = root.replace('\\', '/')
    if tool == GATE_TOOL:
        args = ['land'] + list(branches) + ['-C', fwd]
    else:
        args = ['-C', fwd] + list(branches)
    for tip in tips:
        args += ['--expect-tip', tip]
    if a.expect_main:
        args += ['--expect-main', a.expect_main]
    args += _landing_tail(a, a.log_dir)
    if tool == LAND_TOOL and a.wait_result:
        args.append('--wait-result')
    return args


def child_args(tool, a, root, branches, tips):
    """The arguments of the detached landing a --submit starts (submit's `child_args`): the
    landing's own, -C `root` and --log-dir absolute, never --wait-result. `a` as again_args.
    Where the two tools differ:
      gate.py  `land BRANCH -C ROOT --expect-tip SHA [--expect-main SHA]` then the tail
      land.py  `-C ROOT [--expect-main SHA] --expect-tip SHA...`, the tail, then BRANCH..."""
    log_dir = os.path.abspath(a.log_dir) if a.log_dir else a.log_dir
    base = ['--expect-main', a.expect_main] if a.expect_main else []
    tip_args = []
    for tip in tips:
        tip_args += ['--expect-tip', tip]
    if tool == GATE_TOOL:
        return (['land'] + list(branches) + ['-C', root] + tip_args + base
                + _landing_tail(a, log_dir))
    return ['-C', root] + base + tip_args + _landing_tail(a, log_dir) + list(branches)


def restore_landing(root, payload, branches, tips, expect_main=None):
    """`--submitted <payload>` read back by either tool's detached landing: (submitted, Outcome).
    Restored (restore): its output then goes to the submission's output file
    (detached.redirect_output), and the Outcome is OK, its lines a WARNING when that file could not
    be opened (the output stays on the hidden console). Not restored, submitted None and the Outcome
    REFUSED: an Untrusted payload's one line (untrusted_refusal, also in the submission's log), with
    the fact stderr=True, no record written; a payload that cannot be read (SubmitError), abandon's
    Outcome, its records finished refused."""
    try:
        sub = restore(root, payload, branches, tips, expect_main=expect_main)
    except Untrusted as e:      # also in the submission's log: stderr may be hidden
        return None, G.Outcome(G.REFUSED, [untrusted_refusal(payload, e)], stderr=True)
    except SubmitError as e:    # its records are finished, never left running
        return None, abandon(root, payload, str(e))
    lines = []
    if sub.get('output'):
        try:
            detached.redirect_output(sub['output'])
        except OSError as e:
            lines.append('WARNING: the output stays on the hidden console: %s' % e)
    return sub, G.Outcome(G.OK, lines)


def named_review(root, branches, tips, given, again=None):
    """None when every branch has a verdict queued at its tip (kitlib.landing.verdicts) and `given`,
    the submission's --reviewed-by ids, names each one's reviewer, in order: an id the entry's
    `reviewer_id` lists, or that whole value, case aside (reviewer_ids). Else an Outcome, with
    nothing read beyond the queue and nothing written: REFUSED for the first branch, in order,
    whose entry is missing, cannot be used, is marked failed or is at another tip (the landing
    would refuse it too: docs/gate-landing-policy.md "Strict paths"), then USAGE when `given` is not one id per
    branch, its `Instead:` line `again(ids)` with the first id each entry lists, then REFUSED for
    the first id that is not its branch's reviewer, with no `Instead:` line (the review named is
    not the one on record: the caller finds out which is meant). This shows the review on the
    command line; the landing's own checks still decide (Lander.verdict_check)."""
    common, why = repo.common_dir(root)
    if not common:
        return G.Outcome(G.REFUSED, ['REFUSED: the verdict queue cannot be found: %s; nothing '
                                     'was changed' % why])
    entries = []
    for b, t in zip(branches, tips):
        try:
            e = verdicts._load(verdict_entry.entry_path(common, b), b)
        except verdict_entry.VerdictError as x:
            return _refused([], 'the verdict entry of %s cannot be used: %s' % (b, x))
        if e is None:
            return _refused([], '%s lands only with a verdict queued at its tip, and none is '
                                'queued for it: queue it with tools/verdict.py add' % b)
        if e['state'] != verdict_entry.QUEUED:
            return _refused([], 'the verdict of %s is marked failed (%s): queue it again with '
                                'tools/verdict.py add' % (b, e['last_result']))
        if e['tip'].lower() != t.lower():
            return _refused([], 'the verdict of %s was given at %s, and the submission names %s: '
                                'review and queue that tip, or carry the verdict (tools/verdict.py '
                                'carry) when a main sync is all that changed' % (b, e['tip'], t))
        entries.append(e)
    if len(given) != len(branches):
        lines = ['USAGE: a submission names the review each branch lands on: one %s <reviewer '
                 'id> per branch, in --expect-tip\'s order, the reviewer_id of its verdict queued '
                 'at its tip (%d given for %d branch%s); nothing was changed' % (
                     REVIEWED_BY, len(given), len(branches), '' if len(branches) == 1 else 'es')]
        if again is not None:
            lines.append('Instead: %s' % again([reviewer_ids(e)[0] for e in entries]))
        return G.Outcome(G.USAGE, lines)
    for b, e, g in zip(branches, entries, given):
        names = [i.casefold() for i in reviewer_ids(e)] + [e['reviewer_id'].strip().casefold()]
        if g.strip().casefold() not in names:
            return _refused([], '%s %s for %s is not the reviewer of its verdict queued at %s: '
                                '%s by %s/%s (%s); name the review that verdict records, or queue '
                                'the one you mean (tools/verdict.py add)' % (
                                    REVIEWED_BY, g, b, e['tip'], e['verdict'], e['reviewer'],
                                    e['reviewer_model'], e['reviewer_id']))
    return None


def submit(root, tool_file, child_args, branches, tips, expect_main=None, environ=None,
           detach_fn=None, kit=None, now=None, claim_wait_s=CLAIM_WAIT_S,
           clock=time.monotonic, sleep=time.sleep, landing_of=None, reviewed_by=None,
           again=None):
    """Start the landing of `branches` at `tips` detached: `tool_file` (tools/land.py or
    tools/gate.py) again with `child_args` (the landing's own arguments, -C absolute) and
    `--submitted <payload>`. An Outcome: OK with the REVIEW lines (review_lines) and the
    SUBMITTED line last, once old submissions' files are pruned (prune), USAGE for arguments the
    landing would refuse as usage (nothing written), with `reviewed_by` (the --reviewed-by ids;
    None checks nothing, for a caller other than the two tools) named_review's USAGE or REFUSED
    with `again` its Instead: command (nothing written), REFUSED with nothing written when a
    branch's landing is running or it landed at its tip already (blocked), REFUSED when the
    records or the payload cannot be written or the start fails (records written are finished
    `refused`), or when the detached landing died before it recorded itself (claim: its
    records are finished `error`). OK's facts: pid, payload, output and run_id (result_of's id). The
    export a pinned tool runs from is leased to the carrier `detach` started and to the landing
    (`landing_of(carrier)`, default kitlib.lock.detach.wrapper_pid; the tests' stand-in), and the
    claim watches the landing, or the carrier when no landing was found."""
    from kitlib.landing.lander import Lander   # imports nothing from here; late, as runner does
    branches, tips = list(branches), list(tips)
    why = Lander(root, branches, expect_main, tips).usage()
    if why:
        return G.Outcome(G.USAGE, ['USAGE: %s' % why])
    if reviewed_by is not None:
        out = named_review(root, branches, tips, list(reviewed_by), again)
        if out is not None:
            return out
    run_id = result.new_run_id()
    try:
        payload, output = files(root, branches, run_id)
    except result.ResultError as e:
        return G.Outcome(G.REFUSED, ['REFUSED: %s; nothing was changed' % e])
    why = blocked(root, branches, tips)
    if why:
        return G.Outcome(G.REFUSED, ['REFUSED: %s; nothing was changed' % why])
    replaced = []
    for b in branches:
        rec, _ = result.read(root, b, 'land', legacy=False)    # the records the new ones replace
        if isinstance(rec, dict):
            replaced.append(rec)
    runs = []
    for b, t in zip(branches, tips):
        rr = result.Run(root, 'land', b, t, base=expect_main)
        # One run_id for the batch: the payload is named by it, so a landing that cannot read
        # its payload still finds its records (abandon). No pid until the landing records itself.
        rr.run_id, rr.pid, rr.ctime = run_id, None, None
        path, line = rr.start(log=output)
        if path is None:
            return _refused(runs, 'the submission: %s' % line)
        runs.append(rr)
    token = secrets.token_hex(16)
    try:
        _write_json(payload, {'schema': SCHEMA, 'output': output, 'replaced': replaced,
                              'token_sha256': token_digest(token),
                              'flags': flags_of(child_args),
                              'runs': [{'branch': rr.branch, 'tip': rr.tip, 'base': rr.base,
                                        'run_id': rr.run_id, 'started_at': rr.started_at}
                                       for rr in runs]})
        with open(output, 'a', encoding='utf-8', newline='\n') as f:
            f.write('=== landing %s at %s submitted %s\n' % (
                '+'.join(branches), ','.join(t[:10] for t in tips), runs[0].started_at))
    except OSError as e:
        return _refused(runs, 'the submission could not write %s: %s' % (payload, e))
    argv = detached.command(tool_file, list(child_args) + [FLAG, payload])
    env = child_env(environ, token)
    pid, why = (detach_fn or detached.detach)(argv, root, env)
    if pid is None:
        return _refused(runs, 'the landing could not be started: %s' % why)
    landing = _landing(pid, landing_of)
    for p in (pid, landing):
        if p is None:
            continue
        try:
            pin.lease_child(tool_file, p, env)
        except OSError as e:    # the landing runs; a later pin may prune its export under it
            _note(output, 'WARNING: the pinned export could not be leased for pid %d: %s' % (p, e))
    died = claim(root, runs, landing or pid, output, claim_wait_s, clock=clock, sleep=sleep)
    if died:
        return G.Outcome(G.REFUSED, ['REFUSED: %s; nothing was changed; its output: %s' % (
            died, output)], pid=pid, payload=payload, output=output)
    try:
        prune(root, now=now)
    except Exception:   # noqa: BLE001 - the landing is submitted whatever the prune meets
        pass
    return G.Outcome(G.OK, review_lines(root, branches, tips) + [wait_line(branches, tips, root, kit)],
                     pid=pid, payload=payload, output=output, run_id=run_id)


def submit_landing(root, tool_file, branches, tips, reviewed_by, expect_main=None, summary=None,
                   fresh=False, keep_branch=False, wait=None, log_dir=None, wait_result=False,
                   environ=None):
    """`land.py --submit`: submit the landing of `branches` at `tips` by tools/land.py
    (`tool_file`), naming each branch's reviewer in `reviewed_by`. The flags are land.py's own;
    they make the arguments child_args and again_args read, as land.py parses them. submit's
    Outcome."""
    a = types.SimpleNamespace(expect_main=expect_main, summary=summary, fresh=fresh,
                              keep_branch=keep_branch, wait=wait, log_dir=log_dir,
                              wait_result=wait_result)
    branches, tips = list(branches), list(tips)
    return submit(root, tool_file, child_args(LAND_TOOL, a, root, branches, tips), branches, tips,
                  expect_main=expect_main, environ=environ, reviewed_by=reviewed_by,
                  again=lambda ids: again_line(LAND_TOOL, again_args(LAND_TOOL, a, root, branches,
                                                                     tips), ids))


def review_lines(root, branches, tips):
    """`REVIEW <branch> <tip>: <verdict> by <reviewer>/<model> (<id>)[, carried from <sha> over N
    main merge(s)]` for each branch with a verdict queued at the tip submitted
    (kitlib.landing.verdicts), so the submission shows the review on record. Read only, and only for
    the reader: a branch with no entry at its tip, or a queue that cannot be read, has no line
    (the landing's own checks decide; this decides nothing)."""
    common, _ = repo.common_dir(root)
    if not common:
        return []
    lines = []
    for b, t in zip(branches, tips):
        try:
            e = verdicts._load(verdict_entry.entry_path(common, b), b)
        except verdict_entry.VerdictError:
            continue
        if e is None or e['state'] != verdict_entry.QUEUED or e['tip'].lower() != t.lower():
            continue
        c = e.get(verdict_entry.CARRIED)
        more = ''
        if c:
            n = len(c['merges'])
            more = ', carried from %s over %d main merge%s' % (c['from'], n, '' if n == 1 else 's')
        lines.append('REVIEW %s %s: %s by %s/%s (%s)%s' % (
            b, e['tip'], e['verdict'], e['reviewer'], e['reviewer_model'], e['reviewer_id'], more))
    return lines


class ResultFolder(str):
    """A result folder given to follow in place of a checkout: the folder of a submission found
    by its id (result_of), whose records are read there with no checkout."""


def follow(root_or_folder, branches, tips, output, run_id=None, timeout_s=None,
           exit_wait_s=EXIT_WAIT_S, read=None, poll_s=result.POLL_S, clock=time.monotonic,
           sleep=time.sleep, alive=None):
    """The landing `submit` started for `branches` at `tips`, followed to its end: the one
    assembler of a landing's result lines, for `land.py --wait-result --submit` and result_of.
    An Outcome whose lines are a WARNING when its process had not exited `exit_wait_s` after the
    last record went final (the lines are then what the output held), the outcome's lines from
    `output` (outcome_block), then result.result_lines for each branch in batch order; its code
    the last record's code, FAILED when that is null (error). With no `timeout_s` the wait has
    no end of its own: the landing bounds it ("landing".wait_s, then its run), and a record whose
    process died is finished `error` (result.wait). Each branch before the last is read once, its
    record final before the last's (Lander.run's order); one that is not is a WARNING with its
    wait-result command. Ctrl+C is raised to the caller: the landing goes on.
    `root_or_folder`: a checkout of the repository, or a ResultFolder. `run_id` (result_of): only
    that run's records answer, and `read(branch)` (the land ledger's line of that run, the
    authority once a later run replaced the record) answers when the record does not; a branch
    whose record another run replaced with no answer of this run is `SUPERSEDED land <branch>
    <id> by <other id>`, REFUSED (4). Past `timeout_s` with no answer: `PENDING land <branch> at
    <tip10>: ...`, result.TIMEOUT (7)."""
    branches, tips = list(branches), list(tips)
    alive = alive or process.alive
    folder = root_or_folder if isinstance(root_or_folder, ResultFolder) else None
    root = None if folder is not None else root_or_folder
    try:
        if run_id is None:
            last, _ = result.wait(root, branches[-1], tips[-1], 'land', timeout_s=timeout_s,
                                  poll_s=poll_s, clock=clock, sleep=sleep, folder=folder)
        else:
            end = None if timeout_s is None else clock() + timeout_s
            while True:
                last, other = _answer(root, folder, branches[-1], tips[-1], run_id, read)
                if last is not None:
                    break
                if other:
                    return G.Outcome(G.REFUSED, ['SUPERSEDED land %s %s by %s: a later landing '
                                                 'of the branch replaced its result record, and '
                                                 'the land ledger has no line of this run' % (
                                                     branches[-1], run_id, other)],
                                     run_id=run_id, by=other)
                if end is not None and clock() >= end:
                    break
                sleep(poll_s if end is None else max(0.0, min(poll_s, end - clock())))
    except result.ResultError as e:
        return G.Outcome(G.FAILED, ['WARNING: the land record of %s cannot be waited for: %s; '
                                    'the landing goes on' % (branches[-1], e)])
    if last is None:
        again = ('call land_result %s again' % run_id if run_id else
                 'wait for it with gate.py wait-result %s --tip %s --kind land' % (
                     branches[-1], tips[-1]))
        return G.Outcome(result.TIMEOUT, ['PENDING land %s at %s: %s' % (
            branches[-1], tips[-1][:10], again)], run_id=run_id)
    lines = []
    pid, ctime = last.get('pid'), last.get('ctime')
    if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0:
        end = clock() + max(0.0, exit_wait_s)
        while True:
            try:
                up = alive(pid, ctime if isinstance(ctime, int) else None)
            except Exception:   # noqa: BLE001 - not surely running: read what the output holds
                up = False
            if not up:
                break
            if clock() >= end:
                lines.append('WARNING: the landing process (pid %d) had not exited %d s after its '
                             'result record; the lines below are what its output %s held then'
                             % (pid, exit_wait_s, output))
                break
            sleep(max(0.0, min(EXIT_POLL_S, end - clock())))
    into = last.get('folded_into')
    if into:            # landed in another landing's batch: its outcome is in that one's output
        anchor = output_of_run(root, into, folder=folder)
        lines.append('FOLDED: the landing of %s was folded into the batch of the landing run %s; '
                     'its outcome, from that landing\'s output %s:' % (
                         '+'.join(branches), into, anchor or '(not found)'))
        if anchor:
            output = anchor
    lines += outcome_block(output)
    for b, t in zip(branches[:-1], tips[:-1]):
        try:
            if run_id is None:
                rec, _ = result.wait(root, b, t, 'land', timeout_s=0, clock=clock, sleep=sleep,
                                     folder=folder)
            else:
                rec, _ = _answer(root, folder, b, t, run_id, read)
        except result.ResultError:
            rec = None
        if rec is None:
            lines.append('WARNING: no final land record of %s at %s yet; wait for it with '
                         'gate.py wait-result %s --tip %s --kind land' % (b, t[:10], b, t))
            continue
        lines += result.result_lines(rec, 'land', b)
    lines += result.result_lines(last, 'land', branches[-1])
    code = last.get('code')
    if not isinstance(code, int) or isinstance(code, bool):
        code = G.FAILED
    return G.Outcome(code, lines, run_id=run_id) if run_id else G.Outcome(code, lines)


def _answer(root, folder, branch, tip, run_id, read):
    """(answer, other) for follow's run `run_id` on `branch`: its final land record (a running one
    whose process died is finished `error`, result.wait), else read(branch), the land ledger's
    line of the run; else (None, the run_id of the record that replaced the run's), or (None,
    None) while the run's own record is the branch's (or there is none to tell). The ledger is
    read again after a replacement is seen: the run may have finished in between."""
    rec, _ = result.wait(root, branch, tip, 'land', timeout_s=0, folder=folder,
                         accept=lambda r: r.get('run_id') == run_id)
    if rec is not None:
        return rec, None
    line = read(branch) if read else None
    if line is not None:
        return line, None
    if folder is not None:
        now, _ = result.read_path(os.path.join(folder, result._file_name(branch, 'land')))
    else:
        now, _ = result.read(root, branch, 'land', legacy=False)
    other = now.get('run_id') if isinstance(now, dict) else None
    if not other or other == run_id:
        return None, None
    line = read(branch) if read else None
    return (line, None) if line is not None else (None, other)


def find_submission(run_id):
    """`(folder, branches, tips, output, None)` of the submission `run_id` under
    result.machine_root() (its payload, files()), else `(None, None, None, None, why)`. The id
    is checked (result.RUN_ID) before any file is read; the payload must name the run at the
    paths files() gives it."""
    none = (None, None, None, None)
    if not isinstance(run_id, str) or not result.RUN_ID.fullmatch(run_id):
        return none + ('a run id is 16 lower-case hex digits, not %r' % (run_id,),)
    try:
        top = result.machine_root()
        repos = sorted(os.listdir(top))
    except (OSError, result.ResultError) as e:
        return none + ('no landing run %s on this machine: %s' % (run_id, e),)
    end = '.%s%s' % (run_id, PAYLOAD_EXT)
    for name in repos:
        folder = os.path.join(top, name)
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            continue
        for n in names:
            if not n.endswith(end):
                continue
            payload = os.path.join(folder, n)
            try:
                with open(payload, encoding='utf-8') as f:
                    data = json.loads(f.read())
                runs = data['runs']
                branches = [r['branch'] for r in runs]
                tips = [r['tip'] for r in runs]
                ids = set(r['run_id'] for r in runs)
                output = data['output']
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
                return none + ('the payload %s cannot be read: %s' % (payload, e),)
            if not branches or ids != {run_id} or not all(
                    isinstance(b, str) and b for b in branches):
                return none + ('the payload %s does not name run %s' % (payload, run_id),)
            stem = os.path.join(folder, '%s.%s' % (result.file_stem(branches[0]), run_id))
            if not _same_path(payload, stem + PAYLOAD_EXT) or not isinstance(output, str) \
                    or not _same_path(output, stem + OUTPUT_EXT):
                return none + ('the payload %s does not name run %s' % (payload, run_id),)
            return folder, branches, tips, output, None
    return none + ('no landing run %s on this machine: an unknown id, or one whose submission '
                   'was pruned (after %d days)' % (run_id, detached.KEEP_S // 86400),)


def result_of(run_id, wait_s=RESULT_WAIT_S, poll_s=result.POLL_S, clock=time.monotonic,
              sleep=time.sleep, alive=None):
    """The answer for the submitted landing `run_id` (submit's run_id), waiting up to `wait_s`
    for it: follow's Outcome on the submission found by its id (find_submission), its records
    read in their result folder, only this run's answering, the land ledger read when its record
    was replaced (ledger_reader), with no wait for the process's exit (EXIT_WAIT_S does not fit
    in the cap). USAGE for a malformed, unknown or pruned id, with no file read for a malformed
    one."""
    if not result.valid_timeout(wait_s):
        raise ValueError('wait_s must be a finite number >= 0, not %r' % (wait_s,))
    end = clock() + wait_s
    folder, branches, tips, output, why = find_submission(run_id)
    if folder is None:
        return G.Outcome(G.USAGE, ['USAGE: %s' % why])
    return follow(ResultFolder(folder), branches, tips, output, run_id=run_id,
                  timeout_s=max(0.0, end - clock()), exit_wait_s=0,
                  read=ledger_reader(folder, run_id), poll_s=poll_s, clock=clock, sleep=sleep,
                  alive=alive)


def ledger_reader(folder, run_id):
    """read(branch) for follow: the last land ledger line in the result folder `folder` of
    `branch` and run `run_id`, or None (none yet, or a ledger that cannot be read)."""
    def read(branch):
        try:
            with open(os.path.join(folder, result.LEDGER), encoding='utf-8',
                      errors='replace') as f:
                text = f.read()
        except OSError:
            return None
        found = None
        for raw in text.splitlines():
            try:
                line = json.loads(raw)
            except ValueError:
                continue
            if (isinstance(line, dict) and line.get('branch') == branch
                    and line.get('run_id') == run_id):
                found = line
        return found
    return read


def outcome_block(output, most=BLOCK_MAX):
    """The landing's own outcome lines in its output file `output`: those after the last
    `result record:` line (Lander.run says each record it finishes, then ends with its outcome's
    lines: cleanup, LANDED or NOT LANDED, closed, WARNING, STUCK's steps), at most `most` (the
    last, after a line saying how many were left out); every line when it has none. A file that
    cannot be read is one WARNING line. Read only."""
    try:
        with open(output, encoding='utf-8', errors='replace') as f:
            got = f.read().splitlines()
    except (OSError, TypeError, ValueError) as e:
        return ['WARNING: the landing\'s output %s cannot be read: %s' % (output, e)]
    at = max([i for i, line in enumerate(got) if line.startswith(RECORD_LINE)] or [-1])
    got = got[at + 1:]
    if len(got) > most:
        return ['... %d earlier line(s) of the landing\'s output: %s' % (len(got) - most, output)] \
            + got[-most:]
    return got


def _landing(carrier, landing_of=None):
    """The pid of the landing (the python.exe) the carrier `carrier` started, or None: not seen
    (it and the carrier ended already) or the lookup failed. The carrier ends with the landing,
    but a carrier that is killed leaves it running."""
    try:
        return (landing_of or lockdetach.wrapper_pid)(carrier)
    except Exception:       # noqa: BLE001 - the carrier's pid still names the submission
        return None


def claim(root, runs, pid, output, wait_s=CLAIM_WAIT_S, poll_s=CLAIM_POLL_S, clock=time.monotonic,
          sleep=time.sleep, alive=None):
    """Wait up to `wait_s` for the detached landing `pid` (submit: the landing's own pid, or the
    carrier's when the landing was not found) to record itself in `runs`' records
    (restore writes its pid into them). Once every record is claimed, or finished: None. When
    the process died first: its unclaimed records are finished `error` and the reason is
    returned. When the wait ends with the process alive: its pid (and creation time) is written
    into the records still unclaimed, each read again under its lock (result.write's `when`), so
    one the landing claimed or finished meanwhile, even between that read and the write, is
    kept, and a death after this is seen by result.wait."""
    alive = alive or process.alive
    try:
        ctime = process.proc_ctime(pid)
    except Exception:       # noqa: BLE001 - alive() then checks the pid alone
        ctime = None
    end = clock() + max(0.0, wait_s)
    while True:
        open_ = []
        for rr in runs:
            rec = _unclaimed(root, rr)
            if rec:
                open_.append((rr, rec))
        if not open_:
            return None
        try:
            up = alive(pid, ctime)
        except Exception:   # noqa: BLE001 - not surely gone
            up = True
        if not up:
            why = 'the landing process died before it started: pid %d ended without ' \
                  'recording itself' % pid
            for _rr, rec in open_:
                result.finish_dead(root, rec, why='%s; its output: %s' % (why, output),
                                   unclaimed=True)
            _note(output, 'ERROR: %s' % why)
            return why
        if clock() >= end:
            for rr, _rec in open_:
                rr.pid, rr.ctime = pid, ctime
                path, _line = rr.start(log=output, when=lambda now, rr=rr: _open(now, rr))
                if path is None:
                    rr.pid = rr.ctime = None
            return None
        sleep(max(0.0, min(poll_s, end - clock())))


def _open(rec, rr):
    """True when the land record `rec` is still `rr`'s run, running and with no pid."""
    return (isinstance(rec, dict) and rec.get('verdict') == result.RUNNING
            and rec.get('run_id') == rr.run_id and rec.get('pid') is None)


def _unclaimed(root, rr):
    """The land record of `rr` when it is still `rr`'s run, running and with no pid; else None.
    The new folder only: the submission wrote its records there."""
    rec, _ = result.read(root, rr.branch, 'land', legacy=False)
    return rec if _open(rec, rr) else None


def _note(path, line):
    try:
        with open(path, 'a', encoding='utf-8', newline='\n') as f:
            f.write(line + '\n')
    except OSError:
        pass


def restore(root, payload, branches, tips, expect_main=None, environ=None):
    """The `submitted` dict for Lander from the payload file of the landing of `branches` at
    `tips` with `expect_main` (the landing's own arguments): runs (result.Run with the
    submission's run_id and started_at, and this process's pid), output, replaced. Each record is
    claimed: written again with this process's pid, so a death from here on is seen
    (result.wait). The token is taken out of `environ` (default os.environ) first. Untrusted,
    with nothing written, unless the payload is the one submit wrote for this landing (Trust, in
    the module docstring): with no token, before the payload is opened; its `log` is the
    submission's output once the payload is at the path submit names. SubmitError when that
    payload, read with a token, cannot be read or has another schema."""
    env = os.environ if environ is None else environ
    token = env.pop(TOKEN_ENV, None)
    branches, tips = list(branches), list(tips)
    rid = run_id_of(payload)
    if rid is None or not branches:
        raise Untrusted('not a submission\'s payload (<stem>.<run_id>%s)' % PAYLOAD_EXT)
    try:
        want, want_output = files(root, branches, rid)
    except result.ResultError as e:
        raise Untrusted('no result folder: %s' % e)
    if not _same_path(payload, want):
        raise Untrusted('not the payload a submission of %s wrote (%s)' % (
            '+'.join(branches), want))
    if not token:       # before the payload is opened: no SubmitError, so no abandon, without one
        raise Untrusted('no submission token (%s): only the landing a submission started runs '
                        'its payload' % TOKEN_ENV, log=want_output)
    try:
        with open(payload, encoding='utf-8') as f:
            data = json.loads(f.read())
        if data.get('schema') != SCHEMA:
            raise SubmitError('the submission %s has schema %r, not %d: another kit version '
                              'submitted it; submit the landing again' % (
                                  payload, data.get('schema'), SCHEMA))
        runs = []
        for item in data['runs']:
            rr = result.Run(root, 'land', item['branch'], item['tip'], base=item.get('base'))
            rr.run_id, rr.started_at = item['run_id'], item['started_at']
            runs.append(rr)
        output = data.get('output')
        replaced = [r for r in data.get('replaced') or [] if isinstance(r, dict)]
        digest = data.get('token_sha256')
        flags = data.get('flags') if isinstance(data.get('flags'), dict) else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise SubmitError('cannot read the submission %s: %s' % (payload, e))
    why = untrusted_why(root, runs, output, digest, token, branches, tips, expect_main, rid,
                        want_output)
    if why:
        raise Untrusted(why, log=want_output)
    mine = (None, os.getpid(), os.getppid())
    for rr in runs:     # judged again under each record's lock: a landing may fold it meanwhile
        path, _ = rr.start(log=output, when=lambda now: (
            isinstance(now, dict) and now.get('verdict') == result.RUNNING
            and now.get('run_id') == rid and not now.get('folded_into')
            and not isinstance(now.get('pid'), bool) and now.get('pid') in mine))
        if path is None:
            raise Untrusted('the land record of %s changed while this landing claimed it (another '
                            'landing folded it into its batch, or it was finished)' % rr.branch,
                            log=want_output)
    return {'runs': runs, 'output': output, 'replaced': replaced, 'flags': flags}


def untrusted_why(root, runs, output, digest, token, branches, tips, expect_main, rid,
                  want_output):
    """Why restore does not run a payload it read at the path submit names (Trust, in the module
    docstring), or None. The land records are read from the new folder only (result.read
    legacy=False): the submission wrote them there, and the old folder is in agents' reach.
    Read only."""
    if not token:
        return 'no submission token (%s): only the landing a submission started runs its ' \
               'payload' % TOKEN_ENV
    if not isinstance(digest, str) or not hmac.compare_digest(
            token_digest(token).encode('utf-8'), digest.encode('utf-8', 'replace')):
        return 'the submission token does not match the payload'
    got = [(rr.branch, rr.tip, rr.base, rr.run_id) for rr in runs]
    want = [(b, t, expect_main, rid) for b, t in zip(branches, tips)]
    if len(branches) != len(tips) or got != want:
        return 'the payload names the landing %s, not this one\'s %s' % (
            _runs_text(got), _runs_text(want))
    if not isinstance(output, str) or not _same_path(output, want_output):
        return 'the payload\'s output %r is not the submission\'s %s' % (output, want_output)
    mine = (None, os.getpid(), os.getppid())
    for rr in runs:
        rec, why = result.read(root, rr.branch, 'land', legacy=False)
        if not isinstance(rec, dict):
            return 'the land record of %s cannot be read: %s' % (rr.branch, why)
        if rec.get('verdict') != result.RUNNING or rec.get('run_id') != rid:
            return 'the land record of %s is not this submission\'s running one (run %s, %s)' % (
                rr.branch, rec.get('run_id'), rec.get('verdict'))
        if rec.get('folded_into'):
            return ('the land record of %s is folded into the batch of the landing run %s, which '
                    'lands it' % (rr.branch, rec.get('folded_into')))
        pid = rec.get('pid')
        if isinstance(pid, bool) or pid not in mine:
            return 'the land record of %s is claimed by pid %s, not by this landing' % (
                rr.branch, pid)
    return None


def _runs_text(runs):
    return '+'.join('%s at %s base %s run %s' % (b, str(t)[:10], str(base)[:10], r)
                    for b, t, base, r in runs) or 'none'


def _same_path(a, b):
    try:
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))
    except (OSError, TypeError, ValueError):
        return False


def abandon(root, payload, why):
    """The detached landing could not read its payload: finish the running land records of the
    submission (every branch's record with the run_id the payload is named by, run_id_of) as
    `refused`, note it in the submission's output file, and return the REFUSED Outcome. Each
    record is finished only while it is still that run's and running and folded into no other
    landing's batch, judged under its lock (result.write's `when`): one finished or folded
    meanwhile is left as it is."""
    out = G.Outcome(G.REFUSED, ['REFUSED: %s; nothing was changed' % why])
    lines = []
    rid = run_id_of(payload)
    if rid:
        for rec in result.running_records(root, 'land', rid):
            rr = result.Run(root, 'land', rec.get('branch'), rec.get('tip'), base=rec.get('base'))
            rr.run_id, rr.started_at = rid, rec.get('started_at')
            lines.append(rr.finish(out, log=rec.get('log'), when=lambda now: (
                isinstance(now, dict) and now.get('verdict') == result.RUNNING
                and now.get('run_id') == rid and not now.get('folded_into')))[1])
        _note(payload[:-len(PAYLOAD_EXT)] + OUTPUT_EXT, out.lines[-1])
    return G.Outcome(G.REFUSED, lines + out.lines)


# ---------------------------------------------------------------- folding
# docs/gate-landing.md "Folding queued submissions": a submitted landing at its turn folds the submissions
# queued behind it into its batch (kitlib.landing.lander Lander.fold_queued). Every record a fold
# takes, gives back or marks is judged again under that record's lock (result.write's `when`), and
# the batch's first record decides: a landing takes a submission only while that record has no
# turn_at (its own landing has not had its turn), and a landing marks turn_at only while it is not
# folded, so exactly one of the two wins.

MINE, FOLDED, WAIT = 'mine', 'folded', 'wait'
FLAG_VALUES = {'--summary': 'summary', '--log-dir': 'log_dir'}
FLAG_SKIP = ('-C', '--expect-tip', '--expect-main', '--wait')
FLAG_ON = {'--fresh': 'fresh', '--keep-branch': 'keep_branch'}


def flags_of(args):
    """The landing flags of the detached landing's arguments `args` (child_args) that a batch
    shares, so a fold takes only a submission run as this one is: {summary, log_dir, fresh,
    keep_branch}. Branches, tips, the base and --wait are not among them."""
    got = {'summary': None, 'log_dir': None, 'fresh': False, 'keep_branch': False}
    args, i = [str(a) for a in args], 0
    while i < len(args):
        a = args[i]
        if a in FLAG_VALUES and i + 1 < len(args):
            got[FLAG_VALUES[a]] = args[i + 1]
            i += 2
            continue
        if a in FLAG_SKIP:
            i += 2
            continue
        if a in FLAG_ON:
            got[FLAG_ON[a]] = True
        i += 1
    return got


def same_flags(a, b):
    """True when the flags `a` and `b` (flags_of) land the same way; a log folder by its path."""
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False

    def norm(f):
        d = f.get('log_dir')
        return (f.get('summary'), os.path.normcase(os.path.abspath(d)) if d else None,
                f.get('fresh') is True, f.get('keep_branch') is True)
    return norm(a) == norm(b)


def output_of_run(root, run_id, folder=None):
    """The output file of the submission `run_id` (<stem>.<run_id>.land.log), or None. `folder`:
    the result folder to look in, in place of `root`'s."""
    try:
        folder = folder or result.result_dir(root)
        names = sorted(os.listdir(folder))
    except (OSError, result.ResultError):
        return None
    end = '.%s%s' % (run_id, OUTPUT_EXT)
    for name in names:
        if name.endswith(end):
            return os.path.join(folder, name)
    return None


def _is_pid(pid):
    return isinstance(pid, int) and not isinstance(pid, bool) and pid > 0


def turn(root, runs, output, given=True, alive=None):
    """Whose turn the submitted landing of `runs` (restore's, this process's) has: `(MINE, rec)`
    when it lands its own branches, `(FOLDED, rec)` when another landing folded them into its
    batch and finished their records (this landing then writes nothing more and ends), `(WAIT,
    rec)` while the landing they were folded into still runs (it lands them or gives them back).
    `rec` is the batch's first record as read. `given` True: the landing holds its turn (its
    machine-lock slot), and MINE marks the first record turn_at (under its lock, while it is not
    folded), so no landing folds it from then on; False (no booking held): nothing is marked. A
    record that is not this submission's is MINE (the landing's own checks decide). Folded into a
    landing that died: the records are taken back (folded_into cleared, this process's pid) and
    it is this landing's turn. Each run's fold_dropped is set from the record: a landing that
    gave it back from its batch said so."""
    first = runs[0]
    for _ in range(100):        # each pass changes or ends; a record changing that often: MINE
        rec, _ = result.read(root, first.branch, 'land', legacy=False)
        if not isinstance(rec, dict) or rec.get('run_id') != first.run_id:
            return MINE, rec
        for rr in runs:
            rr.fold_dropped = rec.get('fold_dropped') is True
        into = rec.get('folded_into')
        if into:
            if rec.get('verdict') != result.RUNNING:
                return FOLDED, rec
            if result.running_state(rec, alive=alive) != 'dead':
                return WAIT, rec
            _reclaim(root, runs, output, into)
            continue
        if not given or rec.get('verdict') != result.RUNNING or rec.get('turn_at'):
            return MINE, rec
        first.turn_at = gate_ok.utc()
        path, _ = first.start(log=output, when=lambda now: (
            isinstance(now, dict) and now.get('verdict') == result.RUNNING
            and now.get('run_id') == first.run_id and not now.get('folded_into')))
        if path is not None:
            return MINE, rec
        first.turn_at = None    # folded or finished meanwhile: look again
    return MINE, rec


def _reclaim(root, runs, output, into):
    """The records of `runs`, folded into the landing run `into` whose process died, taken back by
    this process: folded_into cleared, its own pid; the first last (turn reads it)."""
    for rr in list(runs[1:]) + [runs[0]]:
        rr.folded_into = None
        rr.start(log=output, when=lambda now, rr=rr: (
            isinstance(now, dict) and now.get('verdict') == result.RUNNING
            and now.get('run_id') == rr.run_id and now.get('folded_into') == into))


def foldable(root, own_run_id, alive=None):
    """The submissions a landing at its turn may fold, oldest first: each a dict {run_id,
    branches, tips, base, started_at, output, replaced, flags, orig: (pid, ctime)} from its
    payload, whose every land record is still running for its run_id at the tip it names and
    folded into no landing, and whose first record has no turn_at, no fold_dropped and the live
    pid of its own landing (claimed: restore). Older kits' payloads (no flags) are left out.
    Oldest by started_at, then (one second) by when the payload was written. Read only."""
    units = []
    for payload, rid in _payloads(root):
        if rid == own_run_id:
            continue
        unit = _unit(root, payload, rid, alive)
        if unit is not None:
            units.append(unit)
    return sorted(units, key=lambda u: (u['started_at'] or '', u['queued_ns'], u['run_id']))


def _payloads(root):
    """The payload files in the result folder, each with the run_id its name holds: a list of
    (path, run_id); [] when there is no result folder."""
    try:
        folder = result.result_dir(root)
        names = sorted(os.listdir(folder))
    except (OSError, result.ResultError):
        return []
    found = []
    for name in names:
        if name.endswith(PAYLOAD_EXT):
            payload = os.path.join(folder, name)
            rid = run_id_of(payload)
            if rid:
                found.append((payload, rid))
    return found


def _read_payload(root, payload, rid):
    """The payload of the submission `rid` at `payload`, as the folding reads it: (data, items,
    branches), items a (branch, tip, base, run_id, started_at) per branch; None when it is of an
    older kit (no flags), cannot be read, or is not at the paths files() names for it."""
    try:
        with open(payload, encoding='utf-8') as f:
            data = json.loads(f.read())
        if data.get('schema') != SCHEMA or not isinstance(data.get('flags'), dict):
            return None
        items = [(i['branch'], i['tip'], i.get('base'), i['run_id'], i['started_at'])
                 for i in data['runs']]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    if not items or any(i[3] != rid for i in items):
        return None
    branches = [i[0] for i in items]
    try:
        want, want_output = files(root, branches, rid)
    except result.ResultError:
        return None
    output = data.get('output')
    if not _same_path(payload, want) or not isinstance(output, str) \
            or not _same_path(output, want_output):
        return None
    return data, items, branches


def folded(root):
    """Read only, for `land.py --queue`: each submission another landing folded into its batch,
    in payload name order, as a dict {run_id, branches, folded_into, running}: its payload's
    first branch's land record is its run's and names folded_into (running: that landing has not
    finished it yet). [] when there is no result folder."""
    found = []
    for payload, rid in _payloads(root):
        got = _read_payload(root, payload, rid)
        if got is None:
            continue
        branches = got[2]
        rec, _ = result.read(root, branches[0], 'land', legacy=False)
        if isinstance(rec, dict) and rec.get('run_id') == rid and rec.get('folded_into'):
            found.append({'run_id': rid, 'branches': branches,
                          'folded_into': rec['folded_into'],
                          'running': rec.get('verdict') == result.RUNNING})
    return found


def _unit(root, payload, rid, alive):
    got = _read_payload(root, payload, rid)
    if got is None:
        return None
    data, items, branches = got
    try:
        output = data['output']
        replaced = [r for r in data.get('replaced') or [] if isinstance(r, dict)]
        queued_ns = os.stat(payload).st_mtime_ns    # started_at is whole seconds: the tie
    except (OSError, TypeError, AttributeError):
        return None
    orig = None
    for n, (b, t, _base, _rid, _at) in enumerate(items):
        rec, _ = result.read(root, b, 'land', legacy=False)
        if (not isinstance(rec, dict) or rec.get('verdict') != result.RUNNING
                or rec.get('run_id') != rid or rec.get('tip') != t or rec.get('folded_into')):
            return None
        if n == 0:
            if rec.get('turn_at') or rec.get('fold_dropped') is True or not _is_pid(rec.get('pid')):
                return None
            if result.running_state(rec, alive=alive) != 'live':
                return None
            ctime = rec.get('ctime')
            orig = (rec['pid'], ctime if isinstance(ctime, int) else None)
    return {'run_id': rid, 'branches': branches, 'tips': [i[1] for i in items],
            'base': items[0][2], 'started_at': items[0][4], 'output': output,
            'replaced': replaced, 'flags': data['flags'], 'orig': orig,
            'queued_ns': queued_ns, 'items': items}


def _runs_of(root, unit, base=None):
    runs = []
    for b, t, own_base, rid, at in unit['items']:
        rr = result.Run(root, 'land', b, t, base=base or own_base)
        rr.run_id, rr.started_at = rid, at
        runs.append(rr)
    return runs


def take(root, unit, anchor_run_id, base, log):
    """Fold the submission `unit` (foldable's) into the landing run `anchor_run_id` (this
    process): each of its records written again with folded_into, this process's pid, the
    landing's base and its output `log`, the first one first, only while it is as foldable read
    it (running for its run_id, folded into none, no turn_at, no fold_dropped, its own landing's
    pid) and each other one while it is running for its run_id and folded into none. Its
    result.Run per branch, or None with nothing left taken (a record taken before one that
    changed is given back)."""
    runs = _runs_of(root, unit, base)
    rid, (pid, _ctime) = unit['run_id'], unit['orig']
    taken = []
    for n, rr in enumerate(runs):
        rr.folded_into = anchor_run_id

        def ok(now, n=n, rr=rr):
            if (not isinstance(now, dict) or now.get('verdict') != result.RUNNING
                    or now.get('run_id') != rr.run_id or now.get('folded_into')):
                return False
            return n > 0 or (not now.get('turn_at') and now.get('fold_dropped') is not True
                             and now.get('pid') == pid)
        path, _ = rr.start(log=log, when=ok)
        if path is None:
            if taken:
                give_back(root, unit, anchor_run_id, False, 'a record of it changed while it '
                          'was folded', runs=taken)
            return None
        taken.append(rr)
    return runs


def give_back(root, unit, anchor_run_id, dropped, why, runs=None, alive=None):
    """Give the submission `unit` back from the batch of the landing run `anchor_run_id`: while
    its own landing process runs, each record written again as its own (its pid, its base and
    output, folded_into cleared; `dropped` True sets fold_dropped, so no landing folds it again
    and it lands alone), the first last, so a landing reading the first (turn) finds the rest
    given back; once that process ended, each finished REFUSED, saying `why`. Only records still
    folded into `anchor_run_id` and running (under each one's lock). `runs`: only those
    (take's, part way). The lines to say."""
    pid, ctime = unit['orig']
    try:
        up = (alive or process.alive)(pid, ctime)
    except Exception:       # noqa: BLE001 - not surely gone: give it back
        up = True
    names = set(rr.branch for rr in runs) if runs is not None else None
    back = [rr for rr in _runs_of(root, unit) if names is None or rr.branch in names]
    lines = []
    for rr in list(back[1:]) + back[:1]:
        def still(now, rr=rr):
            return (isinstance(now, dict) and now.get('verdict') == result.RUNNING
                    and now.get('run_id') == rr.run_id and now.get('folded_into') == anchor_run_id)
        if up:
            rr.pid, rr.ctime, rr.fold_dropped = pid, ctime, bool(dropped)
            lines.append(rr.start(log=unit['output'], when=still)[1])
        else:
            line = ('REFUSED: %s was folded into the batch of the landing run %s and given back '
                    '(%s), and its own landing process (pid %s) has ended: submit it again; '
                    'nothing was changed' % ('+'.join(unit['branches']), anchor_run_id, why, pid))
            rr.pid, rr.ctime = pid, ctime
            lines.append(rr.finish(G.Outcome(G.REFUSED, [line]), log=unit['output'],
                                   when=still)[1])
    return lines
