"""kitlib.pmstart: the PM session-start checklist.

Pure functions that return data; the hook (boot/hook.py claude SessionStart pm) prints it. Every check
takes its process list or filesystem reads as parameters so tests can fake them.
"""
import datetime
import glob
import json
import os
import re
import subprocess
import time

from kitlib import kitroot
from kitlib.config import pm as pmconfig
from kitlib.config import user as kuser
from kitlib.launcher import lookup
from kitlib.ledger import files as ledger_files, rulebook
from kitlib.pmstart import configcheck, consoletasks, fglock
from kitlib.proc import listing
from kitlib.schedtask import read as taskread


def standing(cfg):
    """One "standing rule: <text>" line per string in cfg["standing"]; no lines when the key is missing."""
    return ["standing rule: %s" % t for t in cfg.get("standing") or []]


def eng_review(cfg):
    """One line on cfg["eng_review"] (items, areas or record prefixes the owner reviews).

    No line while the key is absent or the list is empty: nothing is flagged, so nothing changes for the PM.
    Anything but a list of non-empty strings raises (the checklist prints it as "could not check")."""
    if "eng_review" not in cfg:
        return []
    flags = cfg["eng_review"]
    if not isinstance(flags, list) or not all(isinstance(f, str) and f.strip() for f in flags):
        raise TypeError("eng_review must be a list of non-empty strings")
    if not flags:
        return []
    return ["eng_review: ENG questions matching %s go to the hub, not decided; "
            "check the list is current" % ", ".join(flags)]


# This kit's checkout: the PM session's directory is not the kit, so kit paths are made absolute.
KIT_ROOT = kitroot.root()


def current_account():
    """This session's account label (kitlib.launcher.accounts.current_account over the machine
    config and the environment); "default" for a machine with no launcher accounts."""
    from kitlib.launcher import accounts
    return accounts.current_account(pmconfig.machine_config())


HUB_TOOL = os.path.join(KIT_ROOT, "tools", "hub.py")
HUB_ERROR_MAX = 400         # characters of a rejected `hub` key's message shown in its line


# How kitlib.config and kitlib.config.pmdata end a rule when they refuse a value: `, not ` and the value
# as Python writes it (repr): a string quoted, a quote or backslash inside it escaped; a number,
# true/false or null as one word, ended by the `; ` that joins problems or by the text's end.
_ECHOED = re.compile(r""", not (?:'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*"|[-+\w.]+(?=;|\Z))""", re.S)
_ECHO_LEFT = re.compile(r""", not """)


def _without_values(text):
    """The configuration error `text` with every rejected value taken out: each `, not <value>`
    goes, so a problem still names its key and its rule (`hub.access.team must be an Access team
    name (one DNS label)`) and holds nothing the owner wrote as a value: no email, audience tag
    or path. A `, not ` whose value is neither a whole written string nor one word (a list, an
    object, a string cut short) is cut with all that follows it. Key names stay, an unknown one
    the config named too."""
    text = _ECHOED.sub("", text)
    left = _ECHO_LEFT.search(text)
    return text[:left.start()] if left else text


class HubSettingsError(Exception):
    """The machine config has a `hub` key that cannot be used."""


def hub_settings():
    """The hub Settings (kitlib.hubclient.settings.load): the `hub` key's, or every default (port
    8790) when the machine config has no `hub` key. HubSettingsError when they cannot be had and
    the raw file holds a `hub` key, also when it is the machine config's check that refuses; any
    other error as it is raised: the config could not be read, with no `hub` key in it."""
    from kitlib.config.types import ConfigError
    from kitlib.hubclient import settings as hubsettings
    try:
        return hubsettings.load()
    except Exception as e:
        try:
            has_key = pmconfig.machine_config().get(hubsettings.KEY) is not None
        except ConfigError:
            has_key = False
        if has_key:
            raise HubSettingsError(str(e))
        raise


_PUSH_STATES = ("up", "down")
_PUSH_LAST = ("written", "not-written", "uncertain", "no-live-session")


def _known(value, allowed):
    """`value` when it is one of `allowed`, else "?": no server text reaches a line."""
    return value if isinstance(value, str) and value in allowed else "?"


def _count(value):
    """A non-negative whole number as text, else "?"."""
    return str(value) if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else "?"


def _session_watch(health, now):
    """(text, ok) for the hub's session-watch job, the one session watcher (docs/session-watch.md),
    from GET health's `jobs` block for it: up while kitlib.pmwatch.session_job_healthy, starting
    (ok) in the first-run window (no run ended yet, none failed), down otherwise, none with no
    block. A first run that hangs stays `starting`: health gives no uptime to bound it
    (docs/session-watch.md "Limits")."""
    from kitlib import pmwatch
    jobs = health.get("jobs")
    block = jobs.get(pmwatch.SESSION_JOB) if isinstance(jobs, dict) else None
    if not isinstance(block, dict):
        return ("session watch none (this hub runs no session-watch job, so no idle, stopped, usage "
                "or lock-notice event reaches you)"), False
    ok = block.get("ok_at")
    since = (" (last success %ss ago)" % _count(max(0, int(now - ok)))
             if isinstance(ok, (int, float)) and not isinstance(ok, bool) else "")
    if pmwatch.session_job_healthy(block, now):
        return "session watch up" + since, True
    if block.get("runs") == 0 and block.get("failures") == 0:
        return "session watch starting (no run yet)", True
    return ("session watch down%s: read hub health jobs.session-watch (its error and note); a hub "
            "restart starts it again: python \"%s\" restart" % (since, HUB_TOOL)), False


