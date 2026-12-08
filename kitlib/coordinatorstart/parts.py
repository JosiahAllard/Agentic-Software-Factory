"""kitlib.coordinatorstart.parts: the read-only parts of the coordinator start header that save a
start its routine calls: the state note's tail, `hub pending`, the `backlog next` offer, the
stale worktrees (`worktree_remove --classify`) and the hub machine-check job's problems (its
latest note from GET /health, shown only when it does not start with "ok").

Each part is a function returning lines; run_all runs them in parallel threads under one overall
deadline, and a part that fails, raises or is late becomes one "could not read X: reason" line, so
no part can fail the session start or hold it up. Each part's text is capped (CAP chars). The live
agents (ListAgents) are a host tool of the session, not knowable from a hook: they are not here.
"""
import glob
import os
import subprocess
import sys
import threading
import time

from kitlib import kitroot
from kitlib.config import types as ktypes
from kitlib.config import user as kuser
from kitlib.proc import job

PART_TIMEOUT = 5      # seconds for one subprocess part
DEADLINE = 9          # seconds for all parts together
TAIL_LINES = 10       # state note lines shown
TAIL_BYTES = 8192     # read from the end of the note, never the whole file
LINE_CHARS = 200
CAP = 1500            # chars of one part
NEXT_LINES = 8
FOLDER_SUFFIX = "-coordinator"


def _exec(args, timeout):
    """(exit code, stdout, stderr). The part runs in a kill-on-close job of its own
    (kitlib.proc.job.run_short): on a timeout every process it started is ended, one whose parent
    has exited and a git still suspended before its own job included, then
    subprocess.TimeoutExpired is raised. That job also ends the gits kitlib.git.cmd._run starts in
    jobs that are not kill-on-close (those that may write or take a lock), so this is safe only
    while every part stays read-only. Untested: the job ending the part when this hook exits at
    DEADLINE, or when the host kills the hook."""
    return job.run_short(args, timeout, 1, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def _failed(args, rc, err):
    return RuntimeError("%s exit %d: %s" % (os.path.basename(args[1] if len(args) > 1 else args[0]), rc,
                                            err.strip()[:200]))


def run_strict(args, timeout=PART_TIMEOUT):
    """stdout of a command that must exit 0."""
    rc, out, err = _exec(args, timeout)
    if rc != 0:
        raise _failed(args, rc, err)
    return out


def run_loose(args, timeout=PART_TIMEOUT):
    """stdout whatever the exit code (worktree_remove --classify exits 1 when it finds a tree to
    act on); a failure with no stdout raises."""
    rc, out, err = _exec(args, timeout)
    if rc != 0 and not out.strip():
        raise _failed(args, rc, err)
    return out


def shown(path):
    """`path` as messages name it: ~/<path> under the home folder (kitlib.config.user), else whole."""
    return kuser._shown(path, os.path.expanduser("~")).replace("\\", "/")


def capped(lines, cap=CAP):
    """`lines` cut so their text stays within `cap` chars, with a marker naming the lines dropped."""
    out, used = [], 0
    for i, l in enumerate(lines):
        l = l[:LINE_CHARS]
        if used + len(l) > cap and out:
            out.append("... (+%d more lines)" % (len(lines) - i))
            break
        out.append(l)
        used += len(l) + 1
    return out


def agent_temp(env):
    return kuser.agent_temp(env.get)


def _tail(path, n=TAIL_LINES):
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(0, size - TAIL_BYTES))
        data = f.read(TAIL_BYTES)
    lines = data.decode("utf-8", "replace").splitlines()
    return [l for l in lines if l.strip()][-n:]


def state_note(env, name, slugs):
    """The note's path line and last lines. `name` (PM_KIT_SESSION_NAME) names the file exactly:
    <agent temp>/<slug>-coordinator/state-<name>.md, whichever coordinator folder holds it. Without
    a name, or without that file, the newest state-*.md of a folder named for one of `slugs` is
    shown and said to be guessed."""
    temp = agent_temp(env)
    note, guessed = None, False
    if name:
        hits = glob.glob(os.path.join(glob.escape(temp), "*" + FOLDER_SUFFIX, "state-%s.md" % glob.escape(name)))
        if hits:
            note = max(hits, key=os.path.getmtime)
    if note is None:
        hits = []
        for s in slugs:
            hits += glob.glob(os.path.join(glob.escape(temp), glob.escape(s) + FOLDER_SUFFIX, "state-*.md"))
        if hits:
            note, guessed = max(hits, key=os.path.getmtime), True
    if note is None:
        return ["state note: none found for %s under %s/*%s" % (name or "this session", shown(temp), FOLDER_SUFFIX)]
    head = "state note%s: %s" % (" (newest, guessed)" if guessed else "", shown(note))
    return capped([head + " (last %d lines)" % TAIL_LINES] + ["  | " + l for l in _tail(note)])


