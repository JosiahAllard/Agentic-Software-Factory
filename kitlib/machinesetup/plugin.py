"""The kit plugin, enabled per account in the default mode (docs/machine-setup.md "Default mode").
survey is the default host's (Claude) step; survey_hosts runs it and notes every other registered
host that machine setup does not install yet (installer).

The plugin's source is the export of the kit's pushed main (docs/plugin-source.md), never the kit
checkout. For each config folder, enabledPlugins["pm-kit@pm-kit"] in its settings.json and the
export's state.json decide: true and recorded as migrated is nothing to do; false (the owner turned
it off) or any other value is a note and is left alone; absent, or true but installed some other
way (from the kit checkout, as before the export), is one change.

Those changes follow tools/plugin_refresh.py --migrate --apply: first one change that makes the
export (kitlib.pluginsource.refresh.ensure_export: it runs no claude, and refuses when the kit has not
fetched its remote's main), then per folder kitlib.pluginsource.refresh.refresh with migrate, which runs
`claude plugin marketplace remove pm-kit` (its failure tolerated), `marketplace add <export root>`
and `install pm-kit@pm-kit -s user` through kitlib.launcher.accounts.Runner (CLAUDE_CONFIG_DIR set
to the folder, removed for ~/.claude) and records the folder as migrated. The CLI may rewrite other
keys of settings.json, so each folder's change copies settings.json to a .bak first, and then checks
enabledPlugins is true. With no `claude` on PATH each folder's change becomes a note giving the
migrate command.

Only folders in the refresh set (kitlib.launcher.accounts.account_folders) are installed: a
--config-dir folder outside it would never be updated by tools/plugin_refresh.py or pm_start, so it
is a note giving the hand commands, and the export change is still made for them.

Each pack plugin (registry.plugin_ids past the core; docs/content.md "Packs") follows the core:
the migrate installs it too (kitlib.pluginsource.refresh.pack_steps), unless its enabledPlugins
entry is false or any other value but true, which is a note and left alone (an install writes it
true). A refresh-set folder whose core is enabled and migrated but whose install record lacks a
pack the export's marketplace lists gets one change of its own (_install_packs: a refresh of that
folder, which installs it).

After the installs, each refresh-set folder whose plugin is enabled (before this run, or by its
install change) gets one more change (_plan_settings, edit_settings): the kit plugin's MCP tools' allow
rules and the drop of the kit SessionStart entries the plugin also runs (settings.plugin_edit),
re-read and recomputed on the file the CLI left, with its own .bak.
"""
import difflib
import json
import os

from kitlib.host import registry

from . import settings
from .common import free_name

ABSENT = object()


def enabled(path, pid):
    """enabledPlugins[pid] in the settings.json at `path`: ABSENT when the file or the key is not
    there, None when the file cannot be read as a JSON object (the settings step refuses it)."""
    if not os.path.isfile(path):
        return ABSENT
    try:
        with open(path, 'rb') as f:
            data = json.loads(f.read().decode('utf-8-sig'))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    ep = data.get('enabledPlugins')
    return ep.get(pid, ABSENT) if isinstance(ep, dict) else ABSENT


