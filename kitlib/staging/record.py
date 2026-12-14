"""kitlib.staging.record: the phase record of one attempt to move the main branch
(docs/modules/staging-design.md "The phase record").

One folder per attempt, `<gate log base>/promote/<stamp>-<sha10>/` (next_stamp), holding
`promote.json` (FILE), never in the daily full run's results folder: a promotion's green is never
a daily green.
The record (SCHEMA 1):

  schema      1
  via         "promotion" (the diff-selected run, kitlib.staging.promote)
  sha         the commit the attempt moves main to (the staging tip it tested)
  base        `<remote>/<main>` the attempt tested against (its full hash), or None
  phase       one of LIVE (not finished: the next run recovers it) or ENDS
  started, updated   local times, ISO seconds
  pid         the process that wrote the record last
  log_dir     the gate's log folder, or None
  why         the reason of an end other than done, or a note
  tries       the pushes tried
  announced   True once the hub job has pushed its hub item (ANNOUNCE)
  history     [[phase, time], ...], oldest first
  inspect     what a red hands the coordinator (kitlib.staging.culprit after_red, no probe):
              {red, results, since} and {failures, failing, suspects, suspects_from
              [, suspects_why]}, or {why} when they could not be read
  fix         the coordinator's mark that the red's fix landed on the staging branch
              (kitlib.staging.promote fixed): {sha, at}
  culprit     a red attempt's culprit hunt (after_red on a repeat, or promote.hunt): {verdict,
              red, pid} while it runs (verdict HUNTING; `stopped` once the hub job's look found
              that run gone), then {end, verdict, merge, by, suspects, probes, red[, mode]}
  revert      for a culprit found: {branch, base, commit, note} (the local branch prepared), or
              {why[, base]} when none could be
  machine     a red the machine window ended (kitlib.staging.promote MACHINE_WINDOW_S): every
              FAIL's machine reason (kitlib.gate.rerun.machine_only); never on a tree's red

Phases: tested (green, its record written) -> pushing -> pushed (main is S on the remote) -> done
(the main checkout's local main synced as far as it safely can). The ends: red (a step failed),
behind (main moved since the test: tested again next time), refused (the pre-push guard refused
the push), diverged (main holds commits the staging branch lacks), failed (the push could not be
made or verified in PUSH_TRIES tries, or the tested record could not be written), error (the gate
refused to run on the tip), machine (every FAIL was the machine's: tested again next time, until
machine_since's streak is older than the promotion's window), standing-hold (every FAIL was a
`"promote_hold"` step's: the repository's own hold, such as a daily hold, not the tree's),
skipped (the gate's machine-lock slot was not given, or a stop came while it waited: nothing
tested, the tip is gated again next time; never a hold or announced).
HOLDS never test the same tip again (failed among them, so a tip whose push or record keeps
failing is not gated again on every hub tick): a new staging tip is a fresh attempt, and a
refused one waits for the owner's action as well. ANNOUNCE get one hub item each (Attempt.event:
a red one whose culprit's revert branch was prepared is word `revert`, a red the machine window
ended is word `machine-red`). Every hold is announced but standing-hold: the hold is the
repository's own work item (its daily red), and each new tip meets it again until it clears.

The records are written atomically (kitlib.fs.atomic) and only by the run holding the promote
lock (kitlib.staging.promote.lock_for), the hub job's `announced` mark included.
"""
import datetime
import json
import os

from kitlib.fs import atomic

SCHEMA = 1
FILE = 'promote.json'
STAMP_FORMAT = '%Y%m%d-%H%M%S-%f'   # an attempt folder's stamp (stamp_now, next_stamp)
DIR = 'promote'
LIVE = ('tested', 'pushing', 'pushed')
STANDING = 'standing-hold'      # every FAIL a promote_hold step's (kitlib.staging.promote)
SKIPPED = 'skipped'     # the gate's slot was not given (kitlib.staging.promote): nothing tested
ENDS = ('done', 'red', 'behind', 'refused', 'diverged', 'failed', 'error', 'machine', STANDING,
        SKIPPED)
