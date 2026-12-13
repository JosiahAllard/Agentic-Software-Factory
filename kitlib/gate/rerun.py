"""The targeted rerun of a red whole gate (docs/gate-rerun-checkout.md "Targeted rerun").

A red whole `gate.py` of a clean tree, --full or default-mode (not --only, a partial --base or
the docs-only route), writes a red run (record_red, called by kitlib.gate.runner): the commit,
its tree and author, the gate config's hash, whether it was --full (`full`), each step's
status and, for each FAIL step, the failing test ids parsed from its log (parse_log) with the
mode each failed in, or why the step is uncovered. A gradle or dotnet step's ids come from its
reports (kitlib.gate.reports): each such failure carries `runner` ('gradle' or 'dotnet'), the
tree-relative module or project folder (`scope`) and what its report needs (`report`); a
failure with no `runner` is unittest's. `gate.py --rerun` (rerun_gate) then runs,
under one machine-lock slot booked as a gate run of the branch (so it counts toward the branch
gate budget, kitlib.gate.budget), each failing test class with `python -m unittest -v <class>`
at the tip (run_classes; a class still running after class_timeout seconds is ended and does
not pass), each paired with the same class at the merge base in a throwaway tree (the
control), and then, whole and in the red run's step order, every FAIL step whose failures
carry a runner (no control; its ids are judged from that run's reports, judge_reports) and
every step the red run did not reach (NOT RUN), in the form the red run ran it (its full_cmd
only after a --full red run). Nothing is reused: every class and step runs again. A class is
judged on its own ids, whatever else failed its step. A test that failed in a step rerun whole
and that the red run did not fail is named and recorded with the classes (new_failures), so it
counts toward failed twice; a step whose log names no test is said, and counts nothing. It writes
a rerun record and says FLAKE or REAL.

FLAKE: every failing id passed at the tip, every step rerun whole passed, warned or skipped, no
step was uncovered, and no id that failed on the tip has failed twice on the branch
(branch_twice). Anything else is REAL. An id a rerun did not show passing counts as a failure
of that rerun (failure_counts), `not run` included: a whole step that dies early marks every id
it carried failed again. The
control is information only: a red control never turns a REAL into a FLAKE; it is said and
recorded as `also red at base`; a control past the time limit is recorded `timed out`, neither
red nor green. A FLAKE prints the `backlog.py add` line the builder reports, and so does a REAL
for the red-run classes that passed their rerun (none for a test that failed only in the rerun);
the coordinator decides on filing it.

A landing (landing.checks) takes a tip with no gate-OK record that lands it when
verify_flake finds its latest red run and a FLAKE rerun of exactly that run, and refuses any tip
that has a red run of its own and an id that failed on it and failed twice on the branch
(twice_refusal), whatever other record it has. A tip with no red run of its own is not counted:
a green gate of a fix lands. Every missing, unreadable or mismatched record refuses (fail
closed).

Uncovered (the rerun refuses; only a passing gate lands the tip): a FAIL step whose
reasons are more than its exit code and a missing pass pattern; one whose log is none of
kit_tests' report, unittest's, gradle's or dotnet's; a kit_tests unit that is not FAILED
(TIMEOUT, a runner failure); a test that could not be loaded (`unittest.loader._FailedTest`);
FAIL/ERROR lines that do not add up to the FAILED summary; an unexpected success; an
interrupted or refused kit_tests run; a gradle or dotnet log that fails on more than its tests,
or whose reports do not add up (kitlib.gate.reports); a step whose directory is outside the
tree; a FAIL the machine caused (machine_failure), whose line names the plain gate (NO_AGAIN):
the red-tree mark leaves it out.

Records: `<dev_drive>/pm-kit/kit-gate-rerun/<repo key>/<commit>/`, one file per run, written
once (red-<ns>-<token>.json, rerun-<ns>-<token>.json), each carrying the sha256 of its own
canonical JSON. A commit's history is every file there; it is never rewritten. A branch's
history is the history of the tip and of every commit `git rev-list <tip> ^<merge base>` names.

Red-tree marks (mark, unchanged_red; docs/gate-records.md "An unchanged red tree"): every branch gate of
a clean tree writes `<dev_drive>/pm-kit/kit-gate-red/<repo key>/<tree>.<mode>.json`, its
verdict, the gate config's hash, the kit and the steps that failed; a later gate of the same
tree that would only repeat a failed one is refused before it books. A step that failed only
for stored inputs outside the tree that were absent (its missing-inputs file, input_claim) has
them in the mark's `inputs`; once every one exists the mark no longer refuses (excused).
"""
import calendar
import contextlib
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import time

from kitlib import gate as G
from kitlib import kitroot
import kitlib.config as kconfig
from kitlib.config.types import ConfigError
from kitlib.fs import atomic
from kitlib.gate import budget
from kitlib.gate import detect
from kitlib.gate import gatecap
from kitlib.gate import gitstatus
from kitlib.gate import reports
from kitlib.gate import runner
from kitlib.gate import stash
from kitlib.gate import steps as S
from kitlib.git import cmd, refs, repo
from kitlib.lock import run as lockrun
from kitlib.lock.store import LockError, Store
from kitlib.proc.job import JobError
from kitlib.records import gate_ok, place
from kitlib.worktree import remove_checks, scratch

DIR_NAME = 'kit-gate-rerun'
SCHEMA = 1
RED, RERUN = 'red', 'rerun'
FLAKE, REAL, VOID = 'FLAKE', 'REAL', 'VOID'
PASSING = ('PASS', 'WARN', 'SKIP', 'REUSED')
FIXTURES = ('setUpClass', 'tearDownClass', 'setUpModule', 'tearDownModule')
TIMED_OUT = 'rerun: TIMEOUT'         # the line run_class ends a class log with past its timeout
TIMED_OUT_CONTROL = 'timed out'     # a control past its timeout: neither red nor green at base
FILE_NAME = re.compile(r'^(red|rerun)-(\d+)-([0-9a-f]{8})\.json$')
MARK_DIR = 'kit-gate-red'           # the red-tree marks (mark): the latest gate of a tree per mode
MODES = ('full', 'select', 'docs')  # a branch gate's gate_mode (runner._gate_checkout)

SECTION = re.compile(r'^==== (\S+) \((\d+) tests?, [\d.]+s, (.+?)\) ====\s*$')
TIER = re.compile(r'^kit_tests: .*: tier .+ \(KIT_FAKE_GIT=([01])\)\s*$')
KT_LINE = re.compile(r'^kit_tests(?: \[[^\]]+\])?: (.*)$')
FAILED_LIST = re.compile(
    r'^kit_tests(?: \[[^\]]+\])?: (?:FAILED|INTERRUPTED)[^;]*;.*?failed: (.+)$')
ENTRY = re.compile(r'(\S+) \(([^)]+)\)')
TEST_LINE = re.compile(r'^(FAIL|ERROR): (\S+) \(([^)\s]+)\)')
SUMMARY = re.compile(r'^FAILED \(([^)]*)\)\s*$')
RAN = re.compile(r'^Ran (\d+) tests? in ')
OK_LINE = re.compile(r'^OK(?: \(.*\))?$')
PROGRESS = re.compile(r'^(\w+) \(([\w.]+)\)(.*)$')
COVERED_REASON = re.compile(r'^(exit \S+|missing pass pattern .*)$')
ABSENT = re.compile(r'ModuleNotFoundError|ImportError|AttributeError: module .* has no attribute')
# A FAIL reason of the machine's (runner.run_steps): the step did not start, or a requires_strict
# requirement is unmet (a tool missing, a probe that failed: runner.unmet; only run_steps writes
# a `requires ...` reason). A mark leaves such a step out (machine_failure).
MACHINE_REASON = re.compile(r'^(did not start \(see its log\)|requires .+, which .+)$')
NO_AGAIN = 'no --again'     # what a machine FAIL's lines say the tree's next plain gate needs


