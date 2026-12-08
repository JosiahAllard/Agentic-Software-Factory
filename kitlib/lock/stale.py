"""Stale runs: the lock asks a held run to stop once the sessions that booked it are gone and it
has held far past its guide, so a hung command whose agent has ended does not keep its slots
until the owner notices (docs/lock-api.md "Stale runs").

A run is stale when all of these hold (reason):
  - its record is held (not waiting, background or releasing) and its wrapper is live (a dead
    wrapper is Store.live_runs' to reap);
  - it names the agent hosts it was booked under (`hosts`, store.booking_hosts) and every one of
    them is surely gone (store.hosts_gone): none live, none that cannot be told;
  - it has held for longer than max(stale_scale x guide, guide + stale_min_s), the guide being
    the larger of its `expect_s` and its kind's `warn_s`;
  - it is not detached, unless INCLUDE_DETACHED;
  - its `role` is not "owner".
A record with no `hosts` (the owner's own runs, runs booked before hosts were recorded, a run one
of whose hosts was not surely live at booking) is never stale.

reap(store, stop) is called by a booking (kitlib.lock.run_wait.acquire) after its first look at the
queue and then every stale_check_s while it waits. It runs under the store's "reap" mutex, taken
without waiting (a booking that does not get it skips that pass), re-reads each record there and
writes the run's own stop request (by "lock", with `why`), never over one already there: the
file is created only when none is there (store.create_json), so an owner's stop made between the
look and the write is kept. The
run's wrapper then ends its own tree as for any stop (Slot.wait), so nothing here signals or ends
a process. The lock-window notice folder gets a stale notice (notice.stale). A wrapper that never
looks at its stop file (it is hung itself) is not escalated: its slots stay held until it dies,
when the dead-run reap frees them.

The same pass has a second job, the overrun notice (overrun): a live held run it did not ask to
stop, past its overdue bar (overdue: max(sessionless_stop_scale x guide, guide + stale_min_s)),
with no stop request and not the owner's own unscheduled run, gets one alert,
alerts/<run id>-overrun.json (`alert` OVERRUN), which the hub's session watch pushes to its repo's
coordinator (kitlib.pmwatch alert_events). The trigger is time alone: a hung run's job can keep
using CPU, and the lock keeps no log of a foreground run's output. It never stops the run: that
is its coordinator's call. The alert is written only when none is there (create_json), so once
per run; an OSError on it skips that alert only, never a stale stop.
"""
import os

from kitlib.lock import notice
from kitlib.lock.store import create_json, hosts_gone, iso, parse_iso, read_record, utc_now

BY = "lock"
OVERRUN = "overrun"     # an overrun alert's `alert` (kitlib.pmwatch alert_events reads it)
# Whether a detached run (machine_lock.py run --detach, land.py --submit) can be stale. Owner
# decision: they are included, taken as any run (True); False would never take one.
INCLUDE_DETACHED = True


def guide_s(rec):
    """The larger of the record's expect_s and warn_s that is a positive number, else None."""
    vals = [v for v in (rec.get("expect_s"), rec.get("warn_s"))
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0]
    return max(vals) if vals else None


def due_after_s(rec, settings, scale=None):
    """How long the run may hold before it can be stale, or None when it has no guide:
    max(scale x guide, guide + stale_min_s), scale default settings.stale_scale."""
    g = guide_s(rec)
    if g is None:
        return None
    scale = settings.stale_scale if scale is None else scale
    return max(scale * g, g + settings.stale_min_s)


def held_s(rec, now=None):
    """How many seconds run record rec has held its slots, or None when its holding does not
    count: not held (waiting, ended), background, releasing, or a start time that cannot be read."""
    if not isinstance(rec, dict) or rec.get("state") != "held":
        return None
    if rec.get("background") or rec.get("releasing"):
        return None
    try:
        return ((now or utc_now()) - parse_iso(rec.get("held_since") or rec["since"])).total_seconds()
    except (KeyError, TypeError, ValueError):
        return None