HOLDS = ('red', 'refused', 'diverged', 'failed', 'error', STANDING)
ANNOUNCE = ('red', 'refused', 'diverged', 'failed', 'error')
HUNTING = 'hunting'     # a culprit hunt's verdict while it runs (kitlib.staging.culprit)


class RecordError(Exception):
    """A record that could not be written, or a phase that is not one."""


def now_text():
    return datetime.datetime.now().isoformat(timespec='seconds')


def stamp_now():
    """The folder stamp: local time to the microsecond, so two attempts of one second still sort
    in the order they started (attempts() reads them by folder name)."""
    return datetime.datetime.now().strftime(STAMP_FORMAT)


def next_stamp(folder):
    """stamp_now(), or 1 microsecond past the newest stamp already under `folder` when the clock has not
    passed it: Windows' clock before Python 3.13 ticks every 15.6 ms, so attempts of one tick
    would share a stamp and sort by sha, or share a folder. The read and the write are not one
    step: attempts start only under promote.py's promote lock, one run at a time."""
    now = stamp_now()
    try:
        names = os.listdir(folder)
    except OSError:
        return now
    last = None
    for name in names:
        try:
            t = datetime.datetime.strptime(name.rsplit('-', 1)[0], STAMP_FORMAT)
        except ValueError:
            continue                    # a stamp a caller gave, or another file
        last = t if last is None or t > last else last
    if last is None or now > last.strftime(STAMP_FORMAT):
        return now
    return (last + datetime.timedelta(microseconds=1)).strftime(STAMP_FORMAT)


class Attempt(object):
    """One attempt's record at `path` (its `rec`, a dict)."""

    def __init__(self, path, rec):
        self.path, self.rec = path, rec

    @property
    def phase(self):
        return self.rec.get('phase')

    @property
    def sha(self):
        return self.rec.get('sha')

    @property
    def folder(self):
        return os.path.dirname(self.path)

    def live(self):
        return self.phase in LIVE

    def event(self):
        """`(word, detail id)` of this attempt's hub item: ('revert', the culprit's sha10) when a
        revert branch was prepared, ('machine-red', its sha10) for a red the machine window ended
        (its `machine`), else (its phase, its sha10)."""
        if (self.rec.get('revert') or {}).get('branch'):
            return 'revert', ((self.rec.get('culprit') or {}).get('merge') or '?')[:10]
        if self.phase == 'red' and self.rec.get('machine'):
            return 'machine-red', (self.sha or '?')[:10]
        return self.phase, (self.sha or '?')[:10]

    def set(self, phase, why=None, **more):
        """Move to `phase` (LIVE or ENDS) and write the record; `why` replaces the reason when
        given; `more` sets other keys. RecordError for a phase that is not one, or a failed
        write."""
        if phase not in LIVE + ENDS:
            raise RecordError('no phase %r: the phases are %s' % (phase, ', '.join(LIVE + ENDS)))
        when = now_text()
        self.rec.update(more)
        self.rec.update(phase=phase, updated=when, pid=os.getpid())
        if why is not None:
            self.rec['why'] = why
        self.rec.setdefault('history', []).append([phase, when])
        self.write()
        return self

    def write(self):
        try:
            atomic.write_text(self.path, json.dumps(self.rec, indent=1, sort_keys=True) + '\n',
                              makedirs=True)
        except OSError as e:
            raise RecordError('the phase record %s could not be written: %s' % (self.path, e))


def start(folder, sha, base, phase, via='promotion', why=None, log_dir=None, stamp=None, **more):
    """A new attempt's record under `folder`, written at `phase`; `more`: other keys (as set's)."""
    path = os.path.join(folder, '%s-%s' % (stamp or next_stamp(folder), sha[:10]), FILE)
    rec = {'schema': SCHEMA, 'via': via, 'sha': sha, 'base': base, 'phase': None,
           'started': now_text(), 'updated': None, 'pid': None, 'log_dir': log_dir,
           'why': why, 'tries': 0, 'announced': False, 'history': []}
    return Attempt(path, rec).set(phase, **more)


