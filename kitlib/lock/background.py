"""The background tier: a pausable gpu training run that uses what nothing else wants.

run_background() is `machine_lock.py background`. Its queue entry (state bg) holds the layout's
medium_cores cpu slots and one gpu slot while its child runs; the queue plans around them as soft
holdings (kitlib.lock.queue.plan). The child (a trainer using kitlib.lock.bg_client) is asked to
pause through control.json when a run the queue plans to start now needs its cores or gpu slot
(the yield trigger), or a strong hold (owner or game) live now covers them. Once paused it
holds nothing, and it starts again after settings.bg_resume_s with no demand on what is free then
(never what a hold covers). A child still running settings.bg_yield_s after it was asked has its
tree ended (yield-late). Failures write alerts/<run id>.json for the hub's session watcher.

Its record sums the child's running time: ran_s, the seconds of finished stints (a stint runs
from the child's start to the wrapper seeing it end, whole seconds), and running_since, the
start of the stint now running (null when none). running_s() reads the running time from them.

A tree is ended (yield-late, a stop past bg_stop_grace_s, Ctrl+C) as a foreground run's is
(end_child, kitlib.lock.run_end end_sparing): a build daemon another job's client uses or may use is
left running with its tree, and its judgement is listed in the record's `daemons`. When it spares
one, ending the rest one by one takes up to about 2 s (END_PASSES x END_PASS_S, then END_WAIT_S),
so a stop or a yield-late frees the run's slots that much later; with none to spare the whole
job is ended at once, as before.

The child gets MACHINE_LOCK_BG=<run id>:<wrapper pid>:<wrapper ctime>, MACHINE_LOCK_BG_CONTROL
(its control.json) and MACHINE_LOCK_BG_DIR (background/<run id>.d, which a container may mount).
"""
import contextlib
import json
import os
import subprocess
import time

from kitlib.lock import holds as hl
from kitlib.lock import layout as lay
from kitlib.lock import queue as qm
from kitlib.lock import game
from kitlib.lock.layout import POOLS
from kitlib.lock.queue import PICK
from kitlib.lock.run import BG_ENV, Run, claim_id, check_mem, mem_need
from kitlib.lock.run_cmdline import ScriptArgError, script_command
from kitlib.lock.run_end import child_code, end_sparing, move_leftovers, settle
from kitlib.lock.run_held import (NEST_ENV, ORIGIN_ENV, XLA_DEFAULT_FRACTION, XLA_FRACTION_ENV,
                                  docker_cpu_env, export_threads, no_shared_daemons,
                                  pin_fields)
from kitlib.lock.store import (EXIT_REQUIRE, EXIT_USAGE, LockError, Store, epoch, iso, utc_now,
                               write_json)
from kitlib.proc.job import Job, cores_text

BG_CONTROL_ENV, BG_DIR_ENV, BG_ROOT_ENV = ("MACHINE_LOCK_BG_CONTROL", "MACHINE_LOCK_BG_DIR",
                                           "MACHINE_LOCK_BG_ROOT")
PAUSE_EXIT = 75                         # the trainer's exit after its checkpoint (bg_client)


def demand_text(fg_gpu, fg_cpu, mine):
    """Why a background child is asked to pause, for control.json and alerts."""
    return "; ".join((["foreground gpu work: " + ", ".join(fg_gpu)] if fg_gpu else [])
                     + (["foreground cpu work: " + ", ".join(fg_cpu)] if fg_cpu else [])
                     + ["%s over its slot" % h for h in mine])


def running_s(rec, now=None):
    """Seconds background run rec's child has run: its finished stints (ran_s) plus the open
    stint (running_since) up to now, never below 0 if the clock steps back. None for a record
    with no ran_s (a foreground run, or one written before the field). An ended record's open
    stint is not counted (a reaped run's wrapper died mid-stint; its child died with it, before
    the reap): ran_s alone, a lower bound; so is an unreadable running_since. Pure: no I/O, and
    it raises on no record."""
    ran = rec.get("ran_s")
    if not isinstance(ran, (int, float)):
        return None
    start = epoch(rec.get("running_since")) if rec.get("state") != "ended" else None
    if start is None:
        return ran
    return ran + max(0, int((now or utc_now()).timestamp() - start))


