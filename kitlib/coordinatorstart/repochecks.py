"""kitlib.coordinatorstart.repochecks: the coordinator start's checks of its own repository, the
one its sessions entry names (`<repos_root>/<entry repo>`, as context() resolves it).

  memory(path, label)          the agent memory folder setting (kitlib.machinesetup.memory)
  allow_rules(path, label)     permission rules naming a plugin export other than the current one
                               (kitlib.allowrules; docs/allow-rules.md)
  worktree_sweep(path, label)  the repository's `<repo>-worktree-sweep` task: missing, or running
                               from a removed plugin export (kitlib.machinesetup.worktreesweep)
  CHECKS                       [(name, check)] in the order context() runs them

Each returns its lines, none when all is well. A check that raises is context()'s "could not
check <name>" line, its reason kitlib.config.types.failure_text (no rejected config value shown).
A repository folder that is not there is each check's own "could not check" line. Read only.
"""
import os

from kitlib.config import types as ktypes

ALLOW_LINE = ("allow rules (%s): %s names plugin export %s (%s) in %d rule(s); the current export is %s: "
              "%s prints the land lines to paste; any other rule naming the old export needs its hash "
              "changed by hand (owner)")


def _missing(name, label, path):
    return ["could not check %s (%s): no repository folder %s" % (name, label, path)]


def memory(path, label, check=None):
    """The repository's memory line (kitlib.machinesetup.memory.problem_line, `check`): its
    .claude/settings.json has no autoMemoryDirectory (the line names the command that adds it,
    an owner step) or cannot be read."""
    if not os.path.isdir(path):
        return _missing("memory", label, path)
    if check is None:
        from kitlib.machinesetup import memory as kmemory
        check = kmemory.problem_line
    line = check(path, label=label)
    return [line] if line else []


def allow_rules(path, label, settings=None):
    """One line per settings file of the repository (.claude/settings.local.json,
    .claude/settings.json) and state (gone, not current) where a permission rule names a plugin
    export other than the current one, with the command that prints the land lines to paste.
    `settings`: the plugin Settings (default kitlib.pluginsource.layout.load()); None checks
    nothing. A settings file that cannot be read is its own "could not check" line."""
    from kitlib import allowrules, kitroot
    from kitlib.machinesetup import memory as kmemory
    from kitlib.pluginsource import layout as plugin_layout
    if not os.path.isdir(path):
        return _missing("allow_rules", label, path)
    s = plugin_layout.load() if settings is None else settings
    if s is None:
        return []
    root = s.export_dir
    current = plugin_layout.current_folder(root)
    lines = []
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
                lines.append(ALLOW_LINE % (label, rel, ", ".join(folders), state,
                                           sum(found[x] for x in folders), current or "none",
                                           kitroot.command("allow_rules", path)))
    return lines


def worktree_sweep(path, label, read=None, plugin=None, repos=None):
    """One line when the repository's `<repo>-worktree-sweep` task (docs/machine-setup.md "Extras")
    is not registered, or runs from a removed plugin export; none when it is current. A task name
    another launcher repository's main checkout takes too is the "shared" line instead, naming each:
    machine setup registers that task for none (worktreesweep.by_task). A task list that cannot be
    read is one "could not check" line, as is a repository whose task name cannot be had. `read`:
    the task list (kitlib.schedtask.read.read_tasks); `plugin`: the plugin Settings loader (default
    kitlib.pluginsource.layout.load); one that gives None or raises checks presence only. `repos`:
    the launcher.repos loader, {label: folder} (default kitlib.launcher.settings); one that raises,
    and a repository it names that cannot be read, takes no part in the shared test."""
    from kitlib.machinesetup import worktreesweep
    from kitlib.pluginsource import layout as plugin_layout
    from kitlib.schedtask import read as taskread
    from kitlib.worktree.task import task_name
    try:
        if not os.path.isdir(path):
            raise OSError("no repository folder %s" % path)
        main, name = worktreesweep.repo_task(path)
    except Exception as e:
        return ["could not check the worktree sweep task (%s): %s: %s"
                % (label, type(e).__name__, ktypes.failure_text(e))]
    try:
        tasks = (read or taskread.read_tasks)()
    except Exception as e:      # access denied, a timeout, no schtasks: unknown, never "not registered"
        return ["could not check the worktree sweep task (%s): %s: %s" % (label, type(e).__name__, e)]
    try:
        s = (plugin or plugin_layout.load)()
    except Exception:           # a bad plugin config is the hub machine check's and allow_rules' to name
        s = None
    group = _sharing(label, os.path.normpath(main), name, repos)
    name = task_name(name)
    if group:
        return ["worktree sweep task %s is shared: %s take that one name, so machine_setup.py "
                "registers it for none; give each its own repo.name in .kit.json"
                % (name, worktreesweep.sharers(group))]
    have = worktreesweep.find(tasks, name)
    if have is None:
        return ["worktree sweep task %s (%s) is not registered: machine_setup.py --apply registers "
                "it (the owner's act)" % (name, label)]
    gone = worktreesweep.removed_export(have, s.export_dir) if s is not None else None
    if gone:
        return ["worktree sweep task %s (%s) runs from a removed plugin export %s: machine_setup.py "
                "--apply registers it again (the owner's act)" % (name, label, gone)]
    return []


def _launcher_repos():
    from kitlib.launcher import settings
    return settings.load().repos


def _sharing(label, main, name, repos=None):
    """The launcher repositories (worktreesweep.by_task entries) that take the task name of the
    repository at `main` from different main checkouts, that one included; [] when none does."""
    from kitlib.machinesetup import worktreesweep
    try:
        folders = (repos or _launcher_repos)()
    except Exception:           # a bad launcher config is the launcher's to name
        return []
    resolved = []
    for other in sorted(folders):
        try:
            m, n = worktreesweep.repo_task(folders[other])
        except Exception:       # that repository's own start names it
            continue
        resolved.append((other, os.path.normpath(m), n))
    own = os.path.normcase(main)
    if not any(os.path.normcase(m) == own for _, m, _ in resolved):
        resolved.append((label, main, name))
    for _entry, group, shared in worktreesweep.by_task(resolved):
        if any(os.path.normcase(m) == own for _, m, _ in group):
            return group if shared else []
    return []


CHECKS = (("memory", memory), ("allow_rules", allow_rules), ("worktree_sweep", worktree_sweep))