def survey(plan, ctx):
    from kitlib.pluginsource import (
        layout as plugin_layout, state as plugin_state, refresh as plugin_refresh)
    from kitlib.config import ConfigError
    pid = registry.PLUGIN_ID
    candidates = []
    for d in ctx.config_dirs:
        path = os.path.join(d, 'settings.json')
        have = enabled(path, pid)
        if have is None:
            continue
        if have is not ABSENT and have is not True:
            plan.note('plugin', '%s: enabledPlugins["%s"] is %s; left as is' % (path, pid, json.dumps(have)))
            continue
        candidates.append((d, path, have))
    if not candidates:
        return
    try:
        s = plugin_layout.load(ctx.home, kit=ctx.kit)
        state = plugin_state.read_state(s.export_dir)
    except (plugin_layout.RefreshError, plugin_layout.StateError, ConfigError, OSError) as e:
        plan.refuse('the plugin export (docs/plugin-source.md): %s' % e)
        return
    candidates, outside = _split(candidates, ctx.home)
    for d in outside:
        plan.note('plugin', _outside_note(d, s.export_dir))
    todo, pack_todo = [], []
    ids = plugin_refresh.pack_ids(s.export_dir)
    for d, path, have in candidates:
        missing = _missing_packs(plan, d, path, ids)
        if have is True and plugin_state.migrated(state, d):
            if missing:
                pack_todo.append((d, path, missing))
            continue
        if have is True:
            plan.note('plugin', '%s: the kit plugin is enabled but was not installed from the export '
                                '(installed from the kit checkout, as before it); it is installed again '
                                'from the export. The old copy in its plugins cache is left: '
                                'docs/plugin-source.md "Migrating"' % d)
        todo.append((d, path))
    runner = ctx.host.plugin_runner(ctx.home) if todo or pack_todo else None
    if (todo or pack_todo) and (runner is None or not runner.available()):
        for d, path in todo:
            wait = '' if enabled(path, pid) is True else ('; the MCP tools\' allow rules and the kit '
                                                         'SessionStart hook drop wait for it')
            plan.note('plugin', '%s: the kit plugin is not enabled and no claude CLI is on PATH; once it '
                                'is, run %s%s' % (d, plugin_refresh.migrate_cmd(d), wait))
        cli = registry.default_profile().cli_program
        for d, path, missing in pack_todo:
            plan.note('plugin', '%s: the pack plugin %s is not installed and no %s CLI is on PATH; once '
                                'it is, run %s --folder "%s"' % (d, ', '.join(missing), cli, plugin_layout.refresh_cmd(), d))
        todo, pack_todo = [], []
    edits = [(d, path) for d, path, have in candidates if have is True or (d, path) in todo]
    if not todo and not pack_todo and not outside:   # an outside folder's hand steps need the export
        _plan_settings(plan, ctx, edits, pid)
        return
    sha, _why = plugin_layout.tracking_main(ctx.kit, s.remote)
    at = sha[:12] if sha else 'not fetched yet'
    plan.add('plugin', 'export %s/%s (%s here; the remote is read when it runs) into %s and point its '
                       'marketplace at it (kitlib.pluginsource.refresh.ensure_export; runs no claude; refused when '
                       'the kit checkout has not fetched that commit)' % (s.remote, plugin_layout.MAIN, at, s.export_dir),
             lambda: plugin_refresh.ensure_export(ctx.kit, s),
             undo='nothing to undo by hand: the export folder under %s is what tools/plugin_refresh.py '
                  'makes and prunes' % s.export_dir)
    for d, path in todo:
        bak = free_name('%s.machine-setup-%s-plugin.bak' % (path, ctx.today))
        env = 'CLAUDE_CONFIG_DIR unset' if _is_default(d, ctx.home) else 'CLAUDE_CONFIG_DIR=%s' % d
        steps = '; '.join('claude %s' % ' '.join(st) for st in plugin_refresh.migrate_steps(s.export_dir))
        plan.add('plugin', '%s: enable the kit plugin %s from the export (%s, the remove\'s failure '
                           'tolerated; %s; settings.json backed up first: %s)'
                           % (d, pid, steps, env, os.path.basename(bak)),
                 lambda d=d, path=path, bak=bak: _install(ctx, s, runner, d, path, pid, bak),
                 undo='copy "%s" over "%s"; to run it again: %s (it removes the marketplace first, its '
                      'failure tolerated)' % (bak, path, plugin_refresh.migrate_cmd(d)))
    for d, path, missing in pack_todo:
        bak = free_name('%s.machine-setup-%s-pack.bak' % (path, ctx.today))
        steps = '; '.join('%s plugin install %s -s user' % (registry.default_profile().cli_program, p)
                          for p in missing)
        plan.add('plugin', '%s: install the kit pack plugin %s from the export (a refresh of this folder: %s; '
                           'settings.json backed up first: %s)' % (d, ', '.join(missing), steps, os.path.basename(bak)),
                 lambda d=d, path=path, missing=missing, bak=bak: _install_packs(ctx, s, runner, d, path, missing, bak),
                 undo='copy "%s" over "%s"; to run it again: %s --folder "%s"'
                      % (bak, path, plugin_layout.refresh_cmd(), d))
    _plan_settings(plan, ctx, edits, pid)


def _missing_packs(plan, d, path, ids):
    """The pack plugin ids of `ids` (those the export's marketplace lists) account folder `d`
    (settings.json at `path`) should get: each one its install record lacks, past one its
    enabledPlugins entry sets to anything but true (a note, left alone: an install writes it true)."""
    from kitlib.launcher import accounts
    missing = []
    for pack in ids:
        have = enabled(path, pack)
        if have is not ABSENT and have is not True:
            if have is not None:
                plan.note('plugin', '%s: enabledPlugins["%s"] is %s; left as is' % (path, pack, json.dumps(have)))
            continue
        if accounts.installed_path(d, pack) is None:
            missing.append(pack)
    return missing