def push_line(health, now=None):
    """[the push and session-watch line] of the hub site, from GET health's `push` ({"state",
    "last", "undelivered", "set_aside"}, null with no push worker; docs/hub-push.md "Push
    notifications"; set_aside is not read here: hub health shows it) and
    its `jobs` block of the session-watch job (_session_watch). Sessions run no background hub
    wait: the hub pushes each answer and done to-do, so push down or off is a WARN that nothing
    reaches the PM by itself; a session watch not up (and not starting) is a WARN too. Every
    server value is allow-listed (`?` otherwise). `now`: epoch seconds, default time.time()."""
    now = time.time() if now is None else now
    push = health.get("push")
    watch, watching = _session_watch(health, now)
    read = 'read python "%s" pending --for pm now and at each start' % HUB_TOOL
    if not isinstance(push, dict):
        return "hub: WARN push notifications are off on this server, so no answer or done to-do " \
               "reaches a session by itself; %s; %s" % (watch, read)
    state = _known(push.get("state"), _PUSH_STATES)
    last = push.get("last")
    last = "none yet" if last is None else _known(last, _PUSH_LAST)
    said = "push %s (last delivery to the PM: %s, %s undelivered); %s" % (
        state, last, _count(push.get("undelivered")), watch)
    if state == "up":
        return ("hub: " if watching else "hub: WARN ") + said
    return "hub: WARN %s; %s" % (said, read)


def hub_site(load=None, make_client=None, stamp=None, now=None):
    """The hub site's lines, on the `hub` key's settings or, with no key, on the defaults (port
    8790): the site is the hub whether or not the key is written. Asks only the loopback server,
    through `make_client` (None: kitlib.hubclient.client.hub_client), with HUB_SITE_TIMEOUT_S per
    ask; starts nothing. A machine config that cannot be read is one
    line naming the exception's class (the test home fence is not caught). A failure of the
    server side is one line naming no more than the port and the exception's class, so no token,
    URL or message of the server reaches the text. The one message shown is a rejected `hub`
    key's own, without the value it refused (_without_values): key names, the rules, and the
    machine config's path when the settings name it; never a value written in the key. With a
    `stamp` (the checklist gives filed_stamp_file), the up server's lines carry the filed-answers
    digest (filed_digest, two more asks) after the pending ones; with none, no digest."""
    try:
        site = (load or hub_settings)()      # looked up at the call, so a test can replace it
    except HubSettingsError as e:
        # the values go first: a cut or a joined line could split one and leave half of it
        text = " ".join(_without_values(str(e)).split())[:HUB_ERROR_MAX]
        return ["hub: the hub key of the machine config cannot be used: %s" % text]
    except Exception as e:
        return ["hub: the machine config could not be read (%s)" % type(e).__name__]
    from kitlib.hubclient import client as hubclient
    from kitlib.hubclient.client import HUB_SITE_TIMEOUT_S
    from kitlib.hubclient.errors import NoHubPointer, NoHubToken, NotRunning
    port = site.port
    try:
        hub = (make_client or hubclient.hub_client)(port)
        health = hub.get("/health", timeout=HUB_SITE_TIMEOUT_S)
    except NoHubPointer:
        return ["hub: no PM repo pointer is set, so the hub has no token folder: set it with "
                "tools/machine_setup.py --pm-repo <PM repository> (an elevated owner step)"]
    except NoHubToken:
        return ["hub: no hub token file is there to read: run python \"%s\" setup" % HUB_TOOL]
    except NotRunning:
        return ["hub: hub server down (nothing listens on port %d): start it with python \"%s\" serve"
                % (port, HUB_TOOL)]
    except Exception as e:
        return ["hub: server did not answer as the hub does (%s)" % type(e).__name__]
    if health.get("ok") is False:
        return ["hub: server did not answer as the hub does (health not ok)"]
    try:
        # the PM's items only: one routed to a reachable creator is that session's to ack, and a PM
        # ack would hide it from the creator's wait (docs/hub-pm.md "Who handles a pending item")
        items = hub.get("/pending", query={"for": "pm"}, timeout=HUB_SITE_TIMEOUT_S).get("items")
        items = items if isinstance(items, list) else []
    except Exception as e:
        return ["hub: server up on port %d, pending not asked (%s)" % (port, type(e).__name__)]
    lines = ["hub: server up on port %d, %d pending for the PM" % (port, len(items))]
    from kitlib.hubclient import codestale
    old = codestale.notice(health.get("code"), HUB_TOOL)      # never raises; None: current or no field
    if old:
        lines.append("hub: WARN " + old)
    if items:
        lines.append("hub: process the %d pending item(s): python \"%s\" pending --for pm, then "
                     "handle, ack or log each" % (len(items), HUB_TOOL))
    if stamp is not None:
        lines.extend(filed_digest(hub, stamp, now))
    lines.append(push_line(health, None if now is None else now.timestamp()))
    return lines


FILED_STAMP_NAME = "pm-start-last.json"
FILED_FALLBACK = datetime.timedelta(hours=24)
HUB_DONE_BY = "hub"   # a question's done_by when the hub marked it done (kitlib.hubsite.api)


def filed_stamp_file(load=None):
    """The PM-start stamp: pm-start-last.json beside the pm_watch state file (the `state_file` of
    the pm_watch config, else pmwatch.default_state_file). `load`: the pm_watch config reader
    (pmwatch.load_config; the checklist gives one read for both its users)."""
    from kitlib import pmwatch
    state = (load or pmwatch.load_config)().get("state_file") or pmwatch.default_state_file()
    return os.path.join(os.path.dirname(os.path.abspath(state)), FILED_STAMP_NAME)


def _read_stamp(path):
    """The time the stamp at `path` holds ({"at": ISO time with its offset}); None when the file
    is missing or unreadable or its time is not one."""
    try:
        with open(path, encoding="utf-8") as f:
            at = datetime.datetime.fromisoformat(json.load(f)["at"])
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None
    return at if at.tzinfo is not None else None


def _write_stamp(path, at):
    """Writes {"at": at} to `path`, replacing it whole; False when it cannot be written."""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"at": at.isoformat(timespec="seconds")}, f)
        os.replace(tmp, path)
    except OSError:
        return False
    return True