class RerunError(Exception):
    """A rerun record could not be found, read or written."""


class NoMarkFolder(RerunError):
    """The machine has no red-tree folder (no dev_drive): no mark is read or written."""


# ---------------------------------------------------------------- the records

def record_dir(root):
    """`<dev_drive>/pm-kit/kit-gate-rerun/<repo key>` of the repository `root` is in."""
    common, why = repo.common_dir(root)
    if not common:
        raise RerunError('no git common dir for %s: %s' % (root, why))
    try:
        base = place.kit_folder(DIR_NAME, 'gate rerun folder')
    except place.NoKitFolder as e:
        raise RerunError(str(e))
    return os.path.join(base, place.repo_key(common))


def commit_dir(root, commit):
    if not refs.is_sha(commit or ''):
        raise RerunError('%r is not a full commit hash' % (commit,))
    return os.path.join(record_dir(root), commit)


def digest(rec):
    """sha256 of the canonical JSON of `rec` without its `hash` key."""
    body = {k: v for k, v in rec.items() if k != 'hash'}
    return hashlib.sha256(gate_ok.canonical_json(body).encode('utf-8')).hexdigest()


def _write(root, rec):
    folder = commit_dir(root, rec['commit'])
    rec = dict(rec, schema=SCHEMA, ns=time.time_ns())
    rec['hash'] = digest(rec)
    path = os.path.join(folder, '%s-%d-%s.json' % (rec['kind'], rec['ns'], secrets.token_hex(4)))
    try:
        os.makedirs(folder, exist_ok=True)
        tmp = os.path.join(folder, '.%s.tmp' % secrets.token_hex(6))
        try:
            with open(tmp, 'w', encoding='utf-8', newline='\n') as f:
                f.write(json.dumps(rec, sort_keys=True, indent=1) + '\n')
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
    except OSError as e:
        raise RerunError('cannot write %s: %s' % (path, e))
    return path, rec


def load(root, commit):
    """`(reds, reruns)` recorded for `commit`, each oldest first; ([], []) when none. RerunError
    when the folder cannot be found, or any file in it is not a whole, unaltered record of
    `commit`."""
    folder = commit_dir(root, commit)
    try:
        names = sorted(os.listdir(folder))
    except FileNotFoundError:
        return [], []
    except OSError as e:
        raise RerunError('cannot list %s: %s' % (folder, e))
    reds, reruns = [], []
    for name in names:
        if name.startswith('.') and name.endswith('.tmp'):
            continue                # a write in flight, or one that died before its replace
        m = FILE_NAME.match(name)
        path = os.path.join(folder, name)
        if not m:
            raise RerunError('%s is not a rerun record' % path)
        try:
            with open(path, encoding='utf-8') as f:
                rec = json.load(f)
        except (OSError, ValueError) as e:
            raise RerunError('%s cannot be read: %s' % (path, e))
        if not isinstance(rec, dict) or rec.get('schema') != SCHEMA:
            raise RerunError('%s is not a schema %d record' % (path, SCHEMA))
        if rec.get('hash') != digest(rec):
            raise RerunError('%s does not match its hash (changed after it was written)' % path)
        if rec.get('commit') != commit or rec.get('kind') != m.group(1) or \
                rec.get('ns') != int(m.group(2)):
            raise RerunError('%s does not match its name or commit' % path)
        (reds if m.group(1) == RED else reruns).append(rec)
    key = lambda r: r['ns']         # noqa: E731
    return sorted(reds, key=key), sorted(reruns, key=key)


def failure_counts(reds, reruns):
    """{test id: how many runs of the commit it failed in}: each red run's parsed failures, and
    each rerun's tip runs of an id that did not pass."""
    counts = {}
    for red in reds:
        for tid in {f['id'] for s in red.get('steps') or [] for f in s.get('failures') or []}:
            counts[tid] = counts.get(tid, 0) + 1
    for rr in reruns:
        for tid in {t for c in rr.get('classes') or [] for t, st in (c.get('ids') or {}).items()
                    if st != 'ok'}:
            counts[tid] = counts.get(tid, 0) + 1
    return counts


def twice(reds, reruns):
    return sorted(t for t, n in failure_counts(reds, reruns).items() if n >= 2)


def _twice_text(ids):
    return ('%s failed on this tip and failed twice on its branch: a real failure, which never '
            'lands; fix it (skill flaky-test-triage) and gate the new tip' % ', '.join(ids[:5]))


def branch_commits(root, tip, main):
    """`(commits, None)`: `tip` and every other commit of its branch, `git rev-list <tip>
    ^<merge base of tip and main>`; or `(None, why)`."""
    mb, why = refs.merge_base(tip, main, root)
    if not mb:
        return None, 'git cannot find the merge base of %s and %s: %s' % (
            tip[:10], (main or '')[:10], why or 'none')
    out, why = cmd.run_text(['rev-list', tip, '^' + mb, '--'], root)
    if out is None:
        return None, 'git cannot list the commits of the branch: %s' % why
    commits = out.split()
    if not all(refs.is_sha(c) for c in commits):
        return None, 'git rev-list printed %r, not commits' % out[:120]
    return [tip] + [c for c in commits if c != tip], None


def branch_twice(root, tip, main, reds, reruns):
    """`(ids, None)`: the ids that failed on `tip` (its own `reds` and `reruns`) and failed
    at least twice over the branch (branch_commits; failure_counts summed over every commit's
    records), sorted; or `(None, why)` when the branch or any commit's records cannot be read,
    whatever the tip's own count (fail closed: every record is read before any answer)."""
    commits, why = branch_commits(root, tip, main)
    if commits is None:
        return None, why
    others = []
    for c in commits[1:]:
        try:
            others.append(failure_counts(*load(root, c)))
        except RerunError as e:
            return None, 'the rerun records of the branch commit %s cannot be read: %s' % (
                c[:10], e)
    total = failure_counts(reds, reruns)
    for counts in others:
        for tid, n in counts.items():
            if tid in total:
                total[tid] += n
    return sorted(t for t, n in total.items() if n >= 2), None


# ---------------------------------------------------------------- parsing a step's log

def test_id(method, paren):
    """`(id, class)` of a FAIL/ERROR line's method and parenthesis: the 3.11+ form
    `test_x (pkg.mod.Class.test_x)`, the older `test_x (pkg.mod.Class)`, and a fixture
    `setUpClass (pkg.mod.Class)` (its class, or module, is rerun whole)."""
    if method in FIXTURES:
        return '%s.%s' % (paren, method), paren
    if paren.endswith('.' + method):
        return paren, paren[:-(len(method) + 1)]
    return '%s.%s' % (paren, method), paren


def unloaded(paren):
    """Whether a FAIL/ERROR line's parenthesis names a test unittest could not load (a module that
    does not import, a name the module lacks: `unittest.loader._FailedTest`), not a test."""
    return paren.startswith('unittest.') or '_FailedTest' in paren


def _counts(summary):
    out = {}
    for part in summary.split(','):
        k, _, v = part.strip().partition('=')
        try:
            out[k.strip()] = int(v)
        except ValueError:
            pass
    return out


