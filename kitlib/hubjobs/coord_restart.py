"""kitlib.hubjobs.coord_restart: the hub server restarts a stopped coordinator on the account that
resets first among those under the limit, else its last account (docs/launcher.md "Hub restart").

  make(sources) -> jobs.Job | None   the job; None when launcher.state_dir is not set
  decide(key, entry, live, record, last_stop, down_runs, accounts, now, wake=None, claimed=False,
         owner_on=False)
                                     -> Decision: the whole restart decision, pure: no file,
                                     process or clock is read
  backlog_wake(offered, baseline)    a Wake when the offer holds a record id the baseline does not
  owner_wake(key, items, since)      a Wake when an owner answer or a decided approval for the key is
                                     newer than `since` (owner_since: the stopped session's start,
                                     else its stop); owner_items reads them from Sources.pending
  offered_ids(settings, key, entry, session_live=None)
                                     the record ids `backlog.py next --session <key>` offers the
                                     entry's coordinator (BacklogUnread when the store or the
                                     repo's cap cannot be read)
  session_liveness(sessions, live)   the offer's session liveness from one run's own reads
  not_running(sessions, live)        [(key, reason)] of every agent entry not running, pure
  last_account(entry, record)        the account a coordinator last ran on, or None
  RestartJob(settings, ...)          its run(ctx): the boot one-shot, then read the state, decide
                                     each entry, start one
  boot_action(record, uptime_s, now) RUN, MARK or None: what the boot one-shot does, pure
  ready_step(key, entry, live, ready, newest, crossing, quiet, owner_on, now)
                                     -> _crossover_decide.Decision: a running coordinator's next
                                     step on its own `restart` or `stop` hand-off record, pure
  deliverer(sources)                 deliver(name, text) -> True when the hub's push wrote the
                                     message or may have: this job's and the usage crossover's
  count_stop(c, now), transcript_ages(finder, names, now), finish_move(settings, key, target, new)
                                     a stop counted with its backoff, transcript ages by name, the
                                     sessions.json move a hand-off left undone: this job's and the
                                     usage crossover's

Every EVERY_S the job lists the processes, reads sessions.json, stop.log and the usage files, and
runs decide() for each coordinator entry (an agent entry) that kitlib.launcher.lookup.down_entries lists.
A Start runs `<kit>/tools/launch.py start --session KEY --account N` as a child, the line launcher.md
"Hub restart" gives, at most one per run. The job events it raises (ctx.event, detail `KEY:aN`; pushed
to nobody, its health shows them):
`restarted` (or `restarted-unchecked` when the account has no usage file, so its limit was not
checked, as launch.py's own headroom check does), `over-limit`, `not-signed-in` and `gave-up`,
each once per time the coordinator is down. The hub keeps one owed push per job and a newer one
replaces it, so a run pushes at most one event: one word, its detail every `KEY:aN` of that word
that fits the 64-character field, joined by '.'. Only what that event carries counts as told; the
rest goes out on a later run. A start that ends a failing streak (jobs.FAIL_PUSH failures in a row,
so the framework pushes `recovered` straight after the run, replacing anything owed) pushes its
`restarted` on the next run instead. A child that exits non-zero or does not end in
START_TIMEOUT_S is a failure (health), and counts as a start for the backoff and the cap.

Held, never started: a live session of the entry's stem (any account or recycle, the test
`launch.py start --session` refuses on: never a second copy); a claim of the usage crossover, the
hub moving this very session (kitlib.hubjobs.usage_crossover claims, which lapse: a bad
usage-crossover.json fails the run as a bad state file does); a deliberate stop, meaning a
stop.log line with no successor for a session of the stem (`launch.py stop --name X` without
--successor, this job's step on a `stop` record, Ready records) newer than the last time the job saw the
coordinator alive, or with no sighting at all; a coordinator seen down on fewer than DOWN_RUNS runs
in a row (a hand-off gets time to start it first); START_CAP starts in
CAP_WINDOW_S already; a start sooner than BACKOFF_S after the last.

A wake lifts the deliberate-stop hold, and only it (every other hold still applies): the repo has
gained startable records, meaning `backlog.py next --session` for the coordinator's session (its
sessions.json key, and no session too when the key is its repo's name, the repo's main coordinator;
up to the repo's cap, narrowing on, so a record offered only narrowed counts) offers a record id that it did not offer on the first run after that stop that read it (the
baseline, kept as `held` {stop_at, ids}). So a coordinator woken for some records that stops again
is not woken for them again. The offer is read only for an entry held on a deliberate stop whose
autostart and pace_hold (DOWN_RUNS, the cap, the backoff) pass, through kitlib.backlog
(opener.open_store with no fetch, plan_narrow.offer_for), from the store the repo's .kit.json names,
else the PM data worktree's (store_live.pm_data_live_store). A store or a cap that cannot be read wakes
nothing and is a note, not a failure. The wake judges session liveness as `next` does
(session_liveness, from the run's own sessions.json and process listing): a record of a session that
is not running takes no place in the offer, so the wake sees what `next` offers. An owner wake (an
answered or filed question it asked, class ones included, or a decided approval of its repo, newer
than the stopped session's start) is read first, on the same terms, and needs no baseline. A wake
start passes `--prompt` with the reason, the new ids and the entry's state note path.

The account: accounts.restart_pick, the signed-in account whose week resets first of those whose
week has reset (accounts.week_state: a recorded reset passed, 0%, even on a stale reading) or
whose reading no older than pmwatch.STALE_MINUTES is under accounts.HEADROOM_LIMIT of its week (a
missing or unknown reading never counts as under, nor a stale one whose week has not reset). The
five-hour window is never read. With none, the last account as before, held when it is not
known, not signed in, or at or over accounts.HEADROOM_LIMIT of a week that has not reset; a stale
reading under the limit still starts there.

The hub is the only thing that restarts agents (the launcher's sign-in task is retired,
docs/launcher.md "Autostart"). After a boot it also runs, once, `launch.py after-reboot` as a
detached windowless child: it starts the plain sessions, and leaves the
coordinators to this job. It runs once per boot, at any uptime: on the hub process's first run
whose boot (now - uptime) is not the one kept, so a late sign-in still gets it and a hub restart in
the same boot does not. With no boot kept at all (a first install, a lost file) and the machine up
BOOT_S or more, the boot is only kept: that hub start is not a boot's. A bad state file is read as
no boot kept and nothing is written. after-reboot logs to after-reboot.log itself.

Owner switches. Each run reads the hub's settings/ documents once (HubReads.settings) and
applies the owner's coordinator switches to sessions.json's `autostart` before anything reads it
(kitlib.hubclient.ownersettings.apply): off is never started, and on with no fill hold on its
repo (fill_watch's fill-hold.json; an unreadable one keeps the wake rule, with a note) starts
after a deliberate stop with no wake (decide's owner_on). The first run that sees a switch version
new to it keeps it as `toggle_seen`, and a key switched on in it and down counts DOWN_RUNS at once,
so it starts on that run; every other hold still applies.

A run's note names every agent entry (sessions.json `agent` true, key not `_`-prefixed) that is
not running, neither its name nor another session of its stem live (not_running): one the job
decides on gets its own `KEY: <reason>`; one it never restarts is in one `left down: KEY
(autostart off), ...` note, with the first reason that holds, tested in this order: `no name`
(its liveness cannot be read, so it is tested first), `no stem`, `started by <key>` (an entry with
`by`, an extra its own coordinator starts: down_entries never lists it, so the job never starts it),
`autostart off`. The note says `every coordinator is running` only when there is none.

Owner starts. The hub's Settings page asks for a repo's coordinator on an account (POST
coordinators/start, the owner's: kitlib.hubsite.apicoords); make publishes
`sources.coord_start(key, account)`, which queues it (RestartJob.request: newest per key wins) and
runs the job at once through `sources.run_job` (serve sets it: jobs.Jobs.run_now) on a thread of its
own, and `sources.coord_starts()`, what is queued and each key's last outcome. A run takes one
queued request (the oldest) before the down loop, and it is that run's one start: the down loop
starts nothing and the ready pass is skipped. A request that arrives while a run is going (run_now
refuses then) is taken at that run's end when the run started nothing, else by the next run. Its
child is `launch.py start --session KEY --account N` (start_argv, run_child), which refuses a stem
already running or an account not signed in. Only a child that exits 0 writes the record:
`started_at` now (the new session's start, owner_since's baseline, so an owner answer pending
before it wakes it no more) and `held` dropped; `starts` is left alone (the owner's start counts
toward no cap or backoff) and the key's down count is cleared. A child that fails is in its outcome
and the run's note, never a job failure, and is not retried.

Ready records. A run that starts no down coordinator then reads the hub's newest hand-off record of
each running coordinator (HubReads.handoffs) and acts on one record of kind `restart` (`launch.py
handoff --session KEY --recycle --state <its state_path>`, then, once its successor has checked
in, `launch.py stop --name OLD --pid P --successor NEW`) or `stop` (`launch.py stop --name OLD --pid
P`, so stop.log holds it as a deliberate stop and the wake starts it again), at most one child per
run, decided by ready_step. Acted on only when: its C-number is above the last one taken; one
process of the stem runs, created before the record's `at`; the usage crossover has no crossing open
for the key, of any age (usage_crossover.open_crossings; the down path's claims lapse after 2 h) (the crossover asks for these records itself); the transcript has been quiet
_crossover_decide.QUIET_S; and the session has not written since the record, READY_SLACK_S allowed
(a session resumed after it: the record is stale, taken and ignored). A `restart` also needs autostart not off
and fewer than RECYCLE_CAP recycles in CAP_WINDOW_S; a `stop` on a key the owner switched on is
never acted on (left running idle, noted). The crossings and the record are read again just before
the claim, which is written before the child: a record is taken once. A recycle is no crash start:
not in `starts`, no cap or backoff. The old session is matched by pid and creation time; its stop
is retried after _crossover_decide.BACKOFF_S, given up after STOP_TRIES refusals. Its successor up
but sessions.json not moved: the move is written (finish_move). A check-in is any newer record of the
key whose `at` is after the successor's creation. `gave-up` (detail KEY:aN) once per claim: a stale
`restart`, the recycle cap, no successor in START_WAIT_S or no check-in in WAIT_CHECKIN_S
(_crossover_decide's, as the crossover waits; never a stop), a stop refused to the end.
A failed child is a failure (health), not retried.

Memory recycle (kitlib.hubjobs._memory_recycle). A run that started nothing, took no owner start and
acted on no ready record then asks each running coordinator whose session's process tree holds more
private memory than launcher.memory_recycle_mb, and that is idle, to checkpoint and post a `restart`
ready record (HubReads.deliver), which the ready pass above recycles. Its read order, what counts as
busy and when it asks again are in that module's docstring. A `restart` record posted after the
hub's ask of that same process is claimed only while no work process runs in the session's tree
(_memory_recycle.work_rows): the record's transcript check cannot see a command the session started
after posting it.

State kept across hub restarts, in <launcher.state_dir>/coord-restart.json:
{key: {seen_at, started_at, account, starts, held, toggle_seen, ready, memory}}: the last time a session of the stem was seen
running, when it started (its process's creation time), the account it ran on, the epoch seconds of the job's own starts, the wake baseline of the
deliberate stop it is held on (dropped once it is seen running), the version of the owner's
switch for it the job last saw (Owner switches), and the ready record taken: {c, recycles, account,
gave[, kind, at, state_path, old, pid, created, new, start_at, stop_tries, stop_retry_at]}: its
C-number, the recycles in CAP_WINDOW_S, the account, `gave-up` OWED or TOLD, and while it is acted
on its kind, time and state note, the old session's name, pid and creation time, the successor's
name and start, the stop count and backoff (only {c, recycles, account, gave} once done), and the memory recycle's
last ask {pid, created, asked_at, mb}; and BOOT_KEY: {boot_at}, the
boot (epoch seconds) after-reboot last ran for. The down count and what was pushed are in memory
only, so a hub restart waits DOWN_RUNS runs again.
"""
import collections
import datetime
import math
import os
import re
import subprocess
import sys
import threading
import time