def filed_digest(hub, stamp, now=None):
    """The PM-start digest of the owner's answers filed into a record since the last PM start
    (docs/pm-start.md "Filed answers"): at most one line, and no push. `stamp` is the stamp file's
    path, or a function giving it (asked here, so a checklist whose hub is down reads no pm_watch
    config). The time since is the stamp's, or `now` less FILED_FALLBACK when the stamp is missing
    or unreadable; the stamp is rewritten with `now` once the hub has answered both asks, so a
    start whose ask failed leaves it for the next start. Two asks (GET /questions?status=filed and
    status=done, each &since=T): the questions whose filed_at is at or after T are counted, of
    the done ones only those the hub marked done once their asker had the answer (done_by `hub`,
    kitlib.hubsite.push "Done by the hub"), which the line counts apart; none is no line."""
    from kitlib.hubclient.client import HUB_SITE_TIMEOUT_S
    now = now or datetime.datetime.now(datetime.timezone.utc)
    try:
        path = stamp() if callable(stamp) else stamp
    except Exception as e:
        return ["hub: answers filed since the last start not counted (%s)" % type(e).__name__]
    since = _read_stamp(path) or now - FILED_FALLBACK
    text = since.isoformat(timespec="seconds")
    got = {}
    for status in ("filed", "done"):
        try:
            got[status] = hub.get("/questions", query={"status": status, "since": text},
                                  timeout=HUB_SITE_TIMEOUT_S).get("items")
        except Exception as e:
            return ["hub: answers filed since %s not asked (%s)" % (text, type(e).__name__)]
    _write_stamp(path, now)
    count = {"filed": 0, "done": 0}
    for status, items in got.items():
        for d in items if isinstance(items, list) else []:
            if status == "done" and (d or {}).get("done_by") != HUB_DONE_BY:
                continue
            try:
                at = datetime.datetime.fromisoformat((d or {}).get("filed_at"))
            except (TypeError, ValueError, AttributeError):
                continue
            if at.tzinfo is not None and at >= since:
                count[status] += 1
    total, done = count["filed"] + count["done"], count["done"]
    if not total:
        return []
    line = ("hub: %d answer(s) filed into records since %s, for your information: python \"%s\" "
            "questions --status filed --since %s" % (total, text, HUB_TOOL, text))
    if done:
        line += ("; %d of them marked done by the hub once their asker had them (done_by hub):"
                 " python \"%s\" questions --status done --since %s" % (done, HUB_TOOL, text))
    return [line]


HANDOFF_DEFAULT = "HANDOFF.md"
HANDOFF_STRAY = "pm-handoff*.md"


def handoff(cfg, globber=glob.glob, exists=os.path.isfile, pm_repo=None):
    """The PM's one hand-off file, edited in place (docs/pm-start.md "Hand-off file"): pm_start.handoff_file
    (default HANDOFF.md; a relative name is in the PM repository's work tree, `pm_repo`, default
    pm_memory_repo). Its line is "read first: <file>", or a line saying it is missing. Any pm-handoff*.md
    left in pm_start.memory_dir (when set) is one more line: merge it into the file and delete it."""
    name = cfg.get("handoff_file") or HANDOFF_DEFAULT
    if os.path.isabs(name):
        path = name
    else:
        top = (pm_repo or pm_memory_repo)(cfg)
        if not top:
            raise KeyError("handoff_file %s is relative and the PM repository is not found "
                           "(set pm_start.sessions_file, or an absolute pm_start.handoff_file)" % name)
        path = os.path.normpath(os.path.join(top, name))
    lines = ["read first: %s" % path] if exists(path) else [
        "no hand-off file %s: create it (the PM keeps one, edited in place)" % path]
    mem = cfg.get("memory_dir")
    stray = sorted(globber(os.path.join(mem, HANDOFF_STRAY))) if mem else []
    if stray:
        lines.append("hand-off notes belong in %s: merge and delete %s" % (path, ", ".join(stray)))
    return lines


def reminders(cfg, today, read=None):
    path = cfg.get("reminders_file")
    if not path:
        raise KeyError("reminders_file not configured")
    if read is None:
        read = pmconfig._read
    items = json.loads(read(path))
    out = []
    for it in sorted(items, key=lambda i: i["due"]):
        if it["due"] <= today.isoformat():
            out.append("reminder due %s: %s" % (it["due"], it["text"]))
    return out


def hub_toggles():
    """liveness's default toggles: (the owner's coordinator switches {key: bool}, why) from the
    loopback hub's GET settings (kitlib.hubclient.ownersettings.read); any error on the way, the
    hub key's settings included, is ({}, its class name): the checklist never fails on the hub."""
    try:
        from kitlib.hubclient import client as hubclient, ownersettings
        return ownersettings.read(hubclient.hub_client(hub_settings().port),
                                  hubclient.HUB_SITE_TIMEOUT_S)
    except Exception as e:      # noqa: BLE001 - the sessions.json answer stands, said so
        return {}, type(e).__name__


def liveness(cfg, procs, read=None, account=None, repos=None, load_repos=None, toggles=None):
    """The coordinator lines: one per sessions.json entry down by its effective autostart (the
    owner's hub switches applied first: `toggles()` -> (switches, why), default hub_toggles, asked
    only when an agent entry exists; with `why` set, a line says sessions.json alone was read),
    then the consultant lines."""
    from kitlib.hubclient import ownersettings
    path = cfg.get("sessions_file")
    if not path:
        raise KeyError("sessions_file not configured")
    if read is None:
        read = pmconfig._read
    sessions = json.loads(read(path))
    alive = lookup.live_session_names(procs)
    label = None
    out = []
    if any(isinstance(e, dict) and e.get("agent") and not k.startswith("_") for k, e in sessions.items()):
        got, why = (toggles or hub_toggles)()
        sessions = ownersettings.apply(sessions, got)
        if why:
            out.append("coordinator lines use sessions.json autostart: hub settings not read (%s)" % why)
    for key, e in lookup.down_entries(sessions, alive):
        if label is None:     # read once, and only when something is down
            from kitlib.launcher import accounts
            label = (account or current_account)()
            # an unidentified account is left to the launcher's pick-account
            label = "auto" if label == accounts.DEFAULT_LABEL else label
        out.append("coordinator %s (%s) is not running: launch.py start --session %s --account %s"
                   % (key, e["name"], key, label))
    return out + _consultants_missing(sessions, alive, repos, load_repos)