def owns_settings(d, path, ctx):
    """True when this step owns the kit SessionStart entries in `d`'s settings.json at `path`: `d` is
    in the refresh set and enabledPlugins[pm-kit] there is absent or true (the settings step then
    leaves them a twin note of its own)."""
    have = enabled(path, registry.PLUGIN_ID)
    if have is not ABSENT and have is not True:
        return False
    return bool(_split([(d, path, have)], ctx.home)[0])


def _plan_settings(plan, ctx, folders, pid):
    """Per folder of `folders` ((config folder, settings.json), each enabled before this run or by its
    install change), one change after the installs: settings.plugin_edit's allow rules and kit
    SessionStart drop (edit_settings, re-read when it runs). Nothing to change is no change; a
    symbolic or hard link is a note; a wrong-shaped permissions is a refusal; a kit SessionStart
    entry kept for its matcher (settings.plugin_edit) is a note."""
    for d, path in folders:
        data = {}
        raw = None
        if os.path.isfile(path):
            with open(path, 'rb') as f:
                raw = f.read()
            try:
                layout, data = settings.read(raw)
            except ValueError:
                continue                                             # the settings step refuses it
            if not isinstance(data, dict):
                continue
        else:
            layout = dict(settings.NEW_LAYOUT)
        try:
            new, added, dropped, kept = settings.plugin_edit(data, ctx.kit, ctx.home)
        except ValueError as e:
            plan.refuse('%s: %s' % (path, e))
            continue
        for name, matcher, missing in kept:
            plan.note('plugin', _kept_note(path, name, matcher, missing))
        if not added and not dropped:
            continue
        what = []
        if added:
            what.append('add %d allow rules for the kit plugin\'s MCP tools (%s)' % (len(added), ', '.join(added)))
        if dropped:
            what.append('remove %d kit %s entries the plugin runs (%s)'
                        % (len(dropped), settings.REPLACED_EVENT, '; '.join(sorted(set(dropped)))))
        shared = settings.shared_link(path)
        if shared:
            plan.note('plugin', '%s is %s; replacing it would split it from the file it shares, so by hand: '
                                '%s' % (path, shared, ' and '.join(what)))
            continue
        old_text = raw.decode('utf-8-sig') if raw is not None else ''
        new_text = settings.write(layout, new).decode('utf-8-sig')
        diff = [l.rstrip('\r\n') for l in difflib.unified_diff(
            old_text.splitlines(True), new_text.splitlines(True), path, path + ' (after)', n=1)]
        bak = free_name('%s.machine-setup-%s-plugin-settings.bak' % (path, ctx.today))
        plan.add('plugin', '%s: after the kit plugin is enabled, %s (recomputed on the file as it is then; '
                           'backup: %s)' % (path, ' and '.join(what), os.path.basename(bak)),
                 lambda path=path, bak=bak: edit_settings(ctx.kit, ctx.home, path, bak, pid),
                 undo='copy "%s" over "%s"' % (bak, path), detail=diff)


def _kept_note(path, name, matcher, missing):
    """The note for a kit SessionStart entry settings.plugin_edit keeps for its group's matcher."""
    shown = '(none: every source)' if matcher is None else '"%s"' % matcher
    if missing is None:
        why = 'is not a plain list of sources (a|b), so the kit plugin\'s is not known to cover it'
    else:
        why = 'also covers %s, which the kit plugin\'s does not' % ', '.join(missing)
    return ('%s: the kit %s entry %s stays: its matcher %s %s; on a source both cover it runs twice (the '
            'plugin\'s and this one), so narrow its matcher by hand to stop that'
            % (path, settings.REPLACED_EVENT, name, shown, why))


def edit_settings(kit, home, path, bak, pid):
    """The settings change _plan_settings planned, on settings.json at `path` as it is now (the CLI
    may have rewritten it): refused (RuntimeError, nothing written) unless it is a plain file holding
    a JSON object whose enabledPlugins[pid] is true; settings.plugin_edit's result is written through
    settings._write (`bak` first, then a replace), or nothing when it changes nothing."""
    if enabled(path, pid) is not True:
        raise RuntimeError('enabledPlugins["%s"] in %s is not true; the MCP tools\' allow rules and the kit '
                           '%s entries are left' % (pid, path, settings.REPLACED_EVENT))
    with open(path, 'rb') as f:
        raw = f.read()
    layout, data = settings.read(raw)
    new, added, dropped, _kept = settings.plugin_edit(data, kit, home)
    if not added and not dropped:
        return
    settings._write(path, raw, settings.write(layout, new), bak)