def overdue(rec, settings, now=None):
    """(True, why) when run record rec has held past max(sessionless_stop_scale x its guide,
    guide + stale_min_s), the bar at which any agent may ask a scheduled run to stop
    (api.authorize); else (False, why not). Either text is a clause for a sentence."""
    held = held_s(rec, now)
    if held is None:
        if not isinstance(rec, dict):
            return False, "its record cannot be read"
        if rec.get("state") == "held" and not (rec.get("background") or rec.get("releasing")):
            return False, "its start time cannot be read"
        return False, "not holding slots (%s)" % (
            "background" if rec.get("background") else "releasing" if rec.get("releasing")
            else rec.get("state"))
    due = due_after_s(rec, settings, settings.sessionless_stop_scale)
    if due is None:
        return False, "no guide (expect_s or warn_s) to be overdue against"
    text = "held %d min, %s %d min (%g x its guide %d min, at least the guide + %d min)" % (
        held // 60, "past" if held > due else "not past", due // 60,
        settings.sessionless_stop_scale, guide_s(rec) // 60, settings.stale_min_s // 60)
    return held > due, text


def reason(store, rec, now=None):
    """Why held run record rec is stale, as a line; None when it is not. Reads only: the
    snapshot shows it, and reap acts on it."""
    held = held_s(rec, now)
    if held is None:
        return None
    if rec.get("role") == "owner":          # the owner's own run is never the lock's to end
        return None
    if rec.get("detached") and not INCLUDE_DETACHED:
        return None
    due = due_after_s(rec, store.settings)
    if due is None:
        return None
    if held <= due or not hosts_gone(rec):
        return None
    return ("its booking session has ended (agent host%s %s gone) and it has held %d min, past "
            "%d min (its guide %d min)" % (
                "" if len(rec["hosts"]) == 1 else "s",
                ", ".join("pid %s" % h[0] for h in rec["hosts"]),
                held // 60, due // 60, guide_s(rec) // 60))


def _records(store):
    try:
        names = sorted(os.listdir(store.path("active")))
    except FileNotFoundError:
        return
    for n in names:
        if n.endswith(".json"):
            d, _there = read_record(store.path("active", n))
            if isinstance(d, dict) and d.get("id") == n[:-5]:
                yield d


def reap(store, stop):
    """Asks every stale run to stop: stop(store, id, BY, None, why=reason, exclusive=True)
    (run.request_stop, which writes only when no stop request is there), says so and writes the
    stale notice; then writes the overrun alert of each run it did not ask (overrun). Returns
    the ids it asked. A pass whose "reap" mutex is held elsewhere does nothing; an OSError on one
    record skips that record's stop, and one on its alert that alert only. Never raises an
    OSError."""
    asked = []
    try:
        with store.lock("reap", 0):
            for rec in _records(store):
                try:
                    if _reap_one(store, stop, rec):
                        asked.append(rec["id"])
                        continue
                except OSError:
                    pass
                try:
                    overrun(store, rec)
                except OSError:
                    pass
    except OSError:
        pass
    return asked


def overrun(store, rec):
    """Writes live run record rec's overrun alert (module docstring) when it is due and none is
    there; True when written. OSError when it cannot be."""
    rid = rec["id"]
    if rec.get("role") == "owner" and not rec.get("scheduled"):
        return False
    late, why = overdue(rec, store.settings)
    path = store.path("alerts", rid + "-overrun.json")
    if not late or os.path.exists(path) or os.path.exists(store.path("active", rid + ".stop")):
        return False
    if not store.run_live(rec):
        return False
    stop = "machine_lock.py stop %s" % rid
    if not create_json(path, {"id": rid, "alert": OVERRUN, "repo": rec.get("repo"),
                              "slug": rec.get("slug"), "kind": rec.get("kind"), "reason": why,
                              "stop": stop, "at": iso()}):
        return False
    store.say("run %s (%s/%s, %s) is overdue: %s; its repo's coordinator is told, and `%s` "
              "ends it" % (rid, rec.get("repo"), rec.get("slug"), rec.get("kind"), why, stop))
    return True


def _reap_one(store, stop, rec):
    rid = rec["id"]
    if reason(store, rec) is None:
        return False
    if os.path.exists(store.path("active", rid + ".stop")):
        return False
    if not store.run_live(rec):
        return False
    again, _there = read_record(store.path("active", rid + ".json"))
    if not isinstance(again, dict) or (again.get("pid"), again.get("ctime")) != (
            rec.get("pid"), rec.get("ctime")):
        return False
    why = reason(store, again)
    if why is None or not stop(store, rid, BY, None, why=why, exclusive=True):
        return False
    store.say("the lock ends stale run %s (%s/%s, %s): %s; it asked the run to stop, and its "
              "wrapper ends its process tree" % (
                  rid, again.get("repo"), again.get("slug"), again.get("kind"), why))
    notice.stale(store, again, why)
    return True