def _parse_block(lines, env, where):
    """`(failures, uncovered)` of one unittest run's (or several's) text."""
    failures, uncovered, seen = [], [], set()
    for line in lines:
        m = TEST_LINE.match(line)
        if not m:
            continue
        method, paren = m.group(2), m.group(3)
        if unloaded(paren):
            uncovered.append('%s: a test could not be loaded (%s)' % (where, paren))
            continue
        tid, cls = test_id(method, paren)
        seen.add(tid)
        failures.append({'id': tid, 'cls': cls, 'env': dict(env)})
    lines_n = sum(1 for line in lines if TEST_LINE.match(line))
    sums = [_counts(m.group(1)) for m in (SUMMARY.match(line) for line in lines) if m]
    if not sums:
        uncovered.append('%s: no unittest FAILED summary' % where)
    else:
        total = sum(c.get('failures', 0) + c.get('errors', 0) for c in sums)
        if sum(c.get('unexpected successes', 0) for c in sums):
            uncovered.append('%s: an unexpected success' % where)
        if total < 1 or total != lines_n:
            uncovered.append('%s: %d FAIL/ERROR line(s) against %d in the FAILED summary'
                             % (where, lines_n, total))
    unique = []
    for f in failures:
        if f['id'] not in [u['id'] for u in unique]:
            unique.append(f)
    return unique, uncovered


def _parse_kit_tests(lines):
    failures, uncovered = [], []
    env, sections, listed, cur = {}, [], [], None
    for line in lines:
        s = SECTION.match(line)
        if s:
            cur = {'unit': s.group(1), 'status': s.group(3), 'env': dict(env), 'body': []}
            sections.append(cur)
            continue
        k = KT_LINE.match(line)
        if k:
            cur = None
            t = TIER.match(line)
            if t:
                env = {'KIT_FAKE_GIT': t.group(1)}
            text = k.group(1)
            if text.startswith('INTERRUPTED') or 'REFUSED' in text or 'refused' in text:
                uncovered.append('kit_tests: %s' % text.strip()[:200])
            f = FAILED_LIST.match(line)
            if f:
                listed.append((f.group(1), dict(env)))
            continue
        if cur is not None:
            cur['body'].append(line)
    for sec in sections:
        where = 'kit_tests unit %s' % sec['unit']
        if sec['status'] != 'FAILED':
            uncovered.append('%s: %s' % (where, sec['status']))
            continue
        got, why = _parse_block(sec['body'], sec['env'], where)
        failures += got
        uncovered += why
    have = {(sec['unit'], json.dumps(sec['env'], sort_keys=True)) for sec in sections}
    for text, lenv in listed:
        for unit, status in ENTRY.findall(text):
            if status != 'FAILED':
                uncovered.append('kit_tests unit %s: %s' % (unit, status))
            elif (unit, json.dumps(lenv, sort_keys=True)) not in have:
                uncovered.append('kit_tests unit %s: listed as failed, with no report' % unit)
    if not sections and not listed:
        uncovered.append('kit_tests: no failing unit is listed')
    return failures, uncovered


def parse_log(text, top=None, since=None):
    """`(failures, uncovered)` of a FAIL step's log: failures [{id, cls, env}] (env: the
    variables the pass that failed it set, `{"KIT_FAKE_GIT": "0"|"1"}` after a kit_tests tier
    header, else {}), uncovered the reasons the rerun cannot cover the step (an empty list:
    every failure is a test id the rerun can judge). A gradle or dotnet log's failures also
    carry `runner`, `scope` and `report` (kitlib.gate.reports); a gradle one's come from the
    JUnit XML its tasks wrote in the tree `top` at or after `since` (epoch seconds), so with
    either None a gradle step is uncovered."""
    lines = (text or '').splitlines()
    if any(SECTION.match(line) or KT_LINE.match(line) for line in lines):
        return _parse_kit_tests(lines)
    if any(RAN.match(line) for line in lines):
        return _parse_block(lines, {}, 'unittest')
    if reports.is_gradle(lines):
        return reports.gradle_red(lines, top, since)
    if reports.is_dotnet(lines):
        return reports.dotnet_red(lines, top)
    return [], ['gate.py --rerun covers kit_tests, unittest, gradle and dotnet reports only, and '
                'this log is none of them']


def _read(path):
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            return f.read()
    except (OSError, TypeError):
        return None


def since_of(stamp):
    """Epoch seconds of a record's `started`/`ended` stamp (gate_ok.utc), or None."""
    try:
        return float(calendar.timegm(time.strptime(stamp, '%Y-%m-%dT%H:%M:%SZ')))
    except (TypeError, ValueError):
        return None


def cover_step(res, cwd_rel, top, since):
    """The red run's entry of one step result `res` (runner.run_steps), whose directory is
    `cwd_rel` in the tree `top`; `since`: the red gate's start, epoch seconds (parse_log; `top`
    or `since` None, as in the daily full run's bisect, leaves a gradle step uncovered)."""
    entry = {'name': res['name'], 'status': res['status']}
    if res['status'] != 'FAIL':
        return entry
    machine = machine_failure(res)
    if machine:     # the red-tree mark leaves it out (mark): the way on is the plain gate
        entry.update(failures=[], log=res.get('log'), uncovered=[
            "%s: the machine's FAIL (%s), which the red-tree mark leaves out: gate.py again once "
            'the machine is ready, with %s' % (res['name'], machine, NO_AGAIN)] + [
            '%s: %s' % (res['name'], r) for r in res.get('reasons') or []
            if not (COVERED_REASON.match(r) or MACHINE_REASON.match(r))])
        return entry
    uncovered = ['%s: %s' % (res['name'], r) for r in res.get('reasons') or []
                 if not COVERED_REASON.match(r)]
    if cwd_rel is None:
        uncovered.append('%s: not a step whose directory is in the tree' % res['name'])
    text = _read(res.get('log'))
    if text is None:
        uncovered.append('%s: its log cannot be read' % res['name'])
        failures = []
    else:
        failures, why = parse_log(text, top, since)
        uncovered += ['%s: %s' % (res['name'], w) for w in why]
    for f in failures:
        f['cwd'] = cwd_rel
    entry.update(failures=failures, uncovered=uncovered, log=res.get('log'))
    return entry


def record_red(top, cfg, head, base, started, results, chosen, log_dir, full):
    """Write the red run of a failed whole gate of `head`, --full when `full` else default-mode
    (the runner has checked the tree was clean, HEAD unmoved and the stash empty): its path.
    RerunError when it cannot."""
    try:
        commit, tree, author = gate_ok._facts(top, head)
    except gate_ok.RecordError as e:
        raise RerunError(str(e))
    cwds = {s.name: reports.inside(top, s.cwd or top) for s in chosen}
    rec = {'kind': RED, 'commit': commit, 'tree': tree, 'author': author, 'base': base,
           'config_rev': commit, 'full': bool(full),
           'gate_config': gate_ok.config_hash(gate_ok.gate_config(cfg)),
           'started': started, 'ended': gate_ok.utc(), 'log_dir': log_dir,
           'steps': [cover_step(r, cwds.get(r['name']), top, since_of(started))
                     for r in results]}
    return _write(top, rec)[0]


def uncovered_of(red):
    return [w for s in red.get('steps') or [] for w in s.get('uncovered') or []] + [
        '%s: %s with no failing test parsed' % (s['name'], s['status'])
        for s in red.get('steps') or [] if s.get('status') == 'FAIL' and not s.get('failures')
        and not s.get('uncovered')] + [
        '%s: status %r' % (s.get('name'), s.get('status')) for s in red.get('steps') or []
        if s.get('status') not in PASSING + ('FAIL', 'NOT RUN')]


# ---------------------------------------------------------------- the red-tree marks