def attempts(folder):
    """Every readable attempt under `folder`, oldest first (by folder name)."""
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return []
    found = []
    for name in names:
        path = os.path.join(folder, name, FILE)
        try:
            with open(path, encoding='utf-8') as f:
                rec = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(rec, dict) and rec.get('schema') == SCHEMA:
            found.append(Attempt(path, rec))
    return found


def unfinished(found):
    """The latest attempt of `found` (attempts()) that is not finished, or None."""
    return next((a for a in reversed(found) if a.live()), None)


def held(found, sha):
    """The latest attempt of `found` at `sha` that ended in one of HOLDS, or None: that tip is
    never tested again."""
    return next((a for a in reversed(found) if a.sha == sha and a.phase in HOLDS), None)


def machine_since(found, sha):
    """When the streak of `machine` ends at `sha` began, epoch seconds: the `started` of the
    oldest attempt in the unbroken run of them at the newest end of `found` (attempts()); None
    when the newest attempt is not one. A SKIPPED end, at any sha, is stepped over (it tested
    nothing); another sha or any other end breaks the streak. An
    unreadable `started` falls back to that attempt folder's mtime (0.0 when that cannot be read
    either, so the streak reads as old). `started` is local time with no zone, so across a
    daylight-saving change the age is off by that hour."""
    first = None
    for a in reversed(found):
        if a.phase == SKIPPED:
            continue
        if a.sha != sha or a.phase != 'machine':
            break
        first = a
    if first is None:
        return None
    try:
        return datetime.datetime.fromisoformat(first.rec.get('started')).timestamp()
    except (TypeError, ValueError, OverflowError, OSError):
        try:
            return os.path.getmtime(first.folder)
        except OSError:
            return 0.0


def unannounced(found):
    """The attempts of `found` that ended in one of ANNOUNCE and have no hub item yet."""
    return [a for a in found if a.phase in ANNOUNCE and not a.rec.get('announced')]


def hunting(a):
    """Whether attempt `a`'s culprit hunt is marked as running (kitlib.staging.culprit HUNTING)."""
    return (a.rec.get('culprit') or {}).get('verdict') == HUNTING


def line(a):
    """The status line of attempt `a`, with its hunt's verdict and revert branch when it has
    them."""
    r = a.rec
    hunt, rev = r.get('culprit') or {}, r.get('revert') or {}
    more = ''
    if hunt.get('verdict'):
        more += '; hunt: %s' % hunt['verdict']
    if rev.get('branch'):
        more += '; revert branch %s' % rev['branch']
    elif rev.get('why'):
        more += '; no revert: %s' % rev['why']
    return 'promote   %s %s %s at %s%s%s' % (
        (r.get('phase') or '?').upper(), (r.get('sha') or '?')[:10],
        'on main %s' % (r.get('base') or '?')[:10], r.get('updated') or r.get('started') or '?',
        ' - %s' % r['why'] if r.get('why') else '', more)


def more_line(a):
    """The indented line of attempt `a`'s `inspect` and `fix`, or None when it has neither."""
    ins, fix = a.rec.get('inspect') or {}, a.rec.get('fix') or {}
    bits = []
    if ins.get('why'):
        bits.append('inspect: %s red; %s' % (', '.join(ins.get('red') or []), ins['why']))
    elif ins:
        bits.append('inspect: %s red, %d failing test(s), suspects %s' % (
            ', '.join(ins.get('red') or []), len(ins.get('failures') or []),
            ' '.join(s[:10] for s in ins.get('suspects') or []) or 'none'))
    if fix.get('sha'):
        bits.append('fix marked %s at %s' % (fix['sha'][:10], fix.get('at') or '?'))
    return '          %s' % '; '.join(bits) if bits else None