def hub_pending(key, run, kit=None):
    if not key:
        raise KeyError("this session's sessions key is unknown")
    out = run([sys.executable, kitroot.tool("hub", kit), "pending", "--for", key], timeout=PART_TIMEOUT)
    rows = [l for l in out.splitlines() if l.strip()]
    return capped(["hub pending for %s: %s" % (key, "none" if not rows else "%d" % len(rows))]
                  + ["  " + l for l in rows])


def store_root(repo):
    """Where `repo`'s records are read: the repo itself when its .kit.json names a "backlog" store
    (or no PM data worktree names one), else the PM data worktree that does (the repo's own checkout
    reads an empty default store then)."""
    from kitlib.backlog import store_live
    return store_live.live_store_root(repo)[0]


def backlog_next(repo, session, run, kit=None, where=store_root):
    """The offer from the local copy of the store (--no-fetch: the hook writes nothing), `passed
    over` and blockers left out."""
    out = run([sys.executable, kitroot.tool("backlog", kit), "-C", where(repo), "--session", session or "kit",
               "--no-fetch", "next"], timeout=PART_TIMEOUT)
    lines = []
    for l in out.splitlines():
        if l.startswith("  passed over") or l.startswith("  blockers"):
            break     # the offer, not what it skipped
        if l.strip():
            lines.append(l)
    return capped(["backlog next (local copy, not fetched):"] + ["  " + l for l in lines[:NEXT_LINES]])


def worktrees(repo, run, kit=None):
    """The class summary and the A, B, C, E and O rows (L, live or kept, rows are left out)."""
    out = run([sys.executable, kitroot.tool("worktree_remove", kit), "-C", repo, "--classify"],
              timeout=PART_TIMEOUT)
    lines = []
    for l in out.splitlines():
        if l[:2] in ("A ", "B ", "C ", "E ", "O ", "L ") and l[2:3].strip():
            lines.append(l)                       # a class summary line: "C half-done 2 ..."
        elif l[:3] in ("  A", "  B", "  C", "  E", "  O") and l[3:5] == "  ":
            lines.append(l)                       # a tree row
    return capped(["worktrees (--classify, read-only):"] + ["  " + l for l in lines])


MACHINE_JOB = "machine-check"       # kitlib.hubjobs.machine_check NAME (not imported: hubjobs is
                                    # the hub's, and the note's `ok` prefix is the whole contract)


def hub_health():
    """GET /health of this machine's hub (kitlib.hubclient: its port from the machine config's
    `hub` key), waiting PART_TIMEOUT for the answer."""
    from kitlib.hubclient import client, settings
    return client.Client(settings.load().port, timeout=PART_TIMEOUT).get("/health")


def machine_check(get):
    """[one line] when the hub's machine-check job (docs/hub-push.md "Timed jobs") reports a
    problem: its latest note from GET /health `jobs` (`get()` answers the health object), when that
    note does not start with "ok". [] while the job has no note yet, the hub runs no such job, or
    the note starts with "ok" (`ok (N checks)`): the job's note starts with "ok" exactly when every
    check passed."""
    jobs = (get() or {}).get("jobs")
    block = jobs.get(MACHINE_JOB) if isinstance(jobs, dict) else None
    note = block.get("note") if isinstance(block, dict) else None
    if not isinstance(note, str) or not note or note.startswith("ok"):
        return []
    return capped(["machine check (hub, GET /health): %s" % note])


def run_all(jobs, deadline=DEADLINE, clock=time.monotonic):
    """[(name, lines)] for `jobs` ([(name, fn)]), each fn run in its own daemon thread; all share one
    `deadline`. A raise, or no answer by the deadline, is one "could not read <name>: ..." line."""
    results = {}

    def work(name, fn):
        try:
            results[name] = fn()
        except subprocess.TimeoutExpired:
            results[name] = ["could not read %s: no answer within %d s" % (name, PART_TIMEOUT)]
        except KeyError as e:
            results[name] = ["could not read %s: %s" % (name, str(e).strip("'\""))]
        except Exception as e:
            # failure_text: a machine config refusal (hub_health's settings.load) names no value
            results[name] = ["could not read %s: %s: %s" % (name, type(e).__name__, ktypes.failure_text(e)[:200])]

    threads = [threading.Thread(target=work, args=j, daemon=True) for j in jobs]
    for t in threads:
        t.start()
    end = clock() + deadline
    for t in threads:
        t.join(max(0.0, end - clock()))
    # a part that answered [] (the machine check with an ok note) answered: only a missing result is late
    return [(n, list(results[n] or []) if n in results else
             ["could not read %s: no answer within %d s" % (n, deadline)]) for n, _ in jobs]