def mark_path(root, tree, mode):
    """`<dev_drive>/pm-kit/kit-gate-red/<repo key>/<tree>.<mode>.json`: the latest branch gate of
    `tree` in `mode` (MODES). A folder of its own: rerun.load refuses any other file in a
    commit's folder (fail closed). RerunError when there is no folder to name."""
    if not refs.is_sha(tree or '') or mode not in MODES:
        raise RerunError('no mark for tree %r in mode %r' % (tree, mode))
    common, why = repo.common_dir(root)
    if not common:
        raise RerunError('no git common dir for %s: %s' % (root, why))
    try:
        base = place.kit_folder(MARK_DIR, 'red-tree folder')
    except place.NoKitFolder as e:
        raise NoMarkFolder(str(e))
    return os.path.join(base, place.repo_key(common), '%s.%s.json' % (tree, mode))


def mark_key(cfg, mode, only, base):
    """What a mark must match beyond its tree: the gate config's hash, the kit (runner.
    kit_identity), the mode, the --only steps and the --base given (None: the default)."""
    return {'gate_config': gate_ok.config_hash(gate_ok.gate_config(cfg)),
            'kit': runner.kit_identity(), 'mode': mode,
            'only': sorted(only) if only else None, 'base': base}


def _not_ok_units(text):
    """The status of each kit_tests unit the report `text` names as not OK (a section header's,
    a `failed:` list entry's); [] for any other log or none."""
    got = []
    for line in (text or '').splitlines():
        s = SECTION.match(line)
        if s:
            if s.group(3) != 'OK':
                got.append(s.group(3))
            continue
        f = FAILED_LIST.match(line)
        if f:
            got += [status for _, status in ENTRY.findall(f.group(1)) if status != 'OK']
    return got


def machine_failure(res):
    """Why the FAIL step result `res` (runner.run_steps) is the machine's, not the tree's, or
    None: every reason is that it did not start or that a requirement is unmet (a tool missing,
    a probe that failed: a busy resource); or its log
    is a kit_tests report whose every unit that is not OK timed out (load on a shared machine)."""
    reasons = res.get('reasons') or []
    if reasons and all(MACHINE_REASON.match(r) for r in reasons):
        return '; '.join(reasons)
    units = _not_ok_units(_read(res.get('log')))
    if units and all(u == 'TIMEOUT' for u in units):
        return 'every unit that failed timed out'
    return None


def machine_only(results):
    """Why every FAIL of the step results `results` (runner.run_steps) is the machine's
    (machine_failure; their reasons joined by '; '), or None: no FAIL, or one is the tree's."""
    fails = [r for r in results if r.get('status') == 'FAIL']
    why = [machine_failure(r) for r in fails]
    return '; '.join(why) if fails and all(why) else None


def _claimed(res):
    """The list a FAIL step `res` wrote to its missing-inputs file (runner.inputs_file), or
    None when it wrote none; ValueError when the file is there and cannot be read."""
    if not res.get('log'):
        return None
    path = runner.inputs_file(res['log'])
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        raise ValueError('%s cannot be read: %s' % (path, e))


def input_claim(top, res):
    """`(paths, why)` for the FAIL step `res` of a gate of the tree at `top`: `([], None)` when
    it wrote no missing-inputs file; `(paths, None)` when it failed only for these stored inputs
    outside the tree (every reason its exit status or a missing pass pattern, COVERED_REASON;
    a list of absolute paths, each outside the tree and the git common dir, both compared as
    realpaths, and each absent now, at mark time); else `([], why the file is not used)`, and
    the FAIL is the tree's."""
    try:
        paths = _claimed(res)
    except ValueError as e:
        return [], str(e)
    if paths is None:
        return [], None
    if not (isinstance(paths, list) and paths and
            all(isinstance(p, str) and os.path.isabs(p) for p in paths)):
        return [], 'not a JSON list of absolute paths'
    if not all(COVERED_REASON.match(r) for r in res.get('reasons') or []):
        return [], 'its FAIL has reasons besides its exit status and pass patterns'
    common, _ = repo.common_dir(top)
    if not common:
        return [], 'the git common dir cannot be read'
    tree_top = repo.real(top)
    for p in paths:
        where = repo.real(p)
        if repo.inside(where, tree_top):
            return [], '%s is inside the gated tree' % p
        if repo.inside(where, common):
            return [], '%s is inside the git common dir' % p
        if os.path.exists(p):
            return [], '%s exists' % p
    return paths, None


def mark(top, key, tree, commit, branch, results, log_dir, cmd_steps=()):
    """Write the mark of a branch gate of the clean `tree` (the runner has checked the tree was
    clean at start and end, HEAD unmoved and the stash empty): `fail` when a step FAILed, else
    `pass`, which supersedes a `fail` of the same tree and mode. A FAIL the machine caused
    (machine_failure) says nothing about the tree: it is not in `failed`, and when every FAIL is
    one no mark is written ((None, []); a mark already there stays). A FAIL cmd step (named in
    `cmd_steps`; a check step's file is never read) whose missing-inputs file input_claim takes
    has its paths in `inputs` ({step: paths}); it stays in `failed`.
    `(its path, [(step, its file, why the file is not used)])`; RerunError."""
    if machine_only(results):
        return None, []
    tree_fails = [r for r in results if r.get('status') == 'FAIL' and not machine_failure(r)]
    failed, inputs, unused = [], {}, []
    for r in tree_fails:
        failed.append(r['name'])
        if r['name'] not in cmd_steps:
            continue
        paths, why = input_claim(top, r)
        if paths:
            inputs[r['name']] = paths
        elif why:
            unused.append((r['name'], runner.inputs_file(r['log']), why))
    rec = dict(key, schema=SCHEMA, tree=tree, commit=commit, branch=branch,
               verdict='fail' if failed else 'pass', failed=failed, ended=gate_ok.utc(),
               log_dir=log_dir)
    if inputs:
        rec['inputs'] = inputs
    path = mark_path(top, tree, key['mode'])
    try:
        atomic.write_text(path, json.dumps(rec, sort_keys=True, indent=1) + '\n', makedirs=True)
    except OSError as e:
        raise RerunError('cannot write %s: %s' % (path, e))
    return path, unused


def _red_mark(top, tree, mode):
    """The `fail` mark of `tree` in `mode`, or None (none, or a pass). RerunError when one is
    there and cannot be read."""
    path = mark_path(top, tree, mode)
    try:
        with open(path, encoding='utf-8') as f:
            rec = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        raise RerunError('%s cannot be read: %s' % (path, e))
    if not isinstance(rec, dict) or rec.get('schema') != SCHEMA or rec.get('tree') != tree:
        raise RerunError('%s is not a schema %d mark of tree %s' % (path, SCHEMA, tree[:10]))
    return rec if rec.get('verdict') == 'fail' else None


def _still_missing(rec, names):
    """For the `fail` mark `rec` and the failed steps `names` that count: None when one of them
    failed for more than stored inputs (no `inputs` entry in the mark); else {step: [its inputs
    that are absent now]}, empty when every one exists (the mark is excused: an absent input the
    mark saw is there now)."""
    inputs = rec.get('inputs') or {}
    if not names or not all(isinstance(inputs.get(n), list) and inputs[n] for n in names):
        return None
    out = {}
    for n in names:
        absent = [p for p in inputs[n] if not (isinstance(p, str) and os.path.exists(p))]
        if absent:
            out[n] = absent
    return out


def _refusing(rec, names):
    """`rec` when the mark refuses for its failed steps `names`, with `still_missing` set (not
    written) when every one failed only for inputs and some are still absent; None when it is
    excused."""
    missing = _still_missing(rec, names)
    if missing == {}:
        return None
    if missing:
        rec = dict(rec, still_missing=missing)
    return rec