def _consultants_missing(sessions, alive, repos=None, load_repos=None):
    """One line per repository in sessions (an entry's "repo") with no live consultant-<repo> session
    (launch.py consultant names it so, kitlib.launcher.start.consultant). A repository with a
    consultant entry of its own is left to the coordinator lines above. The line names the repository's
    folder from launcher.repos (`repos`, launcher_repos by default, read only when a line is needed);
    a repository not there, or a read that fails, keeps the placeholder."""
    entries = [e for k, e in sessions.items() if not k.startswith("_") and isinstance(e, dict)]
    covered = {e.get("repo") for e in entries if str(e.get("agent") or "").endswith("consultant")}
    out = []
    folders = None
    for repo in sorted({e["repo"] for e in entries if isinstance(e.get("repo"), str) and e["repo"]}, key=str.lower):
        slug = rulebook.normal(repo)     # the --repo kitlib.launcher.start.consultant_repo gives
        if repo not in covered and "consultant-" + slug not in alive:
            if folders is None:
                try:
                    folders = (load_repos or launcher_repos)() if repos is None else repos
                except Exception:
                    folders = {}
            out.append("consultant-%s is not running: launch.py consultant --repo %s --repo-path %s"
                       % (slug, slug, folders.get(repo) or "<its checkout>"))
    return out


FETCH_TIMEOUT = 3     # seconds: the kit_sync fetch must not hold the session start up
REMOTE, MAIN = "origin", "main"


def pm_data_settings():
    """The machine config's pm_data settings dict, or None when unset (kitlib.config.pmdata.machine_settings)."""
    from kitlib.config import pmdata
    return pmdata.machine_settings()


# git's markers of an operation in progress besides a merge, with the phrase for the refusal line.
_OPERATIONS = (("CHERRY_PICK_HEAD", "a cherry-pick is in progress"),
               ("REVERT_HEAD", "a revert is in progress"),
               ("rebase-merge", "a rebase is in progress"),
               ("rebase-apply", "a rebase or am is in progress"))


def _git_paths(kit, names):
    """([absolute path of git's own file for each of `names` in the work tree at `kit`, None where git
    gave none], why): one `git rev-parse --git-path` for all (kitlib.git.repo.git_path asks for one)."""
    from kitlib.git import cmd as gitcmd, repo
    args = ["rev-parse", "--path-format=absolute"] + [a for n in names for a in ("--git-path", n)]
    out, why = gitcmd.run_text(args, repo.existing_dir(kit))
    found = out.split("\n") if out else []
    if len(found) != len(names):
        return [None] * len(names), why or "git rev-parse --git-path printed nothing"
    return [os.path.normpath(f) if f else None for f in found], None


def kit_sync(settings):
    """Lines for the kit-currency check (docs/pm-data-branch.md "Session start: keep the kit current").

    `settings` is the pm_data dict; None gives no line. The kit checkout is the main checkout of the
    repository holding settings["path"]. It is left alone, with one line saying why, when it is not
    on main, has a merge, cherry-pick, revert or rebase in progress, is not clean or the landing lock is held. Otherwise origin's
    main is fetched (explicit refspec, FETCH_TIMEOUT) and local main is fast-forwarded when it is
    behind; a diverged main is reported, never merged. No config, rebase, reset or force."""
    if not settings:
        return []
    from kitlib.git import cmd as gitcmd, refs, repo
    from kitlib.records import landing
    kit = repo.main_checkout_toplevel(settings["path"])
    if not kit:
        return ["kit not updated: no git checkout found for %s" % settings["path"]]
    branch, why = refs.current_branch(kit)
    if branch is None:
        return ["kit not updated: cannot read the kit's branch: %s" % why]
    if branch != MAIN:
        return ["kit not updated: the kit checkout is on %s, not %s" % (branch or "a detached HEAD", MAIN)]
    merging, why = refs.merge_in_progress(kit)
    if merging is None:
        return ["kit not updated: cannot tell whether a merge is in progress: %s" % why]
    if merging:
        return ["kit not updated: a merge is in progress in the kit checkout"]
    paths, why = _git_paths(kit, [name for name, _ in _OPERATIONS])
    for (name, what), path in zip(_OPERATIONS, paths):
        if path is None:
            return ["kit not updated: cannot look for a cherry-pick, revert, rebase or am in progress: %s"
                    % (why or "git rev-parse --git-path printed an empty path")]
        if os.path.exists(path):
            return ["kit not updated: %s in the kit checkout" % what]
    clean, why = refs.is_clean(kit)
    if clean is None:
        return ["kit not updated: cannot read the kit's status: %s" % why]
    if not clean:
        return ["kit not updated: the kit checkout has uncommitted changes"]
    try:
        held = landing.LandingLock(kit).read()
    except landing.LockError as e:
        return ["kit not updated: the landing lock cannot be read: %s" % e]
    if held:
        return ["kit not updated: the landing lock is held (%s)" % landing.describe(held)]
    tracking = "refs/remotes/%s/%s" % (REMOTE, MAIN)
    _out, why = gitcmd.run(["fetch", "--no-tags", REMOTE, "refs/heads/%s:%s" % (MAIN, tracking)], kit,
                           timeout=FETCH_TIMEOUT)
    if _out is None:
        return ["kit not updated: %s" % why]
    current, why = refs.is_ancestor(tracking, "refs/heads/%s" % MAIN, kit)
    if current is None:
        return ["kit not updated: %s" % why]
    if current:
        return []
    behind, why = refs.is_ancestor("refs/heads/%s" % MAIN, tracking, kit)
    if behind is None:
        return ["kit not updated: %s" % why]
    if not behind:
        return ["kit main has diverged from %s/%s; not merged" % (REMOTE, MAIN)]
    _out, why = gitcmd.run(["merge", "--ff-only", tracking], kit)
    if _out is None:
        return ["kit not updated: %s" % why]
    sha, why = refs.resolve("refs/heads/%s" % MAIN, kit)
    return ["kit updated to %s" % (sha or "?")[:9]]


def launcher_repos():
    """{name: folder} of the machine config's launcher.repos (kitlib.launcher.settings)."""
    from kitlib.launcher import settings
    return settings.load().repos