def _split(candidates, home):
    """(the candidates in the refresh set, the folders of the rest). The refresh set is
    kitlib.launcher.accounts.account_folders: the folders tools/plugin_refresh.py and pm_start
    keep up to date."""
    from kitlib.pluginsource import state as plugin_state
    from kitlib.launcher import accounts
    keys = set(plugin_state.folder_key(f) for f in accounts.account_folders(home))
    inside = [c for c in candidates if plugin_state.folder_key(c[0]) in keys]
    return inside, [c[0] for c in candidates if plugin_state.folder_key(c[0]) not in keys]


def _outside_note(d, root):
    from kitlib.pluginsource import refresh as plugin_refresh
    steps = '; '.join('claude %s' % ' '.join(st) for st in plugin_refresh.migrate_steps(root))
    update = '; '.join('claude %s' % ' '.join(st) for st in plugin_refresh.UPDATE_STEPS)
    return ('%s is outside the plugin refresh set (kitlib.launcher.accounts.account_folders: ~/.claude, '
            '~/.claude-* and the launcher\'s account and org folders), so tools/plugin_refresh.py and '
            'pm_start never install or update the kit plugin there and this step does not install it. '
            'By hand, after this run\'s export change, with CLAUDE_CONFIG_DIR=%s: %s (the remove may '
            'fail); after each kit update: %s' % (d, d, steps, update))


def _is_default(d, home):
    from kitlib.launcher import accounts
    return accounts.is_default(d, home)


def _backup(path, bak):
    if os.path.isfile(path):
        with open(path, 'rb') as f:
            raw = f.read()
        with open(bak, 'xb') as f:
            f.write(raw)


def _install_packs(ctx, s, runner, d, path, missing, bak):
    """The pack install change: a refresh of folder `d` (its pack_steps install each missing pack),
    settings.json copied to `bak` first; RuntimeError when it fails or leaves a pack not installed
    or not enabled."""
    from kitlib.launcher import accounts
    from kitlib.pluginsource import refresh as plugin_refresh
    _backup(path, bak)
    lines = []
    rc = plugin_refresh.refresh(ctx.kit, s, [d], lines.append, apply=True, runner=runner)
    if rc != 0:
        bad = [l for l in lines if l.startswith(('REFUSED', 'FAILED'))] or lines[-1:]
        raise RuntimeError('; '.join(bad) or 'the refresh exited %d' % rc)
    absent = [p for p in missing if accounts.installed_path(d, p) is None]
    if absent:
        raise RuntimeError('the refresh exited 0, but %s has no install record of %s' % (d, absent[0]))
    off = [p for p in missing if enabled(path, p) is not True]
    if off:
        raise RuntimeError('the refresh exited 0, but enabledPlugins["%s"] in %s is not true (does the '
                           'export list the pack?)' % (off[0], path))


def _install(ctx, s, runner, d, path, pid, bak):
    from kitlib.pluginsource import refresh as plugin_refresh
    _backup(path, bak)
    lines = []
    rc = plugin_refresh.refresh(ctx.kit, s, [d], lines.append, apply=True, migrate=True, runner=runner)
    if rc != 0:
        bad = [l for l in lines if l.startswith(('REFUSED', 'FAILED'))] or lines[-1:]
        raise RuntimeError('; '.join(bad) or 'the migrate exited %d' % rc)
    if enabled(path, pid) is not True:
        raise RuntimeError('claude exited 0, but enabledPlugins["%s"] in %s is not true' % (pid, path))


def installer(name):
    """The plugin install step for the hosts.json host `name`, or None. The default host's (the
    host whose account settings machine setup edits) is survey; no other host has one yet: Codex's
    plugin is a review template, not installed on any machine (its README, "Not verified": plugin
    loading, hook trust, cached paths). A host gains one here once a live install is verified."""
    from kitlib.host import registry
    return survey if name == registry.default() else None


def survey_hosts(plan, ctx):
    """The plugin step for every registered host (kitlib.host.registry), in hosts.json order; a
    host with no installer is a note naming its README."""
    from kitlib.host import registry
    for name in registry.names():
        install = installer(name)
        if install is not None:
            install(plan, ctx)
            continue
        plan.note('plugin', '%s: not installed. Machine setup installs no plugin for this host yet: '
                            'its files are review templates, not installed (hosts/%s/README.md)'
                  % (name, name))