def unchanged_red(top, key, tree, steps):
    """The `fail` mark that makes a branch gate of `tree` with `key` (mark_key) running `steps`
    (names) a repeat, or None. A repeat: the same tree, gate config and kit, and the latest gate
    of that tree in the same mode, --only steps and --base failed; or, for a select or docs gate,
    the latest --full of that tree failed in a step it would run. A --full after a red select or
    docs gate is no repeat (the way on, and its red run gets a targeted rerun). Each mark is
    excused on its own when every failed step that counts failed only for stored inputs that all
    exist now (_refusing); a mark that refuses for such inputs still absent carries
    `still_missing`. RerunError when a mark cannot be read."""
    if not refs.is_sha(tree or ''):
        return None
    same = ('gate_config', 'kit')
    rec = _red_mark(top, tree, key['mode'])
    if rec and all(rec.get(k) == key[k] for k in same + ('only', 'base')):
        rec = _refusing(rec, list(rec.get('failed') or []))
        if rec is not None:
            return rec
    if key['mode'] != 'full':
        rec = _red_mark(top, tree, 'full')
        if rec and all(rec.get(k) == key[k] for k in same):
            names = [n for n in rec.get('failed') or [] if n in set(steps)]
            if names:
                return _refusing(rec, names)
    return None


# ---------------------------------------------------------------- the landing's checks

def _facts_check(root, tip, recs):
    try:
        commit, tree, author = gate_ok._facts(root, tip)
    except gate_ok.RecordError as e:
        return str(e)
    for r in recs:
        if (r.get('commit'), r.get('tree')) != (commit, tree):
            return 'a rerun record of %s names another commit or tree' % tip[:10]
        if r.get('kind') == RED and r.get('author') != author:
            return 'a red run of %s names another author' % tip[:10]
    return None


def _folder(root, tip):
    """The commit's record folder, or None when this machine has no rerun folder to find."""
    try:
        return commit_dir(root, tip)
    except RerunError:
        return None


def twice_refusal(root, tip, main):
    """Why `tip` never lands: a test failed on it and failed twice on its branch (branch_twice,
    the branch being its commits since its merge base with `main`), or its rerun records, or
    the branch's, cannot be read. None when neither, when the tip has no rerun record of its own
    (a green gate of a fix lands), and when the machine has no rerun folder.
    """
    if _folder(root, tip) is None:
        return None
    try:
        reds, reruns = load(root, tip)
    except RerunError as e:
        return 'its rerun records cannot be read: %s' % e
    if not reds and not reruns:
        return None
    ids, why = branch_twice(root, tip, main, reds, reruns)
    if ids is None:
        return why
    return _twice_text(ids) if ids else None


def has_records(root, tip):
    """True when `tip` has a rerun record folder with anything in it."""
    folder = _folder(root, tip)
    try:
        return folder is not None and bool(os.listdir(folder))
    except OSError:
        return False


def verify_flake(root, tip):
    """None when the latest red whole gate of `tip` (--full or default-mode, record_red) was
    rerun once and found a FLAKE, and that still holds against the records and git; else why
    not."""
    try:
        reds, reruns = load(root, tip)
    except RerunError as e:
        return 'its rerun records cannot be read: %s' % e
    if not reds:
        return 'no red gate.py run of it is recorded, so no targeted rerun can land it'
    why = _facts_check(root, tip, reds + reruns)
    if why:
        return why
    ids = twice(reds, reruns)
    if ids:
        return _twice_text(ids)
    red = reds[-1]
    if red.get('config_rev') != tip or not isinstance(red.get('full'), bool):
        return 'its latest red run is not a whole gate.py run of the tip'
    unc = uncovered_of(red)
    if unc:
        return 'its latest red run is uncovered (%s): only a passing gate lands it' % (
            '; '.join(unc[:3]))
    mine = [r for r in reruns if r.get('red') == red['hash']]
    if not mine:
        return 'its latest red run has no targeted rerun (gate.py --rerun)'
    if len(mine) > 1:
        return 'its latest red run has more than one rerun record'
    rr = mine[0]
    if rr.get('verdict') != FLAKE:
        return 'the targeted rerun of its latest red run said %s, not FLAKE' % rr.get('verdict')
    got = {}
    for c in rr.get('classes') or []:
        for tid, st in (c.get('ids') or {}).items():
            got[(tid, json.dumps(c.get('env') or {}, sort_keys=True))] = st
    for s in red['steps']:
        for f in s.get('failures') or []:
            if got.get((f['id'], json.dumps(f.get('env') or {}, sort_keys=True))) != 'ok':
                return 'the targeted rerun did not pass %s in the mode it failed in' % f['id']
    rerun_steps = {s.get('name'): s.get('status') for s in rr.get('steps') or []}
    for s in red['steps']:
        if s['status'] == 'NOT RUN' and rerun_steps.get(s['name']) not in PASSING:
            return 'the targeted rerun did not pass the step %s the red run never reached' % (
                s['name'])
    if any(st not in PASSING for st in rerun_steps.values()):
        return 'a step of the targeted rerun did not pass'
    return None


# ---------------------------------------------------------------- the rerun itself

def judge_class(text, rc, ids):
    """`(passed, {id: status})` of one `python -m unittest -v <class>` run. The run is whole when
    it exited 0, its summary is OK and it ran at least one test: unittest then had no failure and
    no error. An id passes in a whole run that shows it run; when the summary counts a skip or an
    expected failure, only an id shown `ok` passes. A fixture id (setUpClass and the like)
    passes when some test of its class or module passes so."""
    lines = (text or '').splitlines()
    shown = {}
    for i, line in enumerate(lines):
        m = PROGRESS.match(line)
        if not m:
            continue
        tid, _ = test_id(m.group(1), m.group(2))
        rest = m.group(3)
        if ' ... ' not in rest and i + 1 < len(lines) and ' ... ' in lines[i + 1]:
            rest = lines[i + 1]             # a docstring line carries the status
        shown[tid] = rest.rsplit(' ... ', 1)[1].strip() if ' ... ' in rest else ''
    ran = [int(m.group(1)) for m in (RAN.match(line) for line in lines) if m]
    oks = [m for m in (OK_LINE.match(line.strip()) for line in lines) if m]
    whole = rc == 0 and bool(oks) and bool(ran) and ran[-1] >= 1
    plain = whole and oks[-1].group(0).strip() == 'OK'

    def passed(tid):
        return tid in shown and (plain or shown[tid] == 'ok')
    out = {}
    for tid in ids:
        owner, method = tid.rsplit('.', 1)
        if method in FIXTURES:
            ok = whole and any(passed(t) for t in shown if t.startswith(owner + '.'))
        else:
            ok = whole and passed(tid)
        out[tid] = 'ok' if ok else (shown.get(tid) or 'not run') if whole else 'run not ok'
    return whole and all(v == 'ok' for v in out.values()), out


def _start(launcher, argv, cwd, env, log_path, timeout=None):
    """The exit code of `argv` started by `launcher`, its output in the file `log_path`. None
    when it did not start (the log says why), or when it was still running after `timeout`
    seconds (None: no limit): the launcher's wait (Slot.wait, which watches for a stop on the
    same thread, so the tree is ended once) then ended its tree, and the log ends with a
    TIMED_OUT line."""
    with open(log_path, 'wb') as log:
        try:
            p = launcher.start(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=log,
                               stderr=subprocess.STDOUT, env=env)
        except (OSError, JobError, LockError) as e:
            log.write(('rerun: could not start %s: %s\n' % (argv, e)).encode('utf-8'))
            return None
        rc = launcher.wait(p, timeout)
    if rc is None:
        try:
            with open(log_path, 'a', encoding='utf-8') as log:
                log.write('\n%s: %s was still running after %s s; its process tree was ended\n'
                          % (TIMED_OUT, argv[-1], timeout))
        except OSError:
            pass
    return rc