def alert(store, run, how, code, reason):
    """alerts/<run id>.json for the hub session-watch job (kitlib.pmwatch pushes BGFAIL)."""
    try:
        write_json(store.path("alerts", run.id + ".json"), {
            "id": run.id, "repo": run.rec["repo"], "slug": run.rec["slug"], "how": how,
            "code": code, "reason": reason, "at": iso(), "cmd": run.rec["cmd"]})
    except OSError as e:
        store.say("the alert for %s could not be written: %s" % (run.id, e))


def bg_free(store, run):
    """A background run's child ended: its entry and record hold nothing until it starts again.
    False when the queue could not be had (settings.bg_free_s) or read: it says so, once, and
    run_background clears the entry at its first later look that has the queue."""
    ok = False
    try:
        with store.lock("queue", store.settings.bg_free_s):
            q = qm.load(store)
            e = qm.entry_of(q, run.id)
            if e is not None and (e["cores"] or e["gpus"]):
                e.update(cores=[], gpus=[], held_at=None)
                qm.save(store, q)
        ok = True
    except OSError as err:
        store.say("background run %s: its child ended, but its queue entry could not be cleared "
                  "(%s); it tries again" % (run.id, err))
    with contextlib.suppress(OSError):
        run.save(slots={}, holding=[], cores=[], gpus=[])
    return ok


def end_child(job, p, store, run, wait_s=10):
    """Ends the job's tree as a foreground run's kill path does (kitlib.lock.run_end end_sparing): a
    build daemon another job's client uses or may use is left running with its tree, the job
    then closed unpinned, its judgement said and listed in the run's record (`daemons`); else
    the whole job is ended. A spared tree leaves the job where it can (move_leftovers). An
    interrupt inside end_sparing (a second Ctrl+C) ends the whole job and goes up (the finally
    call site swallows it). Then it waits on its child p (bounded), so the Popen knows its
    process ended: dropped unwaited, it warns "subprocess N is still running" (ResourceWarning)."""
    try:
        spared = end_sparing(store, run.id, job, run.rec)
    except BaseException:
        job.end(kill=True)
        raise
    if spared:
        move_leftovers(store, run.id, job)
    job.end(kill=not spared)
    if p is not None:
        with contextlib.suppress(subprocess.TimeoutExpired, OSError):
            p.wait(timeout=wait_s)