def pm_memory_repo(cfg, top_of=None):
    """The work tree of the PM's own repository (the one holding sessions_file): its own toplevel, so a
    PM repository that is a linked worktree of another repository is that worktree, not the other's main
    checkout. None when sessions_file is not set or not there, or git cannot place it. `top_of` is
    kitlib.git.repo.toplevel (a path to `(top, why)`) unless given."""
    path = cfg.get("sessions_file")
    if not path or not os.path.isfile(path):
        return None
    if top_of is None:
        from kitlib.git.repo import toplevel as top_of
    return top_of(os.path.dirname(os.path.abspath(path)))[0]


def _same_folder(a, b):
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def _pm_memory_folder(top):
    """The memory folder the PM repository's settings name: its autoMemoryDirectory when it is there
    (the kit's value or one the owner chose), else the kit's value for it (kitlib.machinesetup.memory.wanted).
    Looked up at call time, so a test can replace either reader."""
    from kitlib.machinesetup import memory as kmemory
    m = kmemory.survey(top)
    if m.state in (kmemory.OK, kmemory.OTHER):
        return m.value
    return m.want or kmemory.wanted(top)


def memory(cfg, repos=None, check=None, pm_repo=None, folder=None, load_repos=None):
    """The agent memory folder (kitlib.machinesetup.memory; docs/pm-start.md): one line per repository in
    launcher.repos, and for the PM's own repository, whose .claude/settings.json has no
    autoMemoryDirectory (an owner step: the command that adds it) or cannot be read; then one line
    when pm_start.memory_dir is not the folder the PM repository's settings name (`folder`, default
    _pm_memory_folder: a value the owner chose is the one compared). None when all match. A folder
    that is not there, or a check that raises, is that repo's own "could not check memory" line."""
    from kitlib.machinesetup import memory as kmemory
    if check is None:
        check = kmemory.problem_line
    folder = folder or _pm_memory_folder
    repos = (load_repos or launcher_repos)() if repos is None else repos
    lines = []
    for name in sorted(repos):
        path = repos[name]
        if not os.path.isdir(path):
            lines.append("could not check memory (%s): no repository folder %s" % (name, path))
            continue
        try:
            line = check(path, label=name)
        except Exception as e:
            line = "could not check memory (%s): %s: %s" % (name, type(e).__name__, e)
        if line:
            lines.append(line)
    top = (pm_repo or pm_memory_repo)(cfg)
    if not top:
        return lines
    if not any(_same_folder(top, p) for p in repos.values()):     # a launcher repo has its line already
        try:
            line = check(top, label="PM repo")
        except Exception as e:
            line = "could not check memory (PM repo): %s: %s" % (type(e).__name__, e)
        if line:
            lines.append(line)
    try:
        want = folder(top)
    except Exception as e:
        lines.append("could not check pm_start.memory_dir: %s: %s" % (type(e).__name__, e))
        return lines
    have = cfg.get("memory_dir")
    if want and not (have and _same_folder(have, want)):
        lines.append("pm_start.memory_dir %s; the PM repo's memory folder is %s: set pm_start.memory_dir to %s"
                     % ("is %s" % have if have else "is not set", want, want))
    return lines


def allow_rules(cfg, repos=None, pm_repo=None, settings=None, load_repos=None, load_settings=None):
    """Permission rules naming a plugin export other than the current one (kitlib.allowrules;
    docs/pm-start.md "Allow rules"): for each repository in launcher.repos and the PM's own, one
    line per settings file (.claude/settings.local.json, .claude/settings.json) and state (gone,
    not current), with the command that prints the land lines to paste (any other rule's hash the
    owner changes by hand). None when every rule names the
    current export. Nothing is read when there is no repository; a loader (`settings`, default
    plugin_settings) that gives None checks nothing."""
    from kitlib import allowrules, kitroot
    from kitlib.pluginsource import layout as plugin_layout
    from kitlib.machinesetup import memory as kmemory
    repos = (load_repos or launcher_repos)() if repos is None else repos
    targets = [(name, repos[name]) for name in sorted(repos)]
    top = (pm_repo or pm_memory_repo)(cfg)
    if top and not any(_same_folder(top, p) for p in repos.values()):
        targets.append(("PM repo", top))
    if not targets:
        return []
    s = (load_settings or plugin_settings)() if settings is None else settings
    if s is None:
        return []
    root = s.export_dir
    current = plugin_layout.current_folder(root)
    lines = []
    for label, path in targets:
        if not os.path.isdir(path):
            lines.append("could not check allow_rules (%s): no repository folder %s" % (label, path))
            continue
        for rel, f in ((kmemory.local_rel(), kmemory.local_path(path)),
                       (kmemory.settings_rel(), kmemory.settings_path(path))):
            try:
                found = allowrules.named_exports(f, root) or {}
            except (OSError, ValueError) as e:
                lines.append("could not check allow_rules (%s): %s: %s" % (label, rel, e))
                continue
            by_state = {}
            for folder in sorted(found):
                state = allowrules.export_state(root, folder, current)
                if state != allowrules.CURRENT:
                    by_state.setdefault(state, []).append(folder)
            for state in (allowrules.GONE, allowrules.NOT_CURRENT):
                if state in by_state:
                    folders = by_state[state]
                    lines.append("allow rules (%s): %s names plugin export %s (%s) in %d rule(s); the current "
                                 "export is %s: %s prints the land lines to paste; any other rule naming the "
                                 "old export needs its hash changed by hand (owner)"
                                 % (label, rel, ", ".join(folders), state, sum(found[x] for x in folders),
                                    current or "none", kitroot.command("allow_rules", path)))
    return lines


def repo_prep(repos=None, prep=None, load_repos=None):
    """The first-use repo prep (kitlib.worktree.prep.run; docs/new-worktree.md "First-use prep") of each
    repository in launcher.repos, the repositories the kit's workers make worktrees in: its lines,
    none for a repository already prepared. A folder that is not there is that repo's own "could
    not prep" line; prep never raises."""
    if prep is None:
        from kitlib.worktree import prep as gitprep
        prep = gitprep.run
    repos = (load_repos or launcher_repos)() if repos is None else repos
    lines = []
    for name in sorted(repos):
        path = repos[name]
        if not os.path.isdir(path):
            lines.append("could not prep %s: no repository folder %s" % (name, path))
            continue
        lines.extend(prep(path))
    return lines