def run_class(launcher, top, c, log, timeout=None):
    """`(rc, log text)` of `python -m unittest -v <class>` for one entry `c` of classes_of, run
    in the tree `top` (its directory `c['cwd']`) with the launcher's child environment and the
    mode's variables `c['env']`, its output in the file `log`. rc is None when it did not start,
    or when it was still running after `timeout` seconds (None: no limit; _start)."""
    env = runner.child_env(launcher)
    env.update(c['env'])
    argv = [sys.executable, '-m', 'unittest', '-v', c['cls']]
    cwd = os.path.join(top, *c['cwd'].split('/')) if c['cwd'] else top
    return _start(launcher, argv, cwd, env, log, timeout), _read(log)


def class_timeout(top, cfg):
    """Seconds one class run may take (run_class). A gate step has no time limit of its own, so
    this is the per-unit limit of the test runner the red logs come from, as
    kitlib.redfirst.run.run_timeout chooses it: in the kit, kit_tests' UNIT_TIMEOUT; elsewhere
    `.kit.json` "tool_tests".unit_timeout (pytests'; its schema default when unset). `cfg`: the
    loaded configuration of `top`."""
    from kitlib.content.oncommit import is_kit
    from kitlib import clock
    if is_kit(top):
        return clock.UNIT_TIMEOUT
    return cfg.section('tool_tests')['unit_timeout']


def run_classes(kind, name, slug, book_kw, tree, top, classes, gate, ctx, logs, base, say,
                setup=(), after=(), checks=None, timeout=None, scope=None, each=None, code=None):
    """One machine-lock slot, booked as a gate run of `kind` (lockrun.book with `book_kw`,
    gate=True and the tested `tree`), that runs the `setup` steps, then each entry of `classes`
    (classes_of) with run_class in the tree `top` (at most `timeout` seconds each), then the
    `after` steps, then the console-window report (runner.window_results). Steps run through
    runner.run_steps with `gate`, `ctx` and `checks`, logs in `logs`. A setup step that FAILs
    runs no class; a stop asked of the run starts nothing more. The targeted rerun
    (rerun_gate) and the daily full run's bisect probe (kitlib.dailyfull.bisect) both run here.

    `scope()`: a context manager entered once the slot is held and left before it is released
    (the rerun's control tree). `each(i, c, rc, text, log, slot)`: called once class i ran (the
    rerun runs its control there). `code(out)`: the release code when not stopped (default 0).

    `(out, None)`: out {setup, steps: run_steps results (`steps` with the window report),
    classes: [(c, rc, text, log)], stopped: None, or runner.stopped_outcome when the run was
    stopped and released `cancelled`}. `(None, Outcome)` when the booking is refused
    (runner.book_refusal)."""
    try:
        slot = lockrun.book(kind, name, slug, **dict(book_kw or {}, gate=True, tree=tree))
    except LockError as e:
        return None, runner.book_refusal(e, logs, base)
    out = {'setup': [], 'classes': [], 'steps': [], 'stopped': None}
    with slot:
        say(slot.held_text())
        with scope() if scope else contextlib.nullcontext():
            if setup:
                out['setup'] = runner.run_steps(slot.launcher, list(setup), gate, ctx, logs, say,
                                                checks or {}, halted=slot.stop_asked)
            broke = any(r['status'] == 'FAIL' for r in out['setup'])
            for i, c in enumerate([] if broke else classes):
                if slot.stop_asked():
                    break
                log = os.path.join(logs, 'class-%d.log' % (i + 1))
                rc, text = run_class(slot.launcher, top, c, log, timeout)
                out['classes'].append((c, rc, text, log))
                if each:
                    each(i, c, rc, text, log, slot)
            if after:
                out['steps'] = runner.run_steps(slot.launcher, list(after), gate, ctx, logs, say,
                                                checks or {}, halted=slot.stop_asked)
            out['steps'] += runner.window_results(slot, say)
        if slot.stop_asked():
            slot.release(1, 'cancelled')
            out['stopped'] = runner.stopped_outcome('gate run %s was stopped' % slot.id, logs,
                                                    base)
            return out, None
        slot.release(code(out) if code else 0, 'done')
    return out, None


def classes_of(red):
    """[{cls, env, cwd, ids}] of the red run's unittest failures (those with no `runner`), one per
    class, mode and directory."""
    out = []
    for s in red['steps']:
        for f in s.get('failures') or []:
            if f.get('runner'):
                continue
            key = (f['cls'], json.dumps(f.get('env') or {}, sort_keys=True), f.get('cwd') or '')
            for c in out:
                if (c['cls'], json.dumps(c['env'], sort_keys=True), c['cwd']) == key:
                    if f['id'] not in c['ids']:
                        c['ids'].append(f['id'])
                    break
            else:
                out.append({'cls': f['cls'], 'env': dict(f.get('env') or {}),
                            'cwd': f.get('cwd') or '', 'ids': [f['id']]})
    return out


def report_steps(red):
    """[(step name, its failures)] of the red run's FAIL steps whose failures carry a `runner`
    (gradle, dotnet): each reruns whole, and its ids are judged from its reports."""
    return [(s['name'], s['failures']) for s in red['steps']
            if s.get('status') == 'FAIL' and any(f.get('runner') for f in s.get('failures') or [])]


def _class_entry(cls, step, mine, ids, log):
    """The rerun record's entry of the class `cls` of a step rerun whole (`step`), whose failures
    `mine` (their runner, env, cwd and scope are the first one's) were judged `ids` {id: status}:
    it passes (tip 'pass') when every id is `ok`; there is no control."""
    first = mine[0]
    return {'cls': cls, 'step': step, 'runner': first.get('runner'),
            'env': dict(first.get('env') or {}), 'cwd': first.get('cwd') or '',
            'scope': first.get('scope'), 'ids': ids,
            'tip': 'pass' if all(st == 'ok' for st in ids.values()) else 'fail', 'log': log,
            'control': 'not run', 'control_log': None}


def judge_reports(top, whole, results, since):
    """The rerun record's class entries (_class_entry) of the `whole` steps (report_steps) once
    they ran again, one per step and class, each judged on its own ids: another test failing the
    step fails the step (the verdict), not the class. `results`: the rerun's step results;
    `since`: its start, epoch seconds (kitlib.gate.reports judge)."""
    by = {r['name']: r for r in results}
    out = []
    for name, failures in whole:
        r = by.get(name) or {}
        got = reports.judge(failures, _read(r.get('log')), top, since)
        for cls in dict.fromkeys(f['cls'] for f in failures):
            mine = [f for f in failures if f['cls'] == cls]
            out.append(_class_entry(cls, name, mine,
                                    {f['id']: got.get(f['id'], 'not run') for f in mine},
                                    r.get('log')))
    return out


def _key(f):
    return f['id'], json.dumps(f.get('env') or {}, sort_keys=True)


def new_failures(top, red, results, since, cwds):
    """`(entries, uncovered)` of the tests that failed in the steps the rerun ran whole (`results`:
    the red run's FAIL report steps and its NOT RUN steps) and that the red run did not fail:
    each FAIL step's own log is read as a red run's is (cover_step; `cwds`: {step: its directory
    in the tree `top`}; `since`: the rerun's start), and the ids, with their mode, the red run
    named are left out. `entries`: one _class_entry a step, class and mode, every id 'failed';
    `uncovered`: why a FAIL step's failing tests cannot be named; nothing of it is counted."""
    named = {_key(f) for s in red['steps'] for f in s.get('failures') or []}
    entries, uncovered = [], []
    for r in results:
        if r.get('status') != 'FAIL':
            continue
        got = cover_step(r, cwds.get(r['name']), top, since)
        uncovered += got['uncovered']
        if not got['failures'] and not got['uncovered']:     # as uncovered_of says a red one
            uncovered.append('%s: FAIL with no failing test parsed' % r['name'])
        fresh = [f for f in got['failures'] if _key(f) not in named]
        groups = {}
        for f in fresh:
            groups.setdefault((f['cls'], _key(f)[1]), []).append(f)
        entries += [_class_entry(cls, r['name'], mine, {f['id']: 'failed' for f in mine},
                                 r.get('log')) for (cls, _), mine in groups.items()]
    return entries, uncovered