from kitlib import kitroot, platform, pmwatch
from kitlib.hubclient import ownersettings
from kitlib.hubsite import jobs
from kitlib.launcher import accounts as A
from kitlib.launcher import lookup, state
from kitlib.launcher.settings import LaunchError
from kitlib.proc import job, listing, spawn

NAME = 'coord-restart'
EVERY_S = 300
FIRST_S = 120                  # after the hub starts
BOOT_S = 30 * 60               # no boot kept and up this long: keep the boot, do not run
BOOT_SAME_S = 120              # two boot times this close are one boot (uptime and clock jitter)
BOOT_DRIFT = 1e-3              # ... or within this share of the uptime: NTP slews the wall clock,
                               # not the tick count, so now - uptime drifts ~10-100 ppm
RUN, MARK = 'run', 'mark'      # boot_action: start after-reboot, or only keep the boot
BOOT_KEY = '_after_reboot'     # coord-restart.json's record of the boot after-reboot ran for
PROC_TIMEOUT_S = 15            # the process listing (about 1 s idle, past 4 s under load; the session start keeps 4)
DOWN_RUNS = 2                  # runs in a row a coordinator must be seen down before a start
BACKOFF_S = (600, 1800, 5400)  # after the 1st, 2nd, 3rd start in the window
START_CAP = 3                  # starts per entry in CAP_WINDOW_S
CAP_WINDOW_S = 24 * 3600
START_TIMEOUT_S = 180          # launch.py start opens a window and polls ~20 s for its pipe
STATE_FILE = 'coord-restart.json'
STOP_LOG = 'stop.log'
_STOP = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) stopped '([^']*)' .*; successor '([^']*)'")
STAMP_S = 1                    # stop.log stamps are whole seconds (pmwatch.stop_log_reader's allowance)
DETAIL_MAX = 64                # kitlib.hubclient.push field(): a header field's length
_STAMP = '%Y-%m-%d %H:%M:%S'
_FIRST = ('restarted', 'restarted-unchecked', 'gave-up', 'over-limit', 'not-signed-in')

WAKE_IDS_SHOWN = 5             # record ids a wake's reason names before "+N more"
READY_KINDS = ('restart', 'stop')   # the hand-off records the job acts on (Ready records)
READY_SLACK_S = 120            # a transcript write this long after the record is its own reply's turn
RECYCLE_CAP = 6                # recycles per entry in CAP_WINDOW_S
OWED, TOLD = 'owed', 'told'    # a ready record's `gave`: its gave-up is to be pushed, or was

# signed_in: a live login (accounts.signed_in); usage: its usage-status data or None; login_end: the
# epoch its login ends (None: not known); signin: the crossover's to-do reason or None
AccountState = collections.namedtuple('AccountState', 'signed_in usage login_end signin',
                                      defaults=(None, None))
# why a deliberate stop is started again; `then`: what the start's prompt says to do first
Wake = collections.namedtuple('Wake', 'reason ids then', defaults=('run backlog next',))
OWNER_KINDS = ('question', 'approval')    # the pending items that are an answer or a decision
# what the job reads from the hub: pending(key, entry) its owner items, settings() the store's
# settings/ documents, handoffs() the newest hand-off record per key (None: no read yet), finder()
# the host's name -> newest transcript write function, deliver(name, text) a message to a live
# session (deliverer; the memory recycle's); any None: none
HubReads = collections.namedtuple('HubReads', 'pending settings handoffs finder deliver',
                                  defaults=(None, None, None))
OUTCOME_LINES = 5              # an owner start's last output lines kept for the page


class BacklogUnread(Exception):
    """The entry's backlog store could not be read: no wake, and a note."""


class OwnerUnread(Exception):
    """The hub's pending items could not be read: no owner wake, and a note."""


class Decision(object):
    """start True: start on `account`. `word`: the event to push (None: nothing), `reason`: the
    note. `unchecked`: a start whose account had no usage file. `wake`: the Wake a start lifting a
    deliberate stop came from, else None."""

    def __init__(self, start, reason, account=None, word=None, unchecked=False, wake=None):
        self.start, self.reason, self.account = start, reason, account
        self.word, self.unchecked, self.wake = word, unchecked, wake

    def __repr__(self):
        return 'Decision(%r, %r, account=%r, word=%r)' % (self.start, self.reason, self.account, self.word)


def _hold(reason, word=None, account=None):
    return Decision(False, reason, account, word)


# they live in kitlib.launcher.lookup (the hub's running view reads them too); the crossover and
# the fill watch call them through this module
of_stem = lookup.of_stem
name_account = lookup.name_account
row_created = lookup.row_created


def last_account(entry, record):
    """The account the coordinator last ran on: the one the job last saw it running on, else the
    entry's sessions.json `account` (handoff, after-reboot and `launch.py start --session` write it;
    a session started any other way does not, hence the sighting first). None when neither is known."""
    seen = (record or {}).get('account')
    if seen not in (None, ''):
        return str(seen)
    acct = (entry or {}).get('account')
    return None if acct in (None, '') else str(acct)


def recent_starts(record, now):
    return sorted(t for t in ((record or {}).get('starts') or [])
                  if isinstance(t, (int, float)) and now - t < CAP_WINDOW_S)


def deliberate_stop(record, last_stop):
    """True when `last_stop` (the newest stop with no successor of the stem, or None) is newer than
    the last sighting in `record`, or there is no sighting: the coordinator was stopped on purpose."""
    seen = (record or {}).get('seen_at')
    return last_stop is not None and (seen is None or last_stop + STAMP_S > seen)


def shown_ids(ids, most=WAKE_IDS_SHOWN):
    """'A, B, C' for up to `most` ids, then ' +N more'."""
    ids = list(ids)
    text = ', '.join(ids[:most])
    return text + (' +%d more' % (len(ids) - most) if len(ids) > most else '')


def backlog_wake(offered, baseline):
    """A Wake when `offered` (the record ids `next --session` offers the coordinator now) holds one that
    `baseline` (those it offered when the stop was first seen) does not, else None."""
    new = sorted(set(offered) - set(baseline or ()))
    if not new:
        return None
    return Wake('its repo has new startable records: %s' % shown_ids(new), new)


def item_epoch(item):
    """The epoch seconds of a pending item's `at` (an ISO stamp), or None when absent or bad; a
    stamp with no zone is local time."""
    try:
        return datetime.datetime.fromisoformat(item.get('at') or '').timestamp()
    except (AttributeError, TypeError, ValueError):
        return None


def owner_since(record, last_stop):
    """The time an owner answer or decision must be newer than to wake the entry: the start of
    the session that stopped (`started_at` in its record, from the process's creation time), else
    the deliberate stop's time less the stop log's whole-second stamp. So an answer that came in
    while it wound down counts, and one it was already running to see does not wake it again."""
    started = (record or {}).get('started_at')
    if isinstance(started, (int, float)) and not isinstance(started, bool):
        return started
    return last_stop - STAMP_S


def owner_wake(key, items, since):
    """A Wake when `items` (the pending items for `key`: question and approval ones) holds an
    answer or a decision whose `at` is newer than `since`, else None."""
    fresh = [i for i in items if (item_epoch(i) or -math.inf) > since]
    asked = sorted(str(i.get('id')) for i in fresh if i.get('kind') == 'question')
    decided = sorted(str(i.get('id')) for i in fresh if i.get('kind') == 'approval')
    parts = []
    if asked:
        parts.append('an owner answer is pending for it: %s' % shown_ids(asked))
    if decided:
        parts.append('an approval it asked for is decided: %s' % shown_ids(decided))
    if not parts:
        return None
    return Wake('; '.join(parts), asked + decided, 'run hub pending --for %s' % key)


def wake_of(*wakes):
    """The first Wake that is not None, or None."""
    return next((w for w in wakes if w is not None), None)


def wake_prompt(wake, state=None):
    """The first message of a wake start: why, and what to do first. `state`: the entry's state
    note path when sessions.json names one (as launcher.start's default prompt names it)."""
    note = 'your state note' if not state else 'your state note (%s)' % state
    return 'Started by the hub: %s. Read %s, then %s.' % (wake.reason, note, wake.then)


def pace_hold(record, down_runs, now):
    """The hold Decision of the cheap holds that do not depend on why it is down (DOWN_RUNS,
    the start cap, the backoff), or None when they pass. RestartJob reads the backlog for a
    wake only when this is None and autostart is on."""
    if down_runs < DOWN_RUNS:
        return _hold('down %d of %d runs needed' % (down_runs, DOWN_RUNS))
    starts = recent_starts(record, now)
    if len(starts) >= START_CAP:
        return _hold('%d starts in %d h already: left for the owner' % (len(starts), CAP_WINDOW_S // 3600),
                     'gave-up')
    if starts:
        wait = BACKOFF_S[min(len(starts), len(BACKOFF_S)) - 1]
        if now - starts[-1] < wait:
            return _hold('backoff: next start at most every %d s' % wait)
    return None


def decide(key, entry, live, record, last_stop, down_runs, accounts, now, wake=None, claimed=False,
           owner_on=False):
    """The restart decision for one sessions.json entry. `claimed`: the usage crossover is moving
    it. `owner_on`: the owner switched it on in the hub's Settings, with no fill hold on its
    repo: a deliberate stop does not hold it, wake or none. `live`: the names of the launched
    sessions running now; `record`: the job's {seen_at, account, starts} for it (or None);
    `last_stop`: epoch seconds of the newest stop.log line with no successor for a session of the
    stem (or None); `down_runs`: the runs in a row, this one included, it was seen down;
    `accounts`: {account text: AccountState(signed_in, usage data or None)}; `now`: epoch seconds;
    `wake`: a Wake, which lifts the deliberate-stop hold and no other. Reads nothing itself."""
    if not isinstance(entry, dict) or not entry.get('stem'):
        return _hold('no stem')
    if not entry.get('agent'):
        return _hold('a plain session: not restarted')
    if entry.get('autostart') is False:
        return _hold('autostart off')
    stem = entry['stem']
    if any(of_stem(n, stem) for n in live):   # lookup.running_stem's test
        return _hold('running')
    if claimed:
        return _hold('the usage crossover is moving it')
    if not deliberate_stop(record, last_stop):
        wake = None                     # a crash restart: nothing to lift, no wake prompt
    elif wake is None and not owner_on:
        return _hold('stopped on purpose (stop.log, no successor): left down')
    woke = '' if wake is None else 'woken (%s): ' % wake.reason
    held = pace_hold(record, down_runs, now)
    if held is not None:
        return held
    acct = last_account(entry, record)
    when = datetime.datetime.fromtimestamp(now, datetime.timezone.utc)
    pick = A.restart_pick(accounts, when, acct, pmwatch.STALE_MINUTES, A.HEADROOM_LIMIT)
    if pick is not None:
        return Decision(True, woke + 'start on account %s: a week reset or a fresh reading under '
                        '%d%%, its week resets first' % (pick, A.HEADROOM_LIMIT), pick, 'restarted',
                        wake=wake)
    # no account whose week reset or with a fresh reading under the limit: the last account, as before
    if acct is None:
        return _hold('no last account known')
    st = accounts.get(acct)
    if st is None or not st.signed_in:
        return _hold('account %s is not signed in' % acct, 'not-signed-in', acct)
    if st.usage is not None:
        over = A.over_limit(st.usage, when, A.HEADROOM_LIMIT)
        if over:
            return _hold('account %s is at %s' % (acct, ' and '.join(over)), 'over-limit', acct)
    return Decision(True, woke + 'start on account %s' % acct, acct,
                    'restarted-unchecked' if st.usage is None else 'restarted', st.usage is None,
                    wake=wake)


def not_running(sessions, live):
    """[(key, reason)], sorted by key, of each agent entry in `sessions` (a dict whose `agent` is
    true, key not `_`-prefixed) whose name is not in `live` and no session of whose stem is:
    reason `no name`, `no stem`, `host <name>` or `unknown host '<v>'` (state.host_note: another
    host's root, which this job never starts), `started by <key>` (an extra its coordinator starts,
    never the job: state.extra_of), `autostart off` or `down` (the job decides on it), in that order of
    test. An entry with no name is never taken as running: its liveness cannot be read."""
    out = []
    for key in sorted(sessions):
        e = sessions[key]
        if key.startswith('_') or not isinstance(e, dict) or not e.get('agent'):
            continue
        name, stem = e.get('name'), e.get('stem')
        if name and (name in live or (stem and any(of_stem(n, stem) for n in live))):
            continue
        by, host = state.extra_of(e), state.host_note(e)
        out.append((key, 'no name' if not name else 'no stem' if not stem
                    else host if host else 'started by %s' % by if by
                    else 'autostart off' if e.get('autostart') is False else 'down'))
    return out


def local_epoch(text, mktime=time.mktime, localtime=time.localtime):
    """Epoch seconds of a local 'YYYY-MM-DD HH:MM:SS' stamp. In the repeated hour when daylight
    saving ends the stamp names two instants: the later is taken, so the stop can read up to an
    hour late and a sighting after it can still count as older (docs/launcher.md "Hub restart")."""
    st = time.strptime(text, _STAMP)
    fits = []
    for dst in (0, 1):
        try:
            t = mktime(tuple(st[:8]) + (dst,))
        except (OverflowError, ValueError):
            continue
        lt = localtime(t)
        if tuple(lt[:6]) == tuple(st[:6]) and lt.tm_isdst == dst:
            fits.append(t)
    return max(fits) if fits else mktime(st)


def stop_times(text, epoch=None):
    """{name: epoch seconds of its newest stop with no successor} from stop.log's text. `epoch`
    turns a local 'YYYY-MM-DD HH:MM:SS' into epoch seconds (default local_epoch)."""
    epoch = epoch or local_epoch
    out = {}
    for line in (text or '').splitlines():
        m = _STOP.match(line)
        if not m or m.group(3) not in ('-', ''):
            continue
        try:
            t = epoch(m.group(1))
        except (ValueError, OverflowError):
            continue
        out[m.group(2)] = max(t, out.get(m.group(2), t))
    return out


def stem_stop(stops, stem):
    """The newest of `stops` (stop_times) for a session of `stem`, or None."""
    hits = [t for n, t in stops.items() if of_stem(n, stem)]
    return max(hits) if hits else None


def ready_step(key, entry, live, ready, newest, crossing, quiet, owner_on, now):
    """The next step on a coordinator's own `restart` or `stop` record (Ready records), a
    _crossover_decide.Decision: START (the recycle) or STOP_OLD on a record not yet taken; then
    FINISH, STOP_OLD, CLEAR (done or given up; `word` gave-up) or HOLD (`note` None: nothing to do).
    `live`: the stem's live sessions (_crossover_decide.Live); `ready`: its record's `ready`; `newest`:
    its newest hand-off record or None; `crossing`: the usage crossover has one open for it; `quiet`:
    () -> seconds since its transcript was written (None: not found, D.UNREADABLE), itself None
    when the host has no reader; `owner_on`: the owner switched it on. Reads nothing else."""
    from kitlib.hubjobs import _crossover_decide as D    # it imports this module
    ready = ready or {}
    if 'kind' in ready:
        return _ready_taken(key, entry, live, ready, newest, now)
    if (newest or {}).get('kind') not in READY_KINDS or D.c_number(newest) <= ready.get('c', -1):
        return _ready_hold(None)
    kind = newest['kind']
    what = 'ready to %s (%s)' % (kind, newest.get('id'))
    if crossing:
        return _ready_hold('%s: the usage crossover has a crossing open, so it is the crossover\'s' % what)
    if len(live) != 1:
        return _ready_hold('%s: %d sessions of its stem running, not one' % (what, len(live)))
    at, born = item_epoch(newest), row_created({'Created': live[0].created})
    if at is None or born is None:
        return _ready_hold('%s: the record\'s or the session\'s time is unknown' % what)
    if born >= at:
        return D.Decision(D.CLEAR, '%s: older than the running session: not acted on' % what)
    if kind == 'stop' and owner_on:
        return _ready_hold('ready to stop, owner on: left running')
    if kind == 'restart' and entry.get('autostart') is False:
        return _ready_hold('%s: autostart off' % what)
    if kind == 'restart' and len(D.recent(ready.get('recycles'), now)) >= RECYCLE_CAP:
        return D.Decision(D.CLEAR, '%s: %d recycles in %d h already: left running'
                          % (what, RECYCLE_CAP, CAP_WINDOW_S // 3600), word='gave-up')
    if quiet is None:
        return _ready_hold('%s: the host has no transcript reader: left running' % what)
    q = quiet()
    if q is None or q == D.UNREADABLE:
        return _ready_hold('%s: its transcript was not found or not read, so not quiet' % what)
    if now - q > at + READY_SLACK_S:
        return D.Decision(D.CLEAR, '%s: stale, the session wrote after it: not acted on' % what,
                          word='gave-up' if kind == 'restart' else None)
    if q < D.QUIET_S:
        return _ready_hold('%s: its transcript is not quiet yet' % what)
    return D.Decision(D.START if kind == 'restart' else D.STOP_OLD, what)


def _ready_hold(note, word=None):
    from kitlib.hubjobs import _crossover_decide as D
    return D.Decision(D.HOLD, note, word=word)


def _ready_taken(key, entry, live, ready, newest, now):
    """ready_step on a record already taken: the old session matched by pid and creation time, as
    _crossover_decide._phase_step does, so a reused pid is never stopped."""
    from kitlib.hubjobs import _crossover_decide as D
    old = [l for l in live if (l.pid, l.created) == (ready.get('pid'), ready.get('created'))]
    if ready['kind'] == 'stop':
        if not old:
            return D.Decision(D.CLEAR, 'ready to stop: %s stopped' % ready.get('old'))
        return _stop_given_up(D._stop_or_wait(key, ready, now, D.STOP_OLD, 'ready to stop: stop %s'
                                              % ready.get('old')))
    new = ready.get('new')
    up = [l for l in live if l.name == new]
    if not old:
        return D.Decision(D.CLEAR, 'recycled: its old session has gone' if up else 'both sessions have gone')
    waited = now - ready.get('start_at', now) >= D.START_WAIT_S
    if not up:
        if waited:
            return D.Decision(D.CLEAR, 'no successor %s in %d s: the old session stays' % (new, D.START_WAIT_S),
                              word='gave-up')
        return _ready_hold('waiting for its successor %s' % new)
    if entry.get('name') != new:
        return D.Decision(D.FINISH, 'its successor %s is up, sessions.json not moved' % new)
    born = row_created({'Created': up[0].created})
    if D.c_number(newest) > ready['c'] and born is not None and (item_epoch(newest) or -math.inf) > born:
        return _stop_given_up(D._stop_or_wait(key, ready, now, D.STOP_OLD, 'its successor %s checked in' % new))
    if now - ready.get('start_at', now) >= D.WAIT_CHECKIN_S:     # the crossover's wait for a check-in
        return _ready_hold('no check-in from %s in %d min: the old session stays' % (new, D.WAIT_CHECKIN_S // 60),
                           'gave-up')
    return _ready_hold('waiting for the check-in of %s' % new)


def _stop_given_up(d):
    """_crossover_decide._stop_or_wait's Decision with its give-up said as this job says it."""
    from kitlib.hubjobs import _crossover_decide as D
    if d.action == D.CLEAR:
        return D.Decision(D.CLEAR, 'its stop was refused %d times: left running' % D.STOP_TRIES, word='gave-up')
    return d


def count_stop(c, now):
    """A stop counted in `c`, with its backoff set, before the child: a refusal waits it out
    (_crossover_decide._stop_or_wait reads both)."""
    tries = int(c.get('stop_tries') or 0) + 1
    c.update(stop_tries=tries, stop_retry_at=now + BACKOFF_S[min(tries, len(BACKOFF_S)) - 1])


def transcript_ages(finder, names, now):
    """{name: seconds since its transcript was written} of these sessions, read by name through
    `finder` (the host's newest_finder()): _crossover_decide.UNREADABLE for one that could not be
    read, none for one with no transcript found."""
    from kitlib.hubjobs import _crossover_decide as D
    out = {}
    for name in sorted(names):
        try:
            t = finder(name)
        except OSError:
            out[name] = D.UNREADABLE
            continue
        if t is not None:
            out[name] = now - t
    return out


def deliverer(sources):
    """deliver(name, text) -> True when the hub's push wrote the message to the live session `name`
    or may have (WRITTEN, UNCERTAIN), False otherwise and while the hub has no push worker:
    sources.push is read at each call, since the hub sets it after the jobs are made."""
    from kitlib.hubclient import push

    def deliver(name, text):
        if sources.push is None:
            return False
        return sources.push.deliver(name, text).state in (push.WRITTEN, push.UNCERTAIN)
    return deliver


def finish_move(settings, key, target, new):
    """The sessions.json (and coordinators.json) move a hand-off that started `new` on account
    `target` left undone, on both read again here: record_move writes each whole. False when the
    entry is gone."""
    from kitlib.launcher import handoff
    sessions = state.read_sessions(settings)
    entry = dict(state.entries(sessions)).get(key)
    if entry is None:
        return False
    handoff.record_move(settings, sessions, state.read_coordinators(settings) or None, key, entry, target, new)
    return True


def boot_action(record, uptime_s, now):
    """What the boot one-shot does on this run, once per boot. `record` is the kept {boot_at} (or
    None), `uptime_s` seconds since boot (inf when unknown). None when the uptime is unknown or the
    kept boot is within boot_slack(uptime_s) of this one (now - uptime_s); RUN when a different boot is kept,
    at any uptime, or none is and the machine has been up less than BOOT_S; MARK (keep this boot,
    do not run) when none is kept and it has been up longer. Reads nothing itself."""
    if not isinstance(uptime_s, (int, float)) or not math.isfinite(uptime_s):
        return None
    done = (record or {}).get('boot_at')
    if isinstance(done, (int, float)) and not isinstance(done, bool):
        return None if abs(done - (now - uptime_s)) <= boot_slack(uptime_s) else RUN
    return RUN if uptime_s < BOOT_S else MARK


def boot_slack(uptime_s):
    """How far two boot times may be apart and still be one boot: BOOT_SAME_S, or BOOT_DRIFT of
    the uptime when that is more (a long uptime gathers clock drift). A real reboot differs by the
    whole of the boot before it, far past either."""
    return max(BOOT_SAME_S, uptime_s * BOOT_DRIFT)


def list_processes():
    """The jobs' default process listing: kitlib.proc.listing.list_processes with PROC_TIMEOUT_S."""
    return listing.list_processes(timeout=PROC_TIMEOUT_S)


def skip_timed_out(e):
    """The Skip for a listing that timed out `e`: this run decides nothing and counts no failure;
    the next run lists again."""
    return jobs.Skip('process listing timed out (%s s): skipped, tried again next run' % (e.timeout,))


def uptime_s():
    """Seconds since boot (kitlib.launcher.host.Host.uptime_minutes), inf when unknown."""
    from kitlib.launcher import host
    return host.Host().uptime_minutes() * 60.0


def after_reboot_argv(kit):
    return [sys.executable, os.path.join(kit, 'tools', 'launch.py'), 'after-reboot']


def _win():
    return platform.NAME == 'windows'


def spawn_detached(argv, cwd):
    """Start one windowless child and do not wait: after-reboot waits 60 s and opens a window per
    session, longer than a run should take. Its outcome is in after-reboot.log."""
    return spawn.popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, env=dict(os.environ, PYTHONIOENCODING='utf-8'),
                       # console=False: the child must not share or inherit the parent's console
                       creationflags=job.no_window_flags(0, console=False), start_new_session=not _win())


def start_argv(kit, key, account, prompt=None):
    argv = [sys.executable, os.path.join(kit, 'tools', 'launch.py'), 'start', '--session', key,
            '--account', str(account)]
    return argv + (['--prompt', prompt] if prompt else [])


def wake_sessions(key, entry):
    """The backlog `--session` values whose offer is the coordinator's: its sessions.json key, and
    None (records with no `session:`) too when the key is its repo's name (the repo's main
    coordinator, as kitlib.launcher.handoff tells one)."""
    return [key] + ([None] if key == (entry or {}).get('repo') else [])


def store_root(settings, repo):
    """The checkout whose configured backlog store holds `repo`'s records: the repo's folder in
    launcher.repos when its .kit.json names a "backlog".store, else its PM data worktree when that
    names one (store_live.pm_data_live_store), else the repo's folder (the implicit store).
    BacklogUnread when the repo is not in launcher.repos, its .kit.json cannot be read, or its PM
    data worktree cannot be found or read: a store that may be the wrong one is never read."""
    from kitlib import config as kconfig
    from kitlib.backlog import store_live
    try:
        root = settings.repo_path(repo)
    except LaunchError:
        raise BacklogUnread('repo %r is not in launcher.repos' % (repo,))
    try:
        cfg = kconfig.load(root)
    except (kconfig.ConfigError, OSError) as exc:
        raise BacklogUnread('its .kit.json cannot be read (%s)' % type(exc).__name__)
    try:                                # its expected failures come back as `why`; anything else
        path, why = store_live.live_store_root(root, cfg)       # is a bug and fails the run
    except (kconfig.ConfigError, OSError) as exc:
        raise BacklogUnread('its PM data worktree cannot be found (%s)' % type(exc).__name__)
    if why:
        raise BacklogUnread('its PM data worktree cannot be found or read')
    return path


def session_liveness(sessions, live):
    """The offer's session liveness (kitlib.backlog.offer.SessionLiveness) from one run's own reads:
    `sessions` the sessions.json it read, `live` the names of the session processes it listed. A
    fresh one per run: it keeps what it read."""
    from kitlib.backlog import offer as omod
    stems = {k: e.get('stem') for k, e in state.entries(sessions or {})}
    names = list(live)
    return omod.SessionLiveness(sessions=lambda: stems, names=lambda: names)


def read_offer(settings, key, entry, with_cap=False, session_live=None):
    """(ids, holding, cap) for the coordinator of sessions.json entry `key`: the record ids
    `backlog.py next --session <key>` offers it (every session of wake_sessions, the store of
    store_root), in offer order, each once: offered as `next` asks, up to `.kit.json`
    backlog.cap of the repo's main checkout (opener.repo_cap) and narrowing on, so a record held
    only by a live pull's protected set is offered (with the Split `pull` writes); the store's
    live pulls (offer.in_flight_split's holding); and, with `with_cap`, that cap, else None. No
    fetch: the hub's own backlog fetch keeps the local store fresh. `session_live` (an
    offer.SessionLiveness, session_liveness) judges whether another session's record reserves its
    scope; None: it always does. With it, the same offer `next` prints (plan_narrow.offer_for: live
    pulls, unmet `requires:`, the fold-in guard, session liveness). BacklogUnread when
    the store or the cap cannot be read (a backlog Refusal, a ConfigError, a PartitionError, an
    OSError). A LaunchError is not caught here: store_root already makes a repo missing from
    launcher.repos BacklogUnread, so any other is a fault of the run. coord-restart's wake
    (offered_ids) and the fill watch (kitlib.hubjobs.fill_watch) both read it."""
    from kitlib.backlog import opener, plan_narrow
    from kitlib.backlog import offer as omod
    from kitlib.backlog.errors import Refusal
    from kitlib.config import ConfigError
    repo = (entry or {}).get('repo')
    root = store_root(settings, repo)
    ids, snap, holding = [], None, None
    try:
        cap = opener.repo_cap(settings.repo_path(repo))
        for session in wake_sessions(key, entry):
            ctx = opener.open_store(root, fetch=False, session=session, probes=opener.NO_PROBES)
            ctx.session_live = session_live
            if snap is None:            # one read of the store and its live pulls for both offers
                snap = ctx.store.load()
                holding, _dead, _why = omod.in_flight_split(snap, ctx.root, ctx.remote)
            offers, _passed, _holding, _own = plan_narrow.offer_for(snap, ctx, cap=cap,
                                                                    holding=holding, narrow=True)
            ids.extend(o.rec.id for o in offers if o.rec.id not in ids)
    except (Refusal, ConfigError, omod.PartitionError, OSError) as exc:
        raise BacklogUnread('the store could not be read (%s)' % type(exc).__name__)
    return ids, list(holding or ()), cap if with_cap else None


def offered_ids(settings, key, entry, session_live=None):
    """The set of record ids read_offer gives the coordinator of sessions.json entry `key`, with
    `session_live` as read_offer's. BacklogUnread when it cannot be read."""
    return set(read_offer(settings, key, entry, session_live=session_live)[0])


def owner_items(pending, key):
    """The pending items of hub session key `key` that are an owner answer or a decided approval
    (`pending`: Sources.pending, kitlib.hubsite.api Api.pending: read only, nothing marked handed
    or seen). OwnerUnread when the hub gives no such read or its store cannot be read."""
    from kitlib.hubsite.store import HubError
    if pending is None:
        raise OwnerUnread('the hub gives the job no pending read')
    try:
        items = pending(key)
    except HubError as e:
        raise OwnerUnread('the hub store could not be read (%s)' % e.code)
    return [i for i in items if i.get('kind') in OWNER_KINDS and i.get('from') == key]


def run_child(argv, cwd):
    """(exit code, output lines) of one windowless child, waited for up to START_TIMEOUT_S
    (subprocess.TimeoutExpired past it)."""
    r = spawn.run(argv, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                  # console=False: the child must not share or inherit the parent's console
                  env=dict(os.environ, PYTHONIOENCODING='utf-8'), creationflags=job.no_window_flags(0, console=False),
                  timeout=START_TIMEOUT_S)
    return r.returncode, ((r.stdout or b'') + (r.stderr or b'')).decode('utf-8', 'replace').splitlines()


class StartFailed(Exception):
    """A launch.py child (start, or a ready record's handoff or stop) that exited non-zero or did
    not end in time."""


def make(sources):
    from kitlib.launcher import settings as lsettings
    home = getattr(sources, 'home', None)
    s = lsettings.load(home)
    try:
        s.state_dir()
    except LaunchError:
        return None                     # no launcher state on this machine: nothing to restart
    from kitlib.hubjobs import session_watch
    try:
        finder = getattr(session_watch.host_module(), 'newest_finder', None)
    except (ImportError, AttributeError, OSError, ValueError):     # registry.RegistryError
        finder = None

    def handoffs():
        read = getattr(sources, 'handoffs', None)
        return None if read is None else read()

    # sources.pending, .settings and .handoffs are read at each run: the hub sets them once its Api is built
    job = RestartJob(s, hub=HubReads(
        lambda key, entry: owner_items(getattr(sources, 'pending', None), key),
        lambda: (getattr(sources, 'settings', None) or dict)(), handoffs, finder, deliverer(sources)))
    job.load = lambda: lsettings.load(home)

    def coord_start(key, account):
        """Queue an owner start and run the job now (Owner starts)."""
        job.request(key, account)
        run = getattr(sources, 'run_job', None)
        if run is not None:
            threading.Thread(target=_run_quiet, args=(run,), name='hub-coord-start', daemon=True).start()

    sources.coord_start = coord_start
    sources.coord_starts = job.asked_view
    return jobs.Job(NAME, EVERY_S, job, first_s=FIRST_S)


def _run_quiet(run):
    try:
        run(NAME)
    except Exception:           # noqa: BLE001 - a thread's raise would reach no one; run_now counts
        pass                    # a run's own raise as the job's failure


class RestartJob(object):
    """run(ctx) is the job. The parts a test replaces: `procs()` the process rows (default
    list_processes; a timed-out listing is a Skip), `child(argv, cwd)` -> (exit code, lines) (default
    run_child), `clock` epoch seconds, `kit` the kit checkout whose tools/launch.py runs,
    `uptime()` seconds since boot (default uptime_s), `detached(argv, cwd)` the after-reboot
    start (default spawn_detached), `backlog(key, entry)` the ids the coordinator is offered
    (default offered_ids with the run's session_liveness; BacklogUnread when unread), `hub` a
    HubReads: `pending(key, entry)` the entry's pending owner answers and decided approvals (OwnerUnread when unread), `settings()` the store's
    settings/ documents (the owner's coordinator switches), `handoffs()` the newest hand-off
    records and `finder()` the host's transcript reader (Ready records), `deliver(name, text)` the
    memory recycle's message; default HubReads(None, None), no pending item, no switch, no ready
    pass and no memory recycle; make gives the hub's. `load()`, when set (make sets it), gives
    the launcher Settings afresh at the start of each run, so a repository added to
    launcher.repos after the hub started is read on the next run; None keeps `settings`."""

    load = None

    def __init__(self, settings, procs=None, child=None, clock=None, kit=None, uptime=None, detached=None,
                 backlog=None, hub=None):
        self.settings = settings
        self.hub = hub or HubReads(None, None)
        self.pending = self.hub.pending or (lambda key, entry: [])
        self._session_live = None       # this run's session liveness (_run), for the wake
        self._listed = []               # this run's process rows (_run), for the ready pass's work check
        self.backlog = backlog or (lambda key, entry: offered_ids(
            self.settings, key, entry, session_live=self._session_live))
        self.procs = procs or list_processes
        self.child = child or run_child
        self.clock = clock or time.time
        self.kit = kit or kitroot.root()
        self.uptime = uptime or uptime_s
        self.detached = detached or spawn_detached
        self._boot_checked = False      # this hub process has asked once whether after-reboot is due
        self._down = {}                 # key: runs in a row seen down
        self._told = {}                 # key: the word pushed while it has been down
        self._fails = 0                 # failures in a row, the framework's count (Skips keep it)
        self._carry = []                # a start's push kept for the next run (_run)
        self._ask_lock = threading.Lock()
        self._asked = {}                # key: (account text, asked at): owner starts queued
        self._outcome = {}              # key: the last owner start's {account, at, code, lines}

    def request(self, key, account):
        """Queue the owner's start of entry `key` on `account` (text: a number or `auto`); the
        newest per key wins. The caller has checked both (kitlib.hubsite.apicoords)."""
        with self._ask_lock:
            self._asked[key] = (str(account), self.clock())

    def asked_view(self):
        """{queued: [key, ...], last: {key: {account, at, code, lines}}}: a copy, for the page."""
        with self._ask_lock:
            return {'queued': sorted(self._asked), 'last': {k: dict(v) for k, v in self._outcome.items()}}

    def _take_asked(self):
        """(key, account) of the oldest queued owner start, removed from the queue, or None."""
        with self._ask_lock:
            if not self._asked:
                return None
            key = min(self._asked, key=lambda k: (self._asked[k][1], k))
            return key, self._asked.pop(key)[0]

    def _owner_start(self, records, now, notes):
        """Run one queued owner start (Owner starts): the key started, or None when none was
        queued. Its record is written only when the child exits 0."""
        got = self._take_asked()
        if got is None:
            return None
        key, account = got
        try:
            code, lines = self.child(start_argv(self.kit, key, account), self.kit)
        except subprocess.TimeoutExpired:
            code, lines = None, ['did not end in %d s' % START_TIMEOUT_S]
        except OSError as e:
            code, lines = None, ['could not start: %s' % e]
        lines = list(lines or [])[-OUTCOME_LINES:]
        with self._ask_lock:
            self._outcome[key] = {'account': account, 'at': now, 'code': code, 'lines': lines}
        if code == 0:
            rec = records.setdefault(key, {})
            rec['started_at'] = now     # the new session: a sighting replaces it with its Created
            rec.pop('held', None)
            self._write_records(records)
            self._down.pop(key, None)
            self._told.pop(key, None)
            notes.append('%s: started by the owner on account %s' % (key, account))
        else:
            notes.append('%s: the owner\'s start on account %s failed (exit %s): %s'
                         % (key, account, code, (lines or ['no output'])[-1]))
        return key

    def __call__(self, ctx):
        try:
            result = self._run(ctx)
        except Exception:
            self._fails += 1
            raise
        if not isinstance(result, jobs.Skip):
            self._fails = 0
        return result

    def _run(self, ctx):
        if self.load is not None:
            self.settings = self.load()     # once per run: launcher.repos as it is now
        now = self.clock()
        try:
            records = self._read_records()
        except LaunchError:
            self._after_reboot(None, now)   # a bad state file: no boot kept, nothing written
            raise
        booted = self._after_reboot(records, now)     # first: a bad sessions.json must not stop it
        from kitlib.hubjobs import usage_crossover      # it imports this module
        claimed = usage_crossover.claims(self.settings, now)
        sessions = state.read_sessions(self.settings)
        docs = self.hub.settings() if self.hub.settings else {}     # read once per run
        toggles = ownersettings.toggles_from_docs(docs)
        sessions = ownersettings.apply(sessions, toggles)
        try:
            listed = self.procs()
        except subprocess.TimeoutExpired as e:     # not a failure: no push, the next run lists again
            skip = skip_timed_out(e)
            return jobs.Skip('; '.join(x for x in (booted, skip.note) if x))
        self._listed = listed
        rows = lookup.launched(listed)
        live = {lookup.rc_name(p.get('CommandLine')) for p in rows}
        live.discard(None)
        self._session_live = session_liveness(sessions, live)
        created = {}
        for p in rows:
            n, t = lookup.rc_name(p.get('CommandLine')), row_created(p)
            if t is not None:
                created[n] = t if n not in created else min(created[n], t)
        changed = self._note_sightings(sessions, live, records, now, created)
        fresh_on = set()            # switched on in a switch version this job had not seen
        for key, on in sorted(toggles.items()):
            # .get: a document whose key field differs from its id (one written by hand or synced) has none
            version = (docs.get(ownersettings.doc_id(ownersettings.COORDINATOR, key)) or {}).get('version')
            if version != records.get(key, {}).get('toggle_seen'):
                records.setdefault(key, {})['toggle_seen'] = version
                changed = True
                if on:
                    fresh_on.add(key)
        down = {k: e for k, e in lookup.down_entries(sessions, live)
                if not k.startswith('_') and e.get('agent') and e.get('stem')}
        for key in list(self._down):
            if key not in down:
                self._down.pop(key, None)
                self._told.pop(key, None)
        stops = accts = None
        notes, started, owed = ([booted] if booted else []), None, []
        asked = self._owner_start(records, now, notes)   # an owner start is this run's one start
        owner_on = self._owner_on([k for k in down if toggles.get(k)       # the ones the loop may start
                                   and not any(of_stem(n, down[k]['stem']) for n in live)], down, now, notes)
        for key in sorted(down):
            entry = down[key]
            if any(of_stem(n, entry['stem']) for n in live):    # another session of the stem runs
                self._down.pop(key, None)
                self._told.pop(key, None)
                continue
            if key == asked:            # the owner's start this run: no down count, nothing decided
                continue
            self._down[key] = self._down.get(key, 0) + 1
            if key in fresh_on:     # just switched on: the next run is this one (docs/launcher.md)
                self._down[key] = max(self._down[key], DOWN_RUNS)
            if started is not None or asked is not None:
                notes.append('%s: down; decided on the next run (one start per run)' % key)
                continue
            if stops is None:
                stops, accts = self._read_stops(), self._accounts()
            last_stop = stem_stop(stops, entry['stem'])
            wake = None
            if (key not in owner_on and entry.get('autostart') is not False
                    and deliberate_stop(records.get(key), last_stop)
                    and pace_hold(records.get(key), self._down[key], now) is None):
                wake, note, moved = self._wake(key, entry, records, last_stop)
                changed = changed or moved
                if note:
                    notes.append(note)
            d = decide(key, entry, live, records.get(key), last_stop, self._down[key], accts, now,
                       wake=wake, claimed=key in claimed, owner_on=key in owner_on)
            if not d.start:
                notes.append('%s: %s' % (key, d.reason))
                if d.word and self._told.get(key) != d.word:
                    owed.append((key, d))
                continue
            if ctx.stop.is_set():
                notes.append('%s: start left for the next run (the hub is closing)' % key)
                continue
            started = (key, d, entry)
        acted = False
        if started is None and asked is None:
            acted, moved = self._ready_pass(ctx, sessions, rows, records, toggles,
                                            usage_crossover.open_crossings(self.settings), now, notes)
            changed = changed or moved
        if started is None and asked is None and not acted and not ctx.stop.is_set():
            from kitlib.hubjobs import _memory_recycle as M     # it imports this module
            acted = M.memory_pass(self.settings, self.hub, self._write_records, sessions, listed, records,
                                  now, notes)
        idle = not_running(sessions, live)
        left = ['%s (%s)' % kr for kr in idle if kr[1] != 'down']
        if left:
            notes.append('left down: ' + ', '.join(left))
        if started is not None:
            key, d, entry = started
            rec = records.setdefault(key, {})
            rec['starts'] = recent_starts(rec, now) + [now]
            rec['started_at'] = now     # the new session starts now; a sighting replaces it with its Created
            self._write_records(records)    # before the start: a crash mid-start still counts
            changed = False
            self._start(key, d, entry)
            notes.insert(0, '%s: started on account %s%s' % (
                key, d.account, '' if d.wake is None else ' (woken: %s)' % d.wake.reason))
            if self._fails >= jobs.FAIL_PUSH:
                # the framework pushes `recovered` after this run, which would replace this push
                self._carry.append((key, d))
                owed = []
            else:
                owed.insert(0, (key, d))
        elif self._carry:
            owed = self._carry + owed
            self._carry = []
        gave = [(k, r['ready']) for k, r in sorted(records.items())
                if isinstance(r.get('ready'), dict) and r['ready'].get('gave') == OWED]
        owed += [(k, _hold(None, 'gave-up', g.get('account'))) for k, g in gave if k not in dict(owed)]
        told = self._tell(ctx, owed)
        for k, g in gave:
            if k in told:
                g['gave'] = TOLD
                changed = True
        if started is None and asked is None and not acted:
            asked = self._owner_start(records, now, notes)    # asked while this run was going
        if changed:
            self._write_records(records)
        if started is None and asked is None and not booted and not acted:
            # every idle entry is in notes: a `down` one through the loop, the rest left down
            return jobs.Skip('; '.join(notes) or 'every coordinator is running')
        return '; '.join(notes)

    def _after_reboot(self, records, now):
        """The boot one-shot, by boot_action: start `launch.py after-reboot` (RUN), then keep the
        boot in `records` and write them; MARK only keeps it. A child that cannot start is a job
        failure, tried again on the next run. `records` None is a state file that could not be
        read: no boot is kept and nothing is written. Asked until it is settled on this hub
        process's first run: a later run would only see the same boot. The note, or None."""
        if self._boot_checked:
            return None
        up = self.uptime()
        action = boot_action((records or {}).get(BOOT_KEY), up, now)
        if action == RUN:
            argv = after_reboot_argv(self.kit)
            try:
                self._boot_child = self.detached(argv, self.kit)
            except OSError as e:
                raise StartFailed('launch.py after-reboot could not start: %s' % e)
        self._boot_checked = True
        if action is None:
            return None
        if records is not None:
            records[BOOT_KEY] = {'boot_at': now - up}
            self._write_records(records)
        if action == MARK:
            return None
        return 'after a boot: launch.py after-reboot started (plain sessions; after-reboot.log)'

    def _owner_on(self, on_down, down, now, notes):
        """The keys of `on_down` (switched on in the hub's Settings and down) with no fill hold
        on their repo (kitlib.hubjobs.fill_watch), the hold file read once and only when there
        is one; such a key needs no wake after a deliberate stop. A hold file that cannot be read
        gives none, with a note per key: the wake rule is kept (fails closed)."""
        if not on_down:
            return set()
        from kitlib.hubjobs import fill_watch      # it imports this module
        try:
            holds = fill_watch.read_hold(state.path(self.settings, fill_watch.HOLD_FILE))
        except fill_watch.StandDownUnread:
            notes.extend('%s: owner on, %s unreadable: wake rule kept' % (k, fill_watch.HOLD_FILE)
                         for k in sorted(on_down))
            return set()
        return {k for k in on_down if fill_watch.hold_reason(holds, down[k].get('repo'), now) is None}

    def _wake(self, key, entry, records, last_stop):
        """(Wake or None, note or None, records changed) for an entry held on the deliberate stop
        `last_stop` whose autostart and pace_hold pass (a held entry reads nothing). The first
        such run after that stop keeps the offer as its baseline and wakes nothing; a later run
        wakes on an id outside it (backlog_wake). A store that cannot be read is a note, never a
        failure, and leaves the baseline as it was. An owner answer or decided approval comes
        first: the cheaper read, and it needs no baseline (owner_wake)."""
        unread = []
        try:
            items = self.pending(key, entry)
        except OwnerUnread as e:
            items = []
            unread.append('%s: owner answers not read, so not woken for them: %s' % (key, e))
        owner = owner_wake(key, items, owner_since(records.get(key), last_stop))
        if owner is not None:
            return owner, None, False
        try:
            offered = self.backlog(key, entry)
        except BacklogUnread as e:
            unread.append('%s: backlog not read, so not woken: %s' % (key, e))
            return None, '; '.join(unread), False
        rec = records.setdefault(key, {})
        held = rec.get('held')
        note = '; '.join(unread) or None
        if not isinstance(held, dict) or held.get('stop_at') != last_stop:
            rec['held'] = {'stop_at': last_stop, 'ids': sorted(offered)}
            return None, note, True
        return wake_of(backlog_wake(offered, held.get('ids'))), note, False

    def _start(self, key, d, entry):
        prompt = wake_prompt(d.wake, entry.get('state')) if d.wake else None
        self._child_run(start_argv(self.kit, key, d.account, prompt),
                        'launch.py start --session %s --account %s' % (key, d.account))

    def _child_run(self, argv, what):
        """Run one launch.py child; StartFailed, naming it `what`, when it cannot start, exits
        non-zero or does not end in START_TIMEOUT_S."""
        try:
            code, lines = self.child(argv, self.kit)
        except subprocess.TimeoutExpired:
            raise StartFailed('%s did not end in %d s' % (what, START_TIMEOUT_S))
        except OSError as e:
            raise StartFailed('%s could not start: %s' % (what, e))
        if code != 0:
            raise StartFailed('%s exited %s: %s' % (what, code, (lines or ['no output'])[-1]))

    def _ready_pass(self, ctx, sessions, rows, records, toggles, crossings, now, notes):
        """(acted, records changed): ready_step for each coordinator entry with a live session of
        its stem or a record taken, and its step done (acted: a child or a sessions.json move); at
        most one child (a recycle or a stop).
        Nothing without a hand-off read (HubReads.handoffs). A gave-up is kept as OWED in the record."""
        if self.hub.handoffs is None:
            return False, False
        from kitlib.hubjobs import _crossover_decide as D      # it imports this module
        newest = self.hub.handoffs()
        if newest is None:
            notes.append('ready records not read: the hub gives no hand-off read yet')
            return False, False
        lives = [D.Live(n, p.get('ProcessId'), p.get('Created'))
                 for n, p in ((lookup.rc_name(p.get('CommandLine')), p) for p in rows) if n]
        find = self.hub.finder() if self.hub.finder else None
        acted = child = changed = False
        for key, entry in state.entries(sessions):
            if not entry.get('agent') or not entry.get('stem'):
                continue
            rec = records.get(key) or {}
            ready = rec.get('ready') if isinstance(rec.get('ready'), dict) else {}
            live = [l for l in lives if of_stem(l.name, entry['stem'])]
            if not live and 'kind' not in ready:
                continue
            name = live[0].name if live else None
            quiet = None if find is None else (lambda name=name: transcript_ages(find, [name], now).get(name))
            d = ready_step(key, entry, live, ready, newest.get(key), key in crossings, quiet,
                           toggles.get(key) is True, now)
            if d.note:
                notes.append('%s: %s' % (key, d.note))
            if d.action == D.HOLD:
                if d.word and 'kind' in ready and not ready.get('gave'):
                    ready['gave'] = OWED
                    changed = True
            elif d.action == D.CLEAR:
                taken = 'kind' in ready
                mark = {'c': ready['c'] if taken else D.c_number(newest.get(key)),
                        'recycles': D.recent(ready.get('recycles'), now),
                        'account': ready.get('account') or (name_account(name) if name else None)}
                # owed until pushed; once per claim: a taken record whose gave-up was told owes no second
                if ready.get('gave') == OWED or (d.word and not (taken and ready.get('gave') == TOLD)):
                    mark['gave'] = OWED
                records.setdefault(key, {})['ready'] = mark
                changed = True
            elif d.action == D.FINISH:
                if finish_move(self.settings, key, ready['account'], ready['new']):
                    notes.append('%s: sessions.json moved to %s' % (key, ready['new']))
                    acted = True
            elif child or ctx.stop.is_set():
                notes.append('%s: left for the next run (%s)' % (
                    key, 'one child per run' if child else 'the hub is closing'))
            elif d.action == D.START and self._working(rec, live[0], newest.get(key)):
                notes.append('%s: a work process runs in the session the hub asked: decided on the next run' % key)
            elif 'kind' in ready:
                count_stop(ready, now)
                self._write_records(records)        # before the child: a refusal waits out its backoff
                acted = child = True
                self._ready_child(D.STOP_OLD, key, ready)
            else:
                taken = self._take(key, entry, live[0], newest.get(key), ready, now)
                if taken is None:
                    notes.append('%s: changed before it was taken: decided on the next run' % key)
                    continue
                records.setdefault(key, {})['ready'] = taken
                self._write_records(records)        # the claim, before the child
                acted = child = True
                self._ready_child(d.action, key, taken)
        return acted, changed

    def _working(self, rec, live, record):
        """True when `record` is a `restart` the memory recycle asked `live` for and a work process
        runs in its tree (Memory recycle)."""
        from kitlib.hubjobs import _memory_recycle as M     # it imports this module
        return M.hub_asked(rec.get('memory'), live, record) and bool(M.work_rows(self._listed, live))

    def _take(self, key, entry, old, record, ready, now):
        """The ready record taken: the crossings and the hand-off record read again first, so a
        crossing opened or a newer record since the run began takes nothing (None). A stop is
        counted here, before its child."""
        from kitlib.hubjobs import _crossover_decide as D
        from kitlib.hubjobs import usage_crossover      # it imports this module
        from kitlib.launcher import handoff
        again = (self.hub.handoffs() or {}).get(key)
        if key in usage_crossover.open_crossings(self.settings) or D.c_number(again) != D.c_number(record):
            return None
        acct = str(entry.get('account'))       # what `handoff --recycle` keeps
        taken = {'c': D.c_number(record), 'kind': record['kind'], 'at': record.get('at'), 'old': old.name,
                 'pid': old.pid, 'created': old.created, 'account': acct, 'state_path': record.get('state_path'),
                 'recycles': D.recent(ready.get('recycles'), now)}
        if record['kind'] == 'restart':
            taken.update(new=handoff.successor_name(entry, acct, True), start_at=now)
            taken['recycles'].append(now)
        else:
            count_stop(taken, now)
        return taken

    def _ready_child(self, action, key, ready):
        """The recycle (`launch.py handoff --recycle`) or the old session's stop (with its
        successor after a recycle), as one child."""
        from kitlib.hubjobs import _crossover_decide as D
        from kitlib.hubjobs import usage_crossover
        if action == D.START:
            path = ready.get('state_path')
            argv = usage_crossover.launch_argv(self.kit, 'handoff', '--session', key, '--recycle',
                                               *(['--state', path] if path else []))
            self._child_run(argv, 'launch.py handoff --session %s --recycle' % key)
            return
        self._child_run(usage_crossover.stop_argv(self.kit, ready['old'], ready['pid'], ready.get('new')),
                        'launch.py stop --name %s' % ready['old'])

    def _tell(self, ctx, owed):
        """Push one event for this run's `owed` [(key, Decision)]: the first word by _FIRST,
        detail every key of that word that fits. Only those are told, the keys returned (marked in
        _told while down): the hub keeps one owed push per job, so a second event would replace the first."""
        if not owed:
            return []
        word = min((d.word for _, d in owed), key=lambda w: _FIRST.index(w) if w in _FIRST else len(_FIRST))
        detail, told = None, []
        for key, d in owed:
            if d.word != word:
                continue
            item = key if d.account is None else '%s:a%s' % (key, d.account)
            if detail is not None and len(detail) + 1 + len(item) > DETAIL_MAX:
                continue
            detail = item if detail is None else detail + '.' + item
            told.append(key)
            if key in self._down:       # a running key's (a ready record's) is kept in its record
                self._told[key] = word
        ctx.event(word, detail)
        return told

    def _note_sightings(self, sessions, live, records, now, created=None):
        """Record seen_at, the account and started_at (the earliest creation time of the stem's
        live processes, `created` {name: epoch}, and the stored value: the minimum, reset only by a start) for every
        coordinator entry with a live session of its stem; True when anything changed."""
        changed = False
        for key, entry in state.entries(sessions):
            stem = entry.get('stem')
            if not stem or not entry.get('agent'):
                continue
            mine = sorted(n for n in live if of_stem(n, stem))
            if not mine:
                continue
            rec = records.setdefault(key, {})
            rec['seen_at'] = now
            starts = [t for t in ((created or {}).get(n) for n in mine) if t is not None]
            old = rec.get('started_at')
            if isinstance(old, (int, float)) and not isinstance(old, bool):
                starts.append(old)      # an earlier session of the stem exiting must not move it forward
            if starts:
                rec['started_at'] = min(starts)
            rec.pop('held', None)       # running again: the stop it was held on is over
            acct = name_account(mine[-1])
            if acct is not None:
                rec['account'] = acct
            changed = True
        return changed

    def _accounts(self):
        out = {}
        for n in self.settings.account_numbers():
            _, data = A.newest_usage(self.settings, n, by='updated')   # the reading whose age is judged
            out[str(n)] = AccountState(A.account_signed_in(self.settings, n), data)
        return out

    def _path(self, name):
        return state.path(self.settings, name)

    def _read_records(self):
        """The state file's records; a missing file is none, a bad one a failure (LaunchError):
        reading it as empty would drop the cap."""
        data = state.read_json(self._path(STATE_FILE))
        return {k: v for k, v in (data or {}).items() if isinstance(v, dict)}

    def _write_records(self, records):
        state.write_json(self._path(STATE_FILE), records)

    def _read_stops(self):
        try:
            with open(self._path(STOP_LOG), encoding='utf-8', errors='replace') as f:
                return stop_times(f.read())
        except FileNotFoundError:
            return {}