def plugin_settings():
    """The machine config's plugin Settings (kitlib.pluginsource.layout.load)."""
    from kitlib.pluginsource import layout as plugin_layout
    return plugin_layout.load()


def plugin_current(settings=None, kit=None, folders=None, load_settings=None):
    """Lines when the pm-kit plugin export is missing or behind the kit's
    refs/remotes/<remote>/main (which kit_sync, just before, has fetched), an account folder is not
    migrated, or one's last refresh failed (kitlib.pluginsource.state.current_lines; docs/plugin-source.md
    "Behind warnings"). None for `settings` reads the machine config; a loader that gives None
    checks nothing. None for `folders`: this machine's account folders, and the marketplace check
    reads the machine's managed settings file too (kitlib.machinesetup.extras Host.managed_path)."""
    from kitlib.pluginsource import layout as plugin_layout, state as plugin_state

    def machine_managed():          # called inside current_lines' check, so a failure is its line
        from kitlib.machinesetup.extras import Host
        return Host().managed_path()
    s = (load_settings or plugin_settings)() if settings is None else settings
    if s is None:
        return []
    return plugin_state.current_lines(kit or plugin_layout.kit_root(), s, folders=folders,
                                      managed=machine_managed if folders is None else None)


def plugin_enabled(settings=None, folders=None, load_settings=None, packs=None):
    """One line naming the account folders whose settings.json does not enable the pm-kit plugin
    (enabledPlugins["pm-kit@pm-kit"] absent), with the machine setup command that installs it
    (docs/machine-setup.md "Default mode"); false is the owner's choice and is silent. A line of its
    own names, for each pack plugin, the folders whose core is enabled but whose settings.json has no
    entry for the pack (docs/content.md "Packs"; false is again the owner's choice). A settings.json
    that is not a JSON object is its own "could not check" line. None for `settings` reads the machine
    config (plugin_settings); a loader that gives None checks nothing. None for `folders`: this
    machine's account folders (kitlib.pluginsource.state.account_folders). None for `packs`: the pack
    plugin ids the export's marketplace lists (kitlib.pluginsource.refresh.pack_ids), so a pack is
    named only once the export can install it."""
    from kitlib.pluginsource import layout as plugin_layout, state as plugin_state, refresh as plugin_refresh
    from kitlib.host import registry
    from kitlib.machinesetup import plugin
    s = (load_settings or plugin_settings)() if settings is None else settings
    if s is None:
        return []
    ids = plugin_refresh.pack_ids(s.export_dir) if packs is None else packs
    setup = 'python "%s/tools/machine_setup.py" --apply (docs/machine-setup.md "Default mode")' % (
        plugin_layout.live_root().replace("\\", "/"))
    lines, absent, pack_absent = [], [], {pid: [] for pid in ids}
    for d in plugin_state.account_folders() if folders is None else folders:
        path = os.path.join(d, "settings.json")
        have = plugin.enabled(path, registry.PLUGIN_ID)
        if have is None:
            lines.append("could not check the pm-kit plugin in %s: its settings.json is not a JSON object" % d)
        elif have is plugin.ABSENT:
            absent.append(d)
        elif have is True:
            for pid in ids:
                if plugin.enabled(path, pid) is plugin.ABSENT:
                    pack_absent[pid].append(d)
    lines[:0] = ['pm-kit pack plugin %s: not enabled in %s: %s' % (pid, ", ".join(ds), setup)
                 for pid, ds in pack_absent.items() if ds]
    if absent:
        lines.insert(0, 'pm-kit plugin: not enabled in %s: %s' % (", ".join(absent), setup))
    return lines


AGENT_TEMP_ENV = "AGENT_TEMP"
AGENT_TEMP_TASK = "agent-temp-sweep"


def agent_temp_env():
    """AGENT_TEMP from this process's environment, else the user environment in the registry
    (kitlib.config.user.user_env: a variable machine_setup.py set after this session started)."""
    v = os.environ.get(AGENT_TEMP_ENV)
    if v:
        return v
    from kitlib.config.user import user_env
    return user_env(AGENT_TEMP_ENV)


def agent_temp_sweep_key():
    """The machine config's agent_temp_sweep value (kitlib.config.user.user_config), or None."""
    return kuser.user_config().get("agent_temp_sweep")


def agent_temp_task_exists(name=AGENT_TEMP_TASK):
    """Whether the scheduled task `name` is registered (kitlib.schedtask.read.task_registered,
    TIMEOUT seconds): False only when schtasks says it does not exist; RuntimeError or OSError when
    schtasks fails another way (access denied, a timeout) or cannot be run."""
    from kitlib.schedtask.read import task_registered
    return task_registered(name, listing.TIMEOUT)


def agent_temp_lines(env=None, sweep_key=None, task_exists=None):
    """Warnings for the agents' temp folder set-up (docs/machine-setup.md "Agent temp init"): AGENT_TEMP
    unset, the machine config without agent_temp_sweep, the sweep task not registered. None when all
    three are in place. A task check that fails is its own "could not check the agent temp sweep task"
    line, after the other two; a failing env or config reader is the checklist's "could not check
    agent_temp" line."""
    env, sweep_key = env or agent_temp_env, sweep_key or agent_temp_sweep_key
    task_exists = task_exists or agent_temp_task_exists
    lines = []
    if not env():
        lines.append("%s is not set (machine_setup.py plans it)" % AGENT_TEMP_ENV)
    if not sweep_key():
        lines.append("agent_temp_sweep is not set in the machine config (machine_setup.py plans it)")
    try:
        there = task_exists(AGENT_TEMP_TASK)
    except Exception as e:      # access denied, a timeout, no schtasks: unknown, never "not registered"
        lines.append("could not check the agent temp sweep task %s: %s: %s"
                     % (AGENT_TEMP_TASK, type(e).__name__, e))
        return lines
    if not there:
        lines.append("agent temp sweep task %s is not registered (machine_setup.py --apply registers it, "
                     "the owner's act)" % AGENT_TEMP_TASK)
    return lines