def _control_tree(top, cfg, base, say):
    """`(path, None)` of a throwaway detached tree at `base`, or `(None, why)`."""
    try:
        main = remove_checks.main_checkout(top)
    except Exception as e:          # noqa: BLE001 - no control, said; never the verdict
        return None, None, 'the main checkout cannot be found: %s' % e
    path, why = scratch.make_tree(main, cfg.repo['worktrees_dir'], base)
    return main, path, why


def _drop_tree(main, path, base, cfg, say):
    wait_s = cfg.section('redfirst').get('hold_wait', 60)
    if not scratch.cleanup_here(main, path, base, [], [], wait_s, say):
        say(scratch.leftover_line(path, False, main))


def scope_of(top, cls):
    """The test file a class id names in the tree (`tests/gate/test_x.py`), else `tests`."""
    parts = cls.split('.')
    for n in range(len(parts), 0, -1):
        rel = '/'.join(parts[:n]) + '.py'
        if os.path.isfile(os.path.join(top, *rel.split('/'))):
            return rel
    return 'tests'


def _plain(text):
    """`text` safe inside a shell's double quotes: a `"` or backquote becomes `'`, a `$` `.`."""
    return text.replace('"', "'").replace('`', "'").replace('$', '.')


def name_part(text):
    """`text` as a FLAKE record name part: letters and digits, `-` between, upper case ('' when
    none is left). add_line's and gate.external's."""
    return re.sub(r'[^A-Za-z0-9]+', '-', str(text)).strip('-').upper()


def add_command(top, name, summary, scopes, branch, why):
    """The `backlog.py add FLAKE-<name>` line a flake prints, for the builder to report and the
    coordinator to decide on (skill builder, "Tests"): `name` (cut to 40 characters, `TEST` when
    empty), the `summary` title, one quoted `--scope` per member of `scopes`, `--found-on` the
    branch (`none` when there is none) and the not-folded reason `why`, which the record keeps in
    its body's `## Found` section. The summary, scopes and reason go through _plain, so no shell
    reads a quote, backquote or `$` in them. add_line's and gate.external's."""
    return ('%s add FLAKE-%s --summary "%s" %s --found-on %s --why-not-folded "%s"'
            % (kitroot.command('backlog', top), name[:40] or 'TEST', _plain(summary),
               ' '.join('--scope "%s"' % _plain(s) for s in scopes), branch or 'none',
               _plain(why)))


def add_line(top, branch, head, classes):
    """The `backlog.py add` line a FLAKE prints (add_command). The summary is a short title,
    within plan_edit.SUMMARY_MAX (the class, cut to 60 characters, and the tip); the failing test
    ids go into the not-folded reason. A gradle or dotnet class's scope is its module or project
    folder (`scope`); one at the tree root (scope '') takes its build files there
    (reports.root_files), or `none` when it has none. Each scope member is its own quoted
    `--scope` (backlog.py takes one member a flag); a nested JVM class's `$` becomes `.`."""
    def scopes_of(c):
        if c.get('scope') is None:
            return [scope_of(top, c['cls'])]
        return [c['scope']] if c['scope'] else reports.root_files(top, c.get('runner')) or ['none']
    ids = [t for c in classes for t in c['ids']]
    cls = classes[0]['cls'].split('.')[-1]
    name = name_part(cls)
    scopes = sorted({s for c in classes for s in scopes_of(c)})
    more = ' and %d more' % (len(classes) - 1) if len(classes) > 1 else ''
    return add_command(top, name, 'flaky: %s%s in gate.py at %s' % (cls[:60], more, head[:10]),
                       scopes, branch,
                       "a flake outside this branch's story; it failed in gate.py and passed its "
                       'targeted rerun: %s' % ', '.join(ids))