def run_background(cmd, repo, slug, expect_s=None, note=None, store=None, env=None, rid=None,
                   detached=False, mem_mb=None):
    """Runs cmd as a background run until it exits other than PAUSE_EXIT, stop ends it, or it
    yields late. Returns its exit code (1 for yield-late or a failed start, 130 on Ctrl+C).
    A .bat or .cmd, named or found for a name with no extension (./gradlew), starts through the
    cmd.exe line a foreground run starts it with (kitlib.lock.run_cmdline script_command); an
    argument it cannot take is refused before the run's id is claimed: 1, no record. The record
    keeps cmd as given. Raises LockError (exit 2 with no gpu here or a rid not shaped as a run id,
    10 when its id is taken (run.claim_id) or the store or queue cannot be had before it joined).
    mem_mb: as book's (--mem; recorded as need_mem_mb and mem_from). The child starts only when
    that need fits the commit headroom read then (kitlib.lock.queue.mem_fits); short, it waits,
    its entry's mem_wait saying so."""
    check_mem(mem_mb)
    store = store or Store()
    s, say = store.settings, store.say
    L = lay.in_force(store)["layout"]
    if not L["gpus"]:
        raise LockError(EXIT_USAGE, "usage: a background run is gpu training, and this machine "
                                    "has no gpu the lock knows of")
    env = dict(os.environ if env is None else env)
    try:
        start = script_command(cmd, env)
    except ScriptArgError as e:
        say("could not start the command: %s" % e)
        return 1
    # The id first, its run mutex held: a refusal here (an id taken, exit 10; one not shaped as a
    # run id, exit 2) writes nothing, so another run's record and control.json are never touched.
    rid, mutex = claim_id(store, rid)
    try:
        run = Run(store, L, repo, slug, None, note, cmd, "bg", rid, detached, env)
        ctl_dir = store.path("background", run.id + ".d")
        ctl = os.path.join(ctl_dir, "control.json")
        for k in (NEST_ENV, ORIGIN_ENV, BG_ROOT_ENV):   # bg_client would prefer BG_ROOT
            env.pop(k, None)
        env[BG_ENV] = "%s:%d:%d" % (run.id, run.rec["pid"], run.rec["ctime"])
        env[BG_CONTROL_ENV], env[BG_DIR_ENV] = ctl, ctl_dir
        if not env.get(XLA_FRACTION_ENV):
            env[XLA_FRACTION_ENV] = XLA_DEFAULT_FRACTION
        no_shared_daemons(env)
    except BaseException:
        mutex.release()
        raise
    need = {"cpu": L["medium_cores"], "gpu": 1}
    seq, beat, job, p, first, free_since = 0, 0.0, None, None, True, time.monotonic()
    code, how, pause, stopping, told = 1, "stopped", None, None, None
    demand_since, fg_gpu, fg_cpu, qbad, unfreed, joined = None, [], [], None, False, False
    hs_known, hbad = None, None
    try:
        need_mem, mem_from = mem_need(store, repo, "background", "other", mem_mb, None)
        run.rec.update(need=need, background=True, expect_s=expect_s, kind="background",
                       need_mem_mb=need_mem, mem_from=mem_from, ran_s=0, running_since=None)
        try:
            os.makedirs(ctl_dir, exist_ok=True)
            run.save(child="waiting", shares={"gpu": "medium"})
        except OSError as e:
            code, how = EXIT_REQUIRE, "not acquired"
            raise LockError(EXIT_REQUIRE, "require-lock: the lock store %s could not be written "
                                          "(%s); the command was not run" % (store.root, e))
        while True:
            now = time.monotonic()
            game.sync(store, L)
            # What the child pauses for: runs the queue plans to start now on its slots, and a
            # strong hold live now over them. Paused, it holds nothing, so the hold is no longer
            # demand: it starts again after bg_resume_s on what no hold covers.
            # Holds that cannot be read are never read as none (HoldsUnreadable fails closed):
            # it keeps the last holds it read and starts the child on nothing until they read.
            try:
                hs_known = hl.records(store, L)
                if hbad is not None:
                    say("background run %s: the holds read again" % run.id)
                hbad = None
            except OSError as err:
                if hbad is None:
                    hbad = str(err)
                    say("background run %s: %s; it keeps the last holds it read and starts "
                        "nothing until they read" % (run.id, err))
            hs = hs_known or []
            cover = {p_: hl.covered(L, p_, 0, hs) for p_ in POOLS}
            mine_held = {"cpu": run.rec["cores"], "gpu": run.rec["gpus"]}
            mine = sorted({hl.text(cover[p_][i]) for p_ in POOLS for i in mine_held[p_]
                           if i in cover[p_] and hl.strong(cover[p_][i])})
            want_start = (p is None and stopping is None and not fg_gpu and not fg_cpu
                          and not mine and hbad is None
                          and (first or now - (free_since or now) >= s.bg_resume_s))
            got, short, mem_short = None, None, None
            try:
                with store.lock("queue", 2):
                    q = qm.load(store)
                    before = json.dumps(q, sort_keys=True)
                    qm.prune(store, L, q, run.id)
                    back = joined and qm.entry_of(q, run.id) is None
                    e = qm.entry_of(q, run.id) or qm.join(q, run.rec, {"cpu": 0, "gpu": 0}, "bg")
                    if unfreed and p is None:
                        e.update(cores=[], gpus=[], held_at=None)
                    plan = qm.plan(L, q)[0]
                    starting = [x for x in q["entries"] if x["id"] in plan and plan[x["id"]]["now"]]
                    fg_gpu = [x["id"] for x in starting
                              if set(plan[x["id"]]["gpus"]) & set(e["gpus"])]
                    fg_cpu = [x["id"] for x in starting if x["id"] not in fg_gpu
                              and set(plan[x["id"]]["cores"]) & set(e["cores"])]
                    if want_start and not fg_gpu and not fg_cpu:
                        held = qm.holders(L, q, run.id)
                        claimed = {p_: {i for x in starting for i in plan[x["id"]][PICK[p_]]}
                                   for p_ in POOLS}
                        free = {p_: [i for i in range(lay.size(L, p_)) if i not in held[p_]
                                     and i not in cover[p_] and i not in claimed[p_]]
                                for p_ in POOLS}
                        short = [p_ for p_ in ("gpu", "cpu") if len(free[p_]) < need[p_]]
                        fits, head = qm.mem_fits(store, q, e, need_mem) if not short else (True, None)
                        if not fits:
                            mem_short = head
                        elif not short:
                            got = {p_: free[p_][:need[p_]] for p_ in POOLS}
                            e.update(cores=got["cpu"], gpus=got["gpu"], need=dict(need),
                                     held_at=time.time())
                    if mem_short is None:
                        e.pop("mem_wait", None)
                    else:
                        e["mem_wait"] = need_mem
                    if json.dumps(q, sort_keys=True) != before:
                        qm.save(store, q)
                if qbad is not None:
                    say("background run %s: the queue reads again%s" % (
                        run.id, "; its entry was gone, so it joined again at the back"
                        if back else ""))
                elif back:
                    say("background run %s: its queue entry was gone; it joined again at the back"
                        % run.id)
                if unfreed:
                    say("background run %s: its queue entry is cleared" % run.id)
                qbad, unfreed, joined = None, False, True
            except qm.QueueUnreadable as err:
                if not joined:
                    code, how = EXIT_REQUIRE, "not acquired"
                    raise LockError(EXIT_REQUIRE, "require-lock: %s; the command was not run" % err)
                got = None
                if qbad is None:
                    qbad = str(err)
                    say("background run %s: %s; it keeps the last demand and looks again"
                        % (run.id, err))
            except OSError:
                got = None                  # the queue was busy: the last demand stands
            demand = fg_gpu + fg_cpu + mine
            if demand:
                free_since = None
                demand_since = now if demand_since is None else demand_since
            else:
                demand_since = None
                if free_since is None:
                    free_since = now
            if stopping is None and run.stop_asked():
                say("run %s was cancelled by stop; the child gets %d s to checkpoint"
                    % (run.id, s.bg_stop_grace_s))
                stopping = now + s.bg_stop_grace_s
            want = bool(demand) or stopping is not None
            if pause != want or now - beat >= s.bg_beat_s:
                seq, beat, pause = seq + 1, now, want
                with contextlib.suppress(OSError):
                    write_json(ctl, {"seq": seq, "pause": pause, "stale_s": s.bg_stale_s,
                                     "at": iso(), "reason": "stop asked" if stopping
                                     else demand_text(fg_gpu, fg_cpu, mine) if demand else None})
            if p is None:
                if stopping:
                    break
                if short and told != short:
                    gcover = sorted(i for i, v in cover["gpu"].items() if hl.strong(v))
                    say("background run %s: %s; the child waits for %s" % (
                        run.id, ("no gpu slot is free (%s)" % "; ".join(
                            sorted({hl.text(cover["gpu"][i]) for i in gcover}))
                                 if gcover else "every gpu slot is taken") if short[0] == "gpu"
                        else "fewer than %s are free" % lay.need_text({"cpu": need["cpu"]}),
                        "one" if short[0] == "gpu" else "them"))
                    told = short
                if mem_short is not None and told != ["memory"]:
                    say("background run %s: %s; the child waits for its need to fit"
                        % (run.id, qm.mem_text(need_mem, mem_short)))
                    told = ["memory"]
                if got is not None:
                    told = None
                    try:
                        run.save(slots={p_: got[p_] for p_ in POOLS}, holding=list(POOLS),
                                 cores=got["cpu"], gpus=got["gpu"], state="bg")
                        job = Job(lay.cores_mask(L, got["cpu"]))
                        export_threads(env, job)
                        env["MACHINE_LOCK_GPUS"] = ",".join(
                            str(c) for c in lay.gpu_cards_of(L, got["gpu"]))
                        p = job.start(docker_cpu_env(start, bool(got["gpu"])),
                                      env=env)
                    except OSError as err:
                        say("could not start the command: %s" % err)
                        code, how = 1, "failed"
                        alert(store, run, how, code, "could not start the command: %s" % err)
                        return 1
                    say("background run %s: child started (pid %d) in %s, on %s%s" % (
                        run.id, p.pid, lay.slots_text("gpu", got["gpu"]), cores_text(job.effective),
                        "" if first else " again"))
                    first = False
                    with contextlib.suppress(OSError):
                        run.save(child="running", running_since=iso(), **pin_fields(job))
            else:
                if run.usage.sample(job):
                    with contextlib.suppress(OSError):
                        run.save(**run.usage.fields())
                rc = p.poll()
                if rc is not None:
                    # The stint closes first, so bg_free's save writes it: a pause, an end, a crash.
                    run.rec.update(ran_s=running_s(run.rec), running_since=None)
                    rc = child_code(rc)
                    run.usage.sample(job)
                    run.usage.job_ended()
                    move_leftovers(store, run.id, job)
                    job.end(kill=False)
                    job = p = None
                    unfreed = not bg_free(store, run)
                    if stopping:
                        break
                    if rc == PAUSE_EXIT:
                        say("background run %s: child paused (exit %d)" % (run.id, PAUSE_EXIT))
                        free_since = None if demand else time.monotonic()
                        with contextlib.suppress(OSError):
                            run.save(child="paused")
                        continue
                    code, how = rc, "done" if rc == 0 else "failed"
                    if rc:
                        alert(store, run, how, rc, "exit %d" % rc)
                    return rc
                if stopping and now >= stopping:
                    say("run %s: the child did not pause in time; its process tree is ended"
                        % run.id)
                    end_child(job, p, store, run)
                    job = p = None
                    break
                if (stopping is None and demand_since is not None
                        and now - demand_since >= s.bg_yield_s):
                    why = ("bg-yield-late: the child was still running %d s after %s asked it to "
                           "pause; its process tree is ended and its slot freed"
                           % (s.bg_yield_s, demand_text(fg_gpu, fg_cpu, mine)))
                    say("WARNING: background run %s: %s" % (run.id, why))
                    end_child(job, p, store, run)
                    job = p = None
                    code, how = 1, "yield-late"
                    alert(store, run, how, code, why)
                    return code
            time.sleep(1)
        return code
    except KeyboardInterrupt:
        code, how = 130, "interrupted"
        return 130
    finally:
        try:
            store.pause("BG_END")
            if job is not None:
                run.usage.sample(job)
                end_child(job, p, store, run)
            run.rec.update(run.usage.fields())
            write_json(ctl, {"seq": seq + 1, "pause": True, "stale_s": s.bg_stale_s, "at": iso(),
                             "reason": "the background run ended (%s)" % how})
        except BaseException:   # OSError, or a second Ctrl+C: the job ends with this process
            pass
        finally:
            # Every other end (yield-late, stop past its grace, Ctrl+C, an exception) closes the
            # open stint here: arithmetic on run.rec only, which cannot raise, so settle runs.
            if run.rec.get("running_since"):
                run.rec.update(ran_s=running_s(run.rec), running_since=None)
            settle(store, run, code, how, mutex)