def _cdrive_items(get, realpath):
    """(label, path or None, env var that moves it) for each folder the C: drive warning covers; `get`
    reads one environment variable, `realpath` resolves links (the Claude folder may be a junction to
    another drive). A default that needs an unset base variable is None."""
    from kitlib.launcher.accounts import CONFIG_DIR_ENV     # the host's config folder variable and default
    from kitlib.launcher.settings import DEFAULT_FOLDER
    local, home = get("LOCALAPPDATA"), get("USERPROFILE")

    def under(base, *parts):
        return os.path.join(base, *parts) if base else None
    config = get(CONFIG_DIR_ENV) or under(home, DEFAULT_FOLDER)
    config = realpath(config) if config else None
    return [
        ("TEMP", get("TEMP"), "TEMP"),
        ("TMP", get("TMP"), "TMP"),
        ("pip cache", get("PIP_CACHE_DIR") or under(local, "pip", "Cache"), "PIP_CACHE_DIR"),
        ("npm cache", get("npm_config_cache") or under(local, "npm-cache"), "npm_config_cache"),
        ("nuget packages", get("NUGET_PACKAGES") or under(home, ".nuget", "packages"), "NUGET_PACKAGES"),
        ("nuget http cache", get("NUGET_HTTP_CACHE_PATH") or under(local, "NuGet", "v3-cache"),
         "NUGET_HTTP_CACHE_PATH"),
        ("dotnet CLI home", get("DOTNET_CLI_HOME"), "DOTNET_CLI_HOME"),
        ("gradle home", get("GRADLE_USER_HOME") or under(home, ".gradle"), "GRADLE_USER_HOME"),
        ("uv cache", get("UV_CACHE_DIR") or under(local, "uv", "cache"), "UV_CACHE_DIR"),
        ("agent transcripts", under(config, "projects"), CONFIG_DIR_ENV),
    ]


def cdrive_lines(environ=None, realpath=None):
    """One warning line naming each of TEMP, TMP, the pip, npm, nuget and dotnet tool caches and the
    Claude transcript folder (CLAUDE_CONFIG_DIR, else ~/.claude, projects/) that resolves to the C:
    drive, with the variable that would move it; none when nothing is on C:. Also the nuget http
    cache, gradle home and uv cache. Reads this process's environment only (`environ`, default
    os.environ; never the machine-scope TEMP of system services) and runs no subprocess, no `npm
    config get`. The Claude folder is resolved through links (`realpath`, default os.path.realpath).
    A relative or unset path is skipped (its drive is unknown)."""
    from kitlib.launcher.accounts import CONFIG_DIR_ENV
    env = {k.upper(): v for k, v in (os.environ if environ is None else environ).items()}
    hits = []
    for label, path, var in _cdrive_items(lambda k: env.get(k.upper()), realpath or os.path.realpath):
        if path and os.path.splitdrive(os.path.normpath(path))[0].upper() == "C:":
            # the Claude folder variable already set: move the folder it names; unset: set it
            if var == CONFIG_DIR_ENV and env.get(var):
                hint = "move the folder %s names" % var
            else:
                hint = "set %s" % var
            hits.append("%s (%s; %s)" % (label, path, hint))
    return ["on the C: drive: " + ", ".join(hits)] if hits else []


def worktree_sweep_lines(repos=None, read=None, plugin=None, load_repos=None):
    """One line per repository in launcher.repos whose `<repo>-worktree-sweep` task is missing, or
    runs from a removed plugin export (kitlib.machinesetup.worktreesweep, docs/machine-setup.md
    "Extras"); none when every task is current. A task list that cannot be read is one "could not
    check" line; a repository that cannot be read is its own; repositories that take one task name
    (machine setup registers it for none) are one line naming each. `read`: the task list
    (kitlib.schedtask.read.read_tasks); `plugin`: the plugin Settings, None or a raising loader checks
    presence only."""
    from kitlib.machinesetup import worktreesweep
    from kitlib.worktree.task import task_name
    repos = (load_repos or launcher_repos)() if repos is None else repos
    if not repos:
        return []
    try:
        tasks = (read or taskread.read_tasks)()
    except Exception as e:      # access denied, a timeout, no schtasks: unknown, never "not registered"
        return ["could not check the worktree sweep tasks: %s: %s" % (type(e).__name__, e)]
    try:
        s = (plugin or plugin_settings)()
    except Exception:           # the plugin_current check names a bad plugin config
        s = None
    export = s.export_dir if s is not None else None
    lines, resolved = [], []
    for label in sorted(repos):
        try:
            if not os.path.isdir(repos[label]):
                raise OSError("no repository folder %s" % repos[label])
            main, name = worktreesweep.repo_task(repos[label])
        except Exception as e:
            lines.append("could not check the worktree sweep task (%s): %s: %s"
                         % (label, type(e).__name__, _failure_text(e)))
            continue
        resolved.append((label, os.path.normpath(main), name))
    for (label, _, name), group, shared in worktreesweep.by_task(resolved):
        name = task_name(name)
        if shared:
            lines.append("worktree sweep task %s is shared: %s take that one name, so machine_setup.py "
                         "registers it for none; give each its own repo.name in .kit.json"
                         % (name, worktreesweep.sharers(group)))
            continue
        have = worktreesweep.find(tasks, name)
        if have is None:
            lines.append("worktree sweep task %s (%s) is not registered: machine_setup.py --apply registers "
                         "it (the owner's act)" % (name, label))
            continue
        gone = worktreesweep.removed_export(have, export) if export else None
        if gone:
            lines.append("worktree sweep task %s (%s) runs from a removed plugin export %s: machine_setup.py "
                         "--apply registers it again (the owner's act)" % (name, label, gone))
    return lines


def _failure_text(e):
    """The reason in a "could not check" line: the exception's own text, with any rejected value
    taken out (_without_values) when it is a machine config refusal (kitlib.config or
    kitlib.config.pmdata), so a malformed pm_data value is named by key and rule and never shown."""
    from kitlib.config import pmdata
    from kitlib.config.types import ConfigError
    text = str(e)
    if isinstance(e, (ConfigError, pmdata.PmDataError)):
        text = _without_values(text)
    return text