def rerun_gate(root, slug=None, log_dir=None, say=None, book_kw=None):
    """`gate.py --rerun` (module docstring): an Outcome, OK for FLAKE, FAILED for REAL (or VOID:
    the tree or HEAD changed while it ran), REFUSED when nothing can be rerun, or a machine
    lock code. The `code=` callback of run_classes gives the slot's release code, and also judges
    the report steps' ids (judged, judge_reports) and stores them in `ctl`: it is the only point
    before the slot is released that sees the run's `out`; the record and the FLAKE line read
    that one judgement."""
    say = say or runner._quiet
    top, why = repo.toplevel(root)
    if not top:
        return G.Outcome(G.REFUSED, ['REFUSED: %s' % why])
    try:
        cfg = kconfig.load(top)
    except ConfigError as e:
        return G.Outcome(G.REFUSED, ['REFUSED: %s' % e])
    why = stash.refusal(top)
    if why:
        return G.Outcome(G.REFUSED, ['REFUSED: %s' % why])
    head, why = refs.head(top)
    if not head:
        return G.Outcome(G.REFUSED, ['REFUSED: no HEAD commit: %s' % why])
    branch, _ = refs.current_branch(top)
    entries, why = gitstatus.status(top)
    if entries != []:
        return G.Outcome(G.REFUSED, ['REFUSED: the work tree is not clean (%s): a targeted rerun '
                                     'reruns the commit its red run gated' % (
                                         why or '%d path(s)' % len(entries))])
    try:
        reds, reruns = load(top, head)
    except RerunError as e:
        return G.Outcome(G.REFUSED, ['REFUSED: the rerun records of %s: %s' % (head[:10], e)])
    if not reds:
        return G.Outcome(G.REFUSED, ['REFUSED: no red gate.py run of HEAD %s is recorded '
                                     '(only a whole --full or default-mode gate of a clean tree '
                                     'writes one)' % head[:10]])
    why = _facts_check(top, head, reds + reruns)
    if why:
        return G.Outcome(G.REFUSED, ['REFUSED: %s' % why])
    red = reds[-1]
    if any(r.get('red') == red['hash'] for r in reruns):
        return G.Outcome(G.REFUSED, ['REFUSED: the latest red run of %s was rerun already; one '
                                     'rerun per red run: the next step is a fix, or a new '
                                     'gate.py' % head[:10]])
    ids, why = branch_twice(top, head, red['base'], reds, reruns)
    if ids is None:
        return G.Outcome(G.REFUSED, ['REFUSED: %s' % why])
    if ids:
        return G.Outcome(G.FAILED, ['RERUN REAL: %s; nothing was rerun' % _twice_text(ids)],
                         verdict=REAL)
    if red.get('gate_config') != gate_ok.config_hash(gate_ok.gate_config(cfg)):
        return G.Outcome(G.REFUSED, ['REFUSED: the gate config is not the one the red run used'])
    unc = uncovered_of(red)
    if unc:
        return G.Outcome(G.REFUSED, ['REFUSED: the red run is uncovered, so only a passing '
                                     'gate lands this tip:'] + ['  %s' % u for u in unc])
    classes = classes_of(red)
    whole = report_steps(red)
    not_run = [s['name'] for s in red['steps'] if s['status'] == 'NOT RUN']
    again = [s['name'] for s in red['steps']
             if s['status'] == 'NOT RUN' or s['name'] in dict(whole)]
    base = red['base']
    try:
        eff = detect.effective(cfg, top, base=base)
        gate = eff.gate
        built = {s.name: s for s in S.build(gate, top, base, cfg.tools_dir,
                                            full=red.get('full') is True)}
    except (detect.DetectError, S.GateConfigError) as e:
        return G.Outcome(G.REFUSED, ['REFUSED: %s' % e])
    missing = [n for n in again if n not in built]
    if missing:
        return G.Outcome(G.REFUSED, ['REFUSED: the gate has no step %s now' % ', '.join(missing)])
    steps = [built[n] for n in again]
    cwds = {s.name: reports.inside(top, s.cwd or top) for s in steps}
    checks, options, why = runner.load_checks(cfg, steps)
    if checks is None:
        return G.Outcome(G.REFUSED, ['REFUSED: %s' % why])
    changed, _ = runner.changed_since(top, base)
    name = place.repo_name(cfg, top)
    logs = runner.new_log_dir(cfg, top, name, 'rerun-' + (branch or head[:10]), log_dir)
    started = gate_ok.utc()
    say('targeted rerun of %s at %s (red run of %s): %d class(es)%s%s' % (
        branch or '(detached)', head[:10], red['ended'], len(classes),
        '; steps rerun whole for their test reports: %s' % ', '.join(n for n, _ in whole)
        if whole else '',
        '; steps never reached: %s' % ', '.join(not_run) if not_run else ''))
    store = (book_kw or {}).get('store') or Store()
    over = budget.refusal(top, store, name, branch or None, say)
    if over:
        return G.Outcome(G.REFUSED, over)
    gatecap.wait_turn(store, name, say)
    timeout = class_timeout(top, cfg)
    done, ctl = [], {'tw': None}

    @contextlib.contextmanager
    def control_tree():
        main, tw, why = _control_tree(top, cfg, base, say)
        if why:
            say('control: no tree at the base %s (%s); the controls are not run' % (base[:10], why))
        ctl['tw'] = tw
        try:
            yield
        finally:
            if tw:
                _drop_tree(main, tw, base, cfg, say)

    def each(i, c, rc, text, log, slot):
        passed, got = judge_class(text, rc, c['ids'])
        control, clog = 'not run', None
        if ctl['tw'] and not slot.stop_asked():
            clog = os.path.join(logs, 'class-%d.base.log' % (i + 1))
            crc, ctext = run_class(slot.launcher, ctl['tw'], c, clog, timeout)
            cpass, _ = judge_class(ctext, crc, c['ids'])
            control = 'green' if cpass else (
                TIMED_OUT_CONTROL if crc is None and TIMED_OUT in (ctext or '') else
                'absent' if ABSENT.search(ctext or '') else 'red')
        late = rc is None and TIMED_OUT in (text or '')
        say('%-5s %s%s at the tip%s; control at the base %s: %s%s' % (
            'PASS' if passed else 'TIMED OUT' if late else 'FAIL', c['cls'],
            ' (%s)' % ', '.join('%s=%s' % kv for kv in sorted(c['env'].items()))
            if c['env'] else '',
            ' (still running after %s s, so it does not pass)' % timeout if late else '',
            base[:10], control,
            ' (also red at base)' if control == 'red' else
            ' (still running after %s s; inconclusive)' % timeout
            if control == TIMED_OUT_CONTROL else ''))
        done.append(dict(c, tip='pass' if passed else 'fail', ids=got, log=log,
                         control=control, control_log=clog))

    def judged(out):
        """The report steps' class entries (judge_reports), judged once: in the release code
        (code=), the one point before the slot is released that sees `out`."""
        if 'reports' not in ctl:
            ctl['reports'] = judge_reports(top, whole, out['steps'], since_of(started))
            for c in ctl['reports']:
                say('%-5s %s at the tip, from the %s reports of the step %s rerun whole; no '
                    'control' % ('PASS' if c['tip'] == 'pass' else 'FAIL', c['cls'],
                                 c['runner'], c['step']))
        return ctl['reports']

    def flaky(out):
        return (all(c['tip'] == 'pass' for c in done + judged(out)) and
                all(r['status'] in PASSING for r in out['steps']))
    ctx = {'root': top, 'base': base, 'merged': False, 'changed': list(changed or []),
           'options': options}
    mine = {'branch': branch} if branch else {}
    out, refused = run_classes(
        gate['kind'], name, slug or place.slug_of(branch or head[:10]),
        dict(book_kw or {}, gate_mode='rerun', **mine), red['tree'], top, classes, gate, ctx,
        logs, base, say,
        after=steps, checks=checks, timeout=timeout, scope=control_tree, each=each,
        code=lambda o: 0 if flaky(o) else 1)
    if refused is not None:
        return refused
    if out['stopped'] is not None:      # no rerun record: the red run keeps its one rerun
        return out['stopped']
    results = out['steps']
    flake = flaky(out)
    done += judged(out)
    passed = [c for c in done if c['tip'] == 'pass']
    fresh, unnamed = new_failures(top, red, [r for r in results if r['name'] in again],
                                  since_of(started), cwds)
    for c in fresh:
        say('FAIL  %s at the tip, failed in the step %s rerun whole, which its red run did not '
            'fail it in; no control' % (c['cls'], c['step']))
    for u in unnamed:
        say('rerun whole, its failing tests cannot be named (%s); nothing of it is counted' % u)
    done += fresh
    after, _ = gitstatus.status(top)
    head_now, _ = refs.head(top)
    void = None
    if after != []:
        void = 'the work tree changed while the rerun ran'
    elif head_now != head:
        void = 'HEAD moved while the rerun ran'
    verdict = VOID if void else (FLAKE if flake else REAL)
    rec = {'kind': RERUN, 'commit': head, 'tree': red['tree'], 'red': red['hash'],
           'started': started, 'ended': gate_ok.utc(), 'log_dir': logs, 'base': base,
           'classes': done, 'steps': [{'name': r['name'], 'status': r['status']} for r in results],
           'verdict': verdict, 'void': void}
    lines = []
    try:
        path, _ = _write(top, rec)
        lines.append('rerun record: %s' % path)
    except RerunError as e:
        lines.append('FAILED: the rerun record could not be written: %s' % e)
        return G.Outcome(G.FAILED, ['RERUN %s, unrecorded' % verdict] + lines, verdict=verdict)
    red_base = [c['cls'] for c in done if c['control'] == 'red']
    if red_base:
        lines.append('also red at base %s: %s (a break that was there before this branch)' % (
            base[:10], ', '.join(red_base)))
    lines.append('logs: %s' % logs)
    if verdict == FLAKE:
        lines = ['RERUN FLAKE: every failing test passed at the tip, and every step rerun whole '
                 'passed; the tip lands on this record'] + lines + [
            'report this line to your coordinator, who decides on filing it:',
            '  ' + add_line(top, branch, head, classes + judged(out))]
        return G.Outcome(G.OK, lines, verdict=verdict, record=path)
    if fresh:
        lines.append('failed in this rerun, not in its red run: %s' % ', '.join(
            t for c in fresh for t in c['ids']))
    if verdict == REAL and passed:
        lines += ['these red-run tests passed their rerun; report this line to your coordinator, '
                  'who decides on filing it:', '  ' + add_line(top, branch, head, passed)]
    head_line = ('RERUN VOID: %s; the tip does not land on this rerun' % void if void else
                 'RERUN REAL: a failing test failed again, or a step did not pass: the failure is '
                 'real, and the tip never lands on it')
    return G.Outcome(G.FAILED, [head_line] + lines, verdict=verdict, record=path)
