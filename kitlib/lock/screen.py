"""The owner's screen: may an agent open a window now? (machine_lock.py screen; docs/lock-api.md
"The owner's screen")

A windowed run (a Godot preview, light or heavy) asks before it starts, and waits while the owner
has a full-screen app in front: a new window, even one that never takes focus, can make a
full-screen game leave full screen or minimise.

  check(store)                           (reason or None, [probes that failed])
  owner_screen(store)                    None (free) or the reason it is busy
  wait_free(store, max_wait_s, ...)      (free, reason, waited_s, failed): polls until free or
                                         max_wait_s

Busy when Windows reports a full-screen app (QUNS_BUSY) or an exclusive Direct3D one
(QUNS_RUNNING_D3D_FULL_SCREEN), or when game mode is on and one of its listed games runs. No
window geometry is read, so a maximised window with a title bar is never busy. Each probe that
fails counts as free and is named in `failed`, so a broken probe never blocks a run. On Linux it
is always free: there is no probe there.

Tests pass fakes through store.game_probes, the dict kitlib.lock.game reads: "quns" (callable ->
int or None), "foreground" (callable -> exe name or None), and game's own "procs".
"""
import time

import kitlib.platform
from kitlib.lock import game

POLL_S = 2.0
QUNS_BUSY, QUNS_D3D = 2, 3     # kitlib.platform.windows.foreground's, without loading it


def _probe(store, name):
    return (getattr(store, "game_probes", None) or {}).get(name)


def _quns(store):
    fake = _probe(store, "quns")
    if fake is not None:
        return fake()
    from kitlib.platform.windows import foreground
    return foreground.notification_state()


def _foreground(store):
    fake = _probe(store, "foreground")
    if fake is not None:
        return fake()
    from kitlib.platform.windows import foreground
    return foreground.foreground_exe()


def check(store):
    """(reason or None, [probe that failed]). The one reading of the screen."""
    if kitlib.platform.NAME != "windows":
        return None, []
    failed = []
    try:
        q = _quns(store)
    except OSError:
        q = None
    if q is None:
        failed.append("notification state")
    elif q in (QUNS_BUSY, QUNS_D3D):
        try:
            exe = _foreground(store)
        except OSError:
            exe = None
        what = "a full-screen app" if q == QUNS_BUSY else "a full-screen Direct3D app"
        return "%s is in front (%s)" % (what, exe or "unknown program"), failed
    try:
        lst = game.read_list(store)
        g, pid = game.running(store, lst) if lst["enabled"] else (None, None)
    except (OSError, ValueError):
        g, pid = None, None
        failed.append("game list")
    if g is not None:
        return "game mode: %s runs (pid %d)" % (g.get("name") or g["exe"], pid), failed
    return None, failed


def owner_screen(store):
    """None when a window may open now, else why not."""
    return check(store)[0]


def wait_free(store, max_wait_s, poll_s=POLL_S, clock=time.monotonic, sleep=time.sleep,
              on_wait=None):
    """(free, reason, waited_s, failed). Polls check() every poll_s until the screen is free or
    max_wait_s has passed (0: one look). on_wait(reason) is called once, at the first busy look.
    free False: reason is the last busy reason. failed: the probes that failed at the last look."""
    start = clock()
    told = False
    while True:
        reason, failed = check(store)
        waited = clock() - start
        if reason is None:
            return True, None, waited, failed
        if waited >= max_wait_s:
            return False, reason, waited, failed
        if not told and on_wait is not None:
            on_wait(reason)
        told = True
        sleep(min(poll_s, max(0.0, max_wait_s - waited)))