def _user_config():
    """The machine config, None when it cannot be read (configcheck reports that)."""
    try:
        return kuser.user_config()
    except kuser.ConfigError:
        return None


def ledger_repo_files(machine):
    """`{repo: log file}` of the machine config `machine` (kitlib.ledger.files.of_config: a repo's
    own `rulings/<repo>.md` when its checkout has its rulebook, else `<ledger_dir>/<repo>.md`)."""
    found = ledger_files.of_config(machine)
    return found.repos if found is not None else {}


def rulebook_lines(machine, repo=None):
    """[the rulebook line] from the machine config `machine` (None: it cannot be read, which the
    line says apart from "nothing configured"): the rules folder, each rulebook
    present with its rule count, and the `tools/ledger.py rules` command to read them
    (`--repo REPO`, or `--all` without `repo`). Always one line: no ledger configured, or no
    rulebook in the folder, says so (docs/ledger.md "Rulebooks"). The rulebooks are loaded for
    their counts only; a parse error is `ledger.py check`'s to report."""
    cmd = kitroot.command("ledger") + (" rules --repo %s" % repo if repo else " rules --all")
    if machine is None:
        return ["rulebooks (standing rules): unknown - the machine config cannot be read (see the machine config line)"]
    found = ledger_files.of_config(machine)
    if found is None:
        return ["rulebooks (standing rules): none - no ledger_dir or ledger_path is set"]
    books, _ = rulebook.load(found.rules)
    if not books:
        return ["rulebooks (standing rules): none in %s" % ", ".join(found.rules)]
    counts = ", ".join("%s %d" % ("shared" if n == rulebook.SHARED else n, len(b.rules))
                       for n, b in books.items())
    return ["rulebooks (standing rules, read before deciding) in %s: %s rules; read with: %s"
            % (", ".join(found.rules), counts, cmd)]


def _once(fn):
    """`fn`, run on the first call only: later calls give its result, or raise its exception again."""
    box = []

    def get():
        if not box:
            try:
                box.append((True, fn()))
            except Exception as e:
                box.append((False, e))
        ok, value = box[0]
        if ok:
            return value
        raise value
    return get


def _watch_config():
    from kitlib import pmwatch
    return pmwatch.load_config()


def checklist(cfg, now=None, procs=None, check_only=False, **fakes):
    """The full session-start text. A failed check is one "could not check X: reason" line.
    `check_only` reads without changing state: no filed-answers stamp write and no kit_sync (its
    fetch and fast-forward of the kit checkout); the PM's own start leaves it off."""
    today = (now or datetime.datetime.now()).date()
    lines = []
    box = {}
    repos = {"repos": fakes["repos"]} if "repos" in fakes else {}
    # A read several checks make is made once, by the first check that needs it; a failure is raised
    # again to each check that asks, as its own. A check's own fake replaces the shared reader.
    load_repos = _once(lambda: launcher_repos())
    load_settings = _once(lambda: plugin_settings())
    load_tasks = _once(lambda: taskread.read_tasks())
    load_pm_top = _once(lambda: pm_memory_repo(cfg))
    load_watch = _once(lambda: _watch_config())

    def kw(name, default=None, **shared):
        return dict(shared, **fakes.get(name, {} if default is None else default))

    def procs_once():
        if "p" not in box:
            box["p"] = procs if procs is not None else listing.list_processes()
        return box["p"]

    checks = [
        ("standing", lambda: standing(cfg)),
        ("machine_config", lambda: configcheck.lines(**fakes.get("machine_config", {}))),
        ("eng_review", lambda: eng_review(cfg)),
        ("rulebooks", lambda: rulebook_lines(fakes["machine"] if "machine" in fakes else _user_config())),
        ("hub", lambda: hub_site(**dict({"stamp": None if check_only else lambda: filed_stamp_file(load_watch)},
                                                     **fakes.get("hub_site", {})))),
        ("handoff", lambda: handoff(cfg, **kw("handoff", pm_repo=lambda c: load_pm_top()))),
        ("reminders", lambda: reminders(cfg, today, **fakes.get("reminders", {}))),
        ("liveness", lambda: liveness(cfg, procs_once(), **kw("liveness", load_repos=load_repos))),
        ("kit_sync", lambda: [] if check_only else kit_sync(fakes.get("pm_data", pm_data_settings)())),
        ("plugin_current", lambda: plugin_current(**kw("plugin_current", load_settings=load_settings))),
        # A plugin_current fake's settings and folders stand for this check's too.
        ("plugin_enabled", lambda: plugin_enabled(**kw("plugin_enabled", {
            k: v for k, v in fakes.get("plugin_current", {}).items() if k in ("settings", "folders")},
            load_settings=load_settings))),
        # A repos fake stands for launcher.repos in each check that reads it.
        ("memory", lambda: memory(cfg, **kw("memory", repos, load_repos=load_repos, pm_repo=lambda c: load_pm_top()))),
        ("allow_rules", lambda: allow_rules(cfg, **kw("allow_rules", repos, load_repos=load_repos, load_settings=load_settings,
                                                 pm_repo=lambda c: load_pm_top()))),
        ("repo_prep", lambda: repo_prep(**kw("repo_prep", load_repos=load_repos))),
        ("agent_temp", lambda: agent_temp_lines(**fakes.get("agent_temp", {}))),
        ("cdrive", lambda: cdrive_lines(**fakes.get("cdrive", {}))),
        ("worktree_sweep", lambda: worktree_sweep_lines(**kw("worktree_sweep", repos, load_repos=load_repos, read=load_tasks,
                                                          plugin=load_settings))),
        ("console_tasks", lambda: consoletasks.check(cfg, **kw("console_tasks", read=load_tasks))),
        ("foreground_lock", lambda: fglock.check(cfg, **fakes.get("foreground_lock", {}))),
    ]
    for name, fn in checks:
        try:
            lines.extend(fn())
        except Exception as e:
            lines.append("could not check %s: %s: %s" % (name, type(e).__name__, _failure_text(e)))
    return "PM session start checklist:\n" + "\n".join("- " + l for l in lines)
