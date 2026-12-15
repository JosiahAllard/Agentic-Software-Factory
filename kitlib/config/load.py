"""Reading a repository's `.kit.json` (from the PM kit's tools/_kit.py) and checking it whole.

`load(root)` reads the working tree; `load_at(root, rev)` reads what revision `rev` holds (a
landing or a pre-push check reads the BASE branch's config, never the branch's own). Either way
every section is read and checked at once and every problem is named in one ConfigError: a config
nobody could read never silently becomes "no config", and a misspelt section or key never
silently means "the default". A key written twice in one object refuses, and a section is read
only from `.kit.json` or a file it names: no tools/*.json is read because it exists (large-tools
audit pattern 6). One reader loads less: the backlog store's (`load(root, sections=...)` with
kitlib.backlog.store_live.STORE_SECTIONS) reads and checks only the sections it uses, so a file
another section names (a merge's conflict in tools/tool_tests.json) never stops it; a section it
did not read is a KeyError on that Config, never its defaults.

There is no environment override of the config path or the root (no env flag counts).

The file is optional, and every key in it an override (docs/kit-json.md "With no file"). Three
defaults are not fixed values: unset, `repo.main_branch` and `repo.name` are read from the
repository's git files (kitlib.git.defaults: `<remote>/HEAD`, then main or master; the remote's
URL, then the folder), each when the `repo` section is first asked for, once per Config; and
the owner rules' email (owner_rules) from the machine config's `owner_email`
(kitlib.config.user), read the first time the rules need an identity. A machine config that
cannot be read gives no owner email: every owner-only change is then refused, never allowed.
"""
import copy
import os
import re

from kitlib.git import cmd as gitcmd
from kitlib.git import defaults as gitdefaults
from kitlib.git import refs as gitrefs

from . import owner as ownermod
from . import schema
from . import user as kuser
from .types import ConfigError, check, is_note, parse_json

CONFIG_NAME = '.kit.json'
FIXED_MAIN = schema.SECTIONS['repo']['main_branch'].default   # guarded_mains
KIT_SECTIONS = ('repo', 'owner', 'hook', 'heavy', 'roles')
PLACEHOLDER = re.compile(r'\{([A-Za-z_]\w*)\}')
PLACEHOLDERS = ('python', 'root', 'base', 'here', 'tools')    # gate.py's substitution mapping
# "staging".suspects_cmd's: the gate's, and the two files the culprit hunt writes for it
# (kitlib.staging.culprit cmd_suspects).
SUSPECTS_PLACEHOLDERS = PLACEHOLDERS + ('tests_file', 'landings_file')
# "feeds".pins[].cmd's (kitlib.landing.pinbump apply): the interpreter, the worktree, the pin file.
PIN_PLACEHOLDERS = ('python', 'root', 'pin')
# Step keys about running a subprocess; a hook check is called, not run.
CMD_ONLY = ('cwd', 'daily_cmd', 'full_cmd', 'merged_args', 'ok_exits', 'promote_args', 'reuse',
            'staging_args', 'staging_pass', 'toolchain')


def _parse(text, where):
    data = parse_json(text, where)
    if not isinstance(data, dict):
        raise ConfigError('%s must hold a JSON object' % where)
    return data


def _read_file(path):
    """Text of `path`, or None when it does not exist. Any other failure raises ConfigError."""
    try:
        with open(path, encoding='utf-8-sig') as f:
            return f.read()
    except FileNotFoundError:
        return None
    except OSError as e:
        raise ConfigError('cannot read %s: %s' % (path, e))


def _git_show(root, rev, rel):
    """Text of `rev:rel`, or None when the revision does not hold that path."""
    why = gitrefs.bad_rev(rev)
    if why:
        raise ConfigError(why)
    r = gitcmd.call(['show', '%s:%s' % (rev, rel)], root)
    if r.rc == 0:
        return gitcmd.text(r.out).lstrip('﻿')
    err = (r.err or '').lower()
    if r.rc is not None and ('does not exist in' in err or 'exists on disk, but not in' in err):
        return None
    raise ConfigError('git show %s:%s failed: %s' % (rev, rel, r.err or 'exit %s' % r.rc))


def _gate_rules(gate, errs):
    """The gate's cross-field rules (PM kit gate.py validate_config): unique step names, known
    placeholders, contradictions. Built-in step names stay gate.py's to refuse.
    _build calls it only on a gate the schema passed; it still skips any value of the wrong type
    (the type check names it), so a wrongly typed gate is a ConfigError, never a TypeError."""
    seen = set()
    steps = gate.get('steps')
    for i, step in enumerate(steps if isinstance(steps, list) else ()):
        if not isinstance(step, dict):
            continue
        name = step.get('name')
        where = '"gate".steps[%d]' % i
        if isinstance(name, str):
            if name in seen:
                errs.append('%s: duplicate step name %r' % (where, name))
            seen.add(name)
        if step.get('always') and step.get('manual'):
            errs.append('%s: "always" and "manual" contradict each other' % where)
        if 'requires_strict' in step and 'requires' not in step:
            errs.append('%s: "requires_strict" needs "requires"' % where)
        if (step.get('cmd') is None) == (step.get('check') is None):
            errs.append('%s needs exactly one of "cmd" and "check"' % where)
        elif step.get('check') is not None:
            only = sorted(k for k in CMD_ONLY if k in step)
            if only:
                errs.append('%s: %s only apply to a "cmd" step' % (where, ', '.join(only)))
        if 'globs' not in step and not (step.get('always') or step.get('manual') or step.get('content')):
            errs.append('%s needs "globs" (or always, manual or content)' % where)
        requires = step.get('requires')
        requires = requires if isinstance(requires, list) else []
        argvs = [('cmd', step.get('cmd')), ('full_cmd', step.get('full_cmd')),
                 ('daily_cmd', step.get('daily_cmd')), ('merged_args', step.get('merged_args')),
                 ('promote_args', step.get('promote_args')),
                 ('staging_args', step.get('staging_args'))]
        argvs += [('requires', r) for r in requires if isinstance(r, list)]
        toolchain = step.get('toolchain')
        toolchain = toolchain if isinstance(toolchain, list) else []
        argvs += [('toolchain', t) for t in toolchain if isinstance(t, list)]
        if ('staging_args' in step) != ('staging_pass' in step):
            errs.append('%s: "staging_args" and "staging_pass" go together: a staging landing '
                        'judges a staging_args run by staging_pass alone' % where)
        if step.get('staging_landing') is False and 'staging_args' in step:
            errs.append('%s: "staging_landing" false and "staging_args" contradict each other: a '
                        'staging landing either skips the step or runs its staging_args' % where)
        if 'toolchain' in step:
            content = step.get('content')
            if not step.get('reuse'):
                errs.append('%s: "toolchain" needs "reuse": it only joins the reuse key' % where)
            if not (step.get('globs') or (isinstance(content, dict) and content.get('globs'))):
                errs.append('%s: "toolchain" needs "globs" or "content".globs: a step without '
                            'declared inputs is never keyed' % where)
            if any(isinstance(a, str) and '{base}' in a
                   for t in toolchain if isinstance(t, list) for a in t):
                errs.append('%s: "toolchain" cannot name {base}: its output must not depend on '
                            'the base' % where)
        for key, argv in argvs:
            _placeholders('%s "%s"' % (where, key), argv, PLACEHOLDERS, errs)
        for r in requires:
            if isinstance(r, str) and re.search(r'[\s/\\{]', r):
                errs.append('%s: "requires" %r must be a bare command name; a command with '
                            'arguments is a probe argv' % (where, r))
    smoke = gate.get('smoke_steps')
    off = {s.get('name') for s in (steps if isinstance(steps, list) else ())
           if isinstance(s, dict) and s.get('staging_landing') is False}
    for n in (smoke if isinstance(smoke, list) else ()):
        if isinstance(n, str) and n in off:
            errs.append('"gate".smoke_steps: %s sets "staging_landing" false: a smoke step runs at '
                        'every landing' % n)


def _placeholders(where, argv, known, errs):
    """Name each `{name}` in `argv` that `known` lacks, as one error of `where`."""
    unknown = sorted({u for arg in (argv if isinstance(argv, list) else ())
                      if isinstance(arg, str) for u in PLACEHOLDER.findall(arg)} - set(known))
    if unknown:
        errs.append('%s: unknown placeholder(s) %s' % (where, ', '.join(
            '{%s}' % u for u in unknown)))


def _staging_rules(staging, errs):
    """The cross-field rules of a type-checked "staging" section: suspects_cmd's placeholders."""
    if isinstance(staging, dict):
        _placeholders('"staging".suspects_cmd', staging.get('suspects_cmd'),
                      SUSPECTS_PLACEHOLDERS, errs)


def _feeds_rules(feeds, errs):
    """The cross-field rules of a type-checked "feeds" section: each published name once, each
    pinned feed and producer once, one path for a pin with no cmd, and cmd's placeholders."""
    if not isinstance(feeds, dict):
        return
    names = [e.get('name') for e in feeds.get('publish') or () if isinstance(e, dict)]
    for n in sorted({n for n in names if names.count(n) > 1}):
        errs.append('"feeds".publish names %s more than once' % n)
    seen = set()
    for i, e in enumerate(feeds.get('pins') or ()):
        if not isinstance(e, dict):
            continue
        where = '"feeds".pins[%d]' % i
        key = (e.get('feed'), e.get('from'))
        if key in seen:
            errs.append('%s: feed %s from %s is pinned more than once' % ((where,) + key))
        seen.add(key)
        if e.get('cmd') is None and len(e.get('paths') or ()) != 1:
            errs.append('%s: with no "cmd" the pin text replaces one file: "paths" must hold '
                        'exactly one path' % where)
        _placeholders('%s.cmd' % where, e.get('cmd'), PIN_PLACEHOLDERS, errs)


class Config(object):
    """A repository's checked kit configuration. `section(name)` is the section over its defaults
    (every schema key present, notes dropped); `raw(name)` is the section as written. `found` is
    False only when the reader answered that no `.kit.json` exists (a read that failed raised
    ConfigError instead), so it is the same read the sections came from. `home` is the home
    folder whose machine config gives the owner email when `owner.email` is unset (None: the
    user's); `machine`, when given, is a callable returning that machine config already read
    (the guard's Ctx.user, so a hook reads it once), used instead of reading it again.
    `retired`: the retired sections (schema.RETIRED_SECTIONS) and keys (schema.RETIRED) the file
    still writes, as `section` or `section.key`, sections first, in schema order: dropped unchecked, and said by the tool that loaded it (retired_warnings)."""

    def __init__(self, root, where, raw, files, found=True, home=None, machine=None, retired=()):
        self.root = root
        self.where = where
        self.found = found
        self.retired = tuple(retired)
        self.home = home
        self._machine = machine
        self._raw = raw          # name -> dict as written (absent sections are {})
        self._files = files      # name -> repo-relative file it came from, or None (inline/absent)
        self._derived = {}       # repo.main_branch, repo.name, the machine owner email, each read once
        self._held = ()          # branches guarded_mains also holds (load_at_fetched_staging)
        self._only = None        # the sections load(sections=...) read; None: every one

    def _read(self, name):
        """KeyError when `name` is a section this Config did not read (load's `sections`)."""
        if self._only is not None and name not in self._only:
            raise KeyError('%s: section "%s" was not read (load read only %s)'
                           % (self.where, name, ', '.join(sorted(self._only))))

    def raw(self, name):
        self._read(name)
        return copy.deepcopy(self._raw.get(name, {}))

    def has(self, name):
        """True when the section was written (inline or in a file `.kit.json` names)."""
        self._read(name)
        return name in self._files

    def section(self, name):
        if name not in schema.SECTIONS:
            raise KeyError('no such .kit.json section: %s' % name)
        self._read(name)
        raw = self._raw.get(name, {})
        if name in schema.OPAQUE or name in schema.MAPS:
            return {k: copy.deepcopy(v) for k, v in raw.items() if not is_note(k)}
        out = schema.defaults(name)
        out.update({k: copy.deepcopy(v) for k, v in raw.items() if not is_note(k) and v is not None})
        if name == 'repo':
            if raw.get('main_branch') is None:
                out['main_branch'] = self._derive('main_branch', lambda: gitdefaults.main_branch(
                    self.root, out['remote']))
            if not raw.get('name'):
                out['name'] = self._derive('name', lambda: gitdefaults.repo_name(self.root, out['remote']))
        return out

    def _derive(self, key, read):
        if key not in self._derived:
            self._derived[key] = read()
        return self._derived[key]

    def _machine_owner(self):
        """The machine config's owner_email, or None; None too when the machine config cannot
        be read (the owner rules then prove nothing: fail closed)."""
        def read():
            if self._machine is not None:
                m = self._machine() or {}
                if m.get('error'):              # Ctx.user's tolerant read of a broken config
                    return None
                value = m.get('owner_email')
                return value.strip().lower() if isinstance(value, str) and value.strip() else None
            try:
                return kuser.owner_email(self.home)
            except ConfigError:
                return None
        return self._derive('owner_email', read)

    def written(self, section, key):
        """The value `.kit.json` writes for `section`.`key`, or None when it writes none (a
        default, fixed or read from the repository, is not written)."""
        self._read(section)
        return copy.deepcopy(self._raw.get(section, {}).get(key))

    def section_file(self, name):
        """The repo-relative file a section lives in, or None when it is inline or absent."""
        self._read(name)
        return self._files.get(name)

    @property
    def repo(self):
        return self.section('repo')

    @property
    def main_branch(self):
        return self.repo['main_branch']

    def guarded_mains(self):
        """The branches the push rules (guard, pre-push) hold as main: main_branch, and, while
        `.kit.json` writes no main_branch, `main` too, the fixed default before it was read from
        the repository: `<remote>/HEAD` is local and any session can repoint it, so reading it
        never takes the protection off `main`. Also any branch load_at_fetched_staging kept."""
        main = self.main_branch
        out = [main]
        if self.written('repo', 'main_branch') is None and main != FIXED_MAIN:
            out.append(FIXED_MAIN)
        base = self.work_base
        if base not in out:     # the staging branch: held as main too (no delete, no forced push)
            out.append(base)
        return out + [b for b in self._held if b not in out]

    @property
    def work_base(self):
        """The branch work lands on and starts from: `"staging".branch` when written (and not
        the main branch itself), else main_branch. Callers read it through kitlib.config.work_base,
        never main_branch, wherever they mean the base work merges onto (docs/gate-landing.md
        "Staging branch")."""
        main = self.main_branch
        branch = self.written('staging', 'branch')
        return branch if branch and branch != main else main

    @property
    def staging_on(self):
        """True when the work base is a staging branch, not the main branch."""
        return self.work_base != self.main_branch

    @property
    def remote(self):
        return self.repo['remote']

    @property
    def push_block(self):
        return self.repo['push_block']

    @property
    def tools_dir(self):
        return self.repo['tools_dir']

    def owner(self):
        """The `owner` section over its defaults."""
        return self.section('owner')

    def owner_rules(self):
        """The owner rules; `owner.email` unset: the machine config's owner_email, read when
        the rules first need it."""
        owner = self.owner()
        return ownermod.from_section(owner, None if owner['email'] else self._machine_owner)

    def hook(self):
        """`{'module': name, 'options': {...}}` of the repo hook module, or None when no
        module is named. Options with no module are a ConfigError (load refuses them first)."""
        self._read('hook')
        h = self._raw.get('hook', {})
        if not h.get('module'):
            if h.get('options'):
                raise ConfigError('%s: "hook".options needs a "hook".module' % self.where)
            return None
        return {'module': h['module'], 'options': copy.deepcopy(h.get('options') or {})}


def _build(root, where, reader, home=None, machine=None, sections=None):
    """The checked Config; `sections` (None: all): read only those (load)."""
    text = reader(None)
    top = {} if text is None else _parse(text, where)
    errs = []
    bad = sorted(k for k in top if k not in schema.SECTIONS and k not in schema.RETIRED_SECTIONS
                 and not is_note(k))
    if bad:
        errs.append('%s: unknown section(s) %s (known: %s)'
                    % (where, ', '.join(bad), ', '.join(sorted(schema.SECTIONS))))
    raw, files = {}, {}
    retired = [k for k in schema.RETIRED_SECTIONS if k in top]
    for name in schema.SECTIONS:
        value, rel = None, None
        if sections is not None and name not in sections:
            continue
        if name in top:
            value = top[name]
            if isinstance(value, str) and name in schema.FILE_OK and value.strip():
                rel = value.strip().replace('\\', '/')
                if rel.startswith('/') or re.match(r'^[A-Za-z]:', rel) or '..' in rel.split('/'):
                    errs.append('%s: section "%s" names %s, which is not inside the repository'
                                % (where, name, rel))
                    continue
                body = reader(rel)
                if body is None:
                    errs.append('%s: section "%s" names %s, which does not exist' % (where, name, rel))
                    continue
                try:
                    value = _parse(body, rel)
                except ConfigError as e:
                    errs.append(str(e))
                    continue
            elif not isinstance(value, dict):
                errs.append('%s: section "%s" must be an object%s' % (
                    where, name, ' or a repo-relative .json path' if name in schema.FILE_OK else ''))
                continue
            files[name] = rel
        else:
            continue
        if isinstance(value, dict) and name in schema.RETIRED:
            retired += ['%s.%s' % (name, k) for k in schema.RETIRED[name] if k in value]
            value = {k: v for k, v in value.items() if k not in schema.RETIRED[name]}
        schema.section_type(name).check(value, '"%s"' % name, errs)
        raw[name] = value
    hook = raw.get('hook')
    if isinstance(hook, dict) and hook.get('options') and not hook.get('module'):
        errs.append('"hook".options needs a "hook".module')
    owner = raw.get('owner')
    if isinstance(owner, dict) and isinstance(owner.get('trailer'), str):
        why = ownermod.trailer_problem(owner['trailer'])
        if why:
            errs.append(why)
    if not errs:
        _staging_rules(raw.get('staging'), errs)
        _feeds_rules(raw.get('feeds'), errs)
    if isinstance(raw.get('gate'), dict) and not errs:     # cross-field rules walk checked types only
        _gate_rules(raw['gate'], errs)
        hooked = isinstance(hook, dict) and hook.get('module')
        checks = [s['name'] for s in raw['gate'].get('steps') or []
                  if isinstance(s, dict) and s.get('check') and isinstance(s.get('name'), str)]
        if checks and not hooked:
            errs.append('"gate": step(s) %s run a hook check, and no "hook".module is named'
                        % ', '.join(checks))
    if errs:
        raise ConfigError('%s: %s' % (where, '; '.join(errs)))
    cfg = Config(root, where, raw, files, found=text is not None, home=home, machine=machine,
                 retired=retired)
    if sections is not None:
        cfg._only = frozenset(sections)
    why = _staging_problem((raw.get('staging') or {}).get('branch'), lambda: cfg.main_branch)
    if why:
        raise ConfigError('%s: %s' % (where, why))
    return cfg


def _staging_problem(branch, main):
    """None, or why `"staging".branch` cannot be `branch`: it names the main branch itself.
    `main()` gives the main branch, written or derived from the repository (Config.main_branch),
    read only when a staging branch is set."""
    if branch is not None and branch == main():
        return ('"staging".branch is %s, the main branch itself: name another branch, or leave '
                'staging unset' % branch)
    return None


def overlay_staging(cfg, rev):
    """Replace `cfg`'s "staging" section with the one `.kit.json` at `rev` writes (none there:
    none here). The staging setting is read from <remote>/<main> alone, never from the branch
    being merged onto, so a change on that branch cannot turn staging on or off (docs/gate-landing.md
    "Staging branch"). Only that section of `rev`'s file is read and checked. ConfigError when it
    cannot be read or is not well formed, or names `cfg`'s main branch."""
    where = '%s:%s' % (rev, CONFIG_NAME)
    text = _git_show(cfg.root, rev, CONFIG_NAME)
    top = {} if text is None else _parse(text, where)
    errs = []
    raw = dict(cfg._raw)
    files = dict(cfg._files)
    raw.pop('staging', None)
    files.pop('staging', None)
    if 'staging' in top:
        value = top['staging']
        if not isinstance(value, dict):
            errs.append('%s: section "staging" must be an object' % where)
        else:
            schema.section_type('staging').check(value, '"staging"', errs)
            if not errs:
                _staging_rules(value, errs)
            raw['staging'], files['staging'] = copy.deepcopy(value), None
    if not errs:
        why = _staging_problem((raw.get('staging') or {}).get('branch'), lambda: cfg.main_branch)
        if why:
            errs.append(why)
    if errs:
        raise ConfigError('%s, staging read from %s: %s' % (cfg.where, where, '; '.join(errs)))
    cfg._raw, cfg._files = raw, files
    return cfg


def overlay_fetched_staging(cfg, root=None):
    """overlay_staging from `refs/remotes/<remote>/<main>` of `cfg` as last fetched in `root`
    (default cfg.root): the staging setting is main's, never the checkout's working tree, so a
    stale main checkout cannot start work from the wrong base. That ref not resolving leaves
    `cfg`'s own setting. Returns `cfg`. ConfigError, naming the ref and the fix, when main's
    staging section there is not well formed (the caller refuses: fail closed)."""
    ref = 'refs/remotes/%s/%s' % (cfg.remote, cfg.main_branch)
    sha, _why = gitrefs.resolve(ref, root or cfg.root, known=True)
    if not sha:
        return cfg
    try:
        return overlay_staging(cfg, sha)
    except ConfigError as e:
        raise ConfigError('%s. The staging setting is read from %s (%s as last fetched): fix '
                          '"staging" in .kit.json on %s, then fetch' % (e, ref, sha[:10],
                                                                       cfg.main_branch))


def work_base(cfg):
    """The branch work merges onto and starts from (Config.work_base): the staging branch when
    `"staging".branch` is set, else the main branch. Read as kitlib.config.work_base, the one
    read of it outside kitlib.config; a test's stand-in config without the property gives its
    main_branch (docs/gate-landing.md "Staging branch")."""
    base = getattr(cfg, 'work_base', None)
    return base if isinstance(base, str) and base else cfg.main_branch


def staging_on(cfg):
    """True when work_base(cfg) is a staging branch, not the main branch."""
    return work_base(cfg) != cfg.main_branch


def work_base_ref(cfg, root):
    """`(rev, branch, note)`: the default base a kit tool measures the checkout `root` against
    when it is given none (docs/gate-run.md "Default base"), resolved here alone:
    kitlib.git.refs.default_base of `branch`, the work base (work_base), its note as `note`.

    While staging is being turned on (docs/gate-landing.md "Turning staging on") `branch` is the
    main branch instead, and `note` says so: when git answers that the staging branch is neither
    refs/remotes/<remote>/<staging> nor refs/heads/<staging>, and refs/remotes/<remote>/<main>
    as last fetched resolves and its `.kit.json` turns no staging on (overlay_staging, on a copy).
    Once main names the staging branch a missing one is never measured round: the work base's
    rev is returned, and its caller's resolve refuses. So is it when git cannot answer.
    `(None, branch, why)` when main's setting there cannot be read or is not well formed."""
    branch = work_base(cfg)
    rev, note = gitrefs.default_base(root, cfg.remote, branch)
    main = cfg.main_branch
    if branch == main or any(gitrefs.resolve(ref, root, known=True)[0] != '' for ref in (
            'refs/remotes/%s/%s' % (cfg.remote, branch), 'refs/heads/%s' % branch)):
        return rev, branch, note
    fetched = 'refs/remotes/%s/%s' % (cfg.remote, main)
    sha, _why = gitrefs.resolve(fetched, root, known=True)
    if not sha:
        return rev, branch, note
    try:
        on_main = overlay_staging(copy.copy(cfg), sha)
    except ConfigError as e:
        return None, branch, '%s. The staging setting is read from %s (%s as last fetched)' % (
            e, fetched, sha[:10])
    if staging_on(on_main):
        return rev, branch, note
    rev, note = gitrefs.default_base(root, cfg.remote, main)
    said = ('the staging branch %s does not exist yet (neither %s/%s nor %s) and %s/%s as last '
            'fetched turns no staging on: measuring against %s' % (
                branch, cfg.remote, branch, branch, cfg.remote, main, rev))
    return rev, main, '%s; %s' % (said, note) if note else said


def load_at_fetched_staging(root, rev, remote):
    """load_at(root, rev) with overlay_staging from <remote>/<main> as last fetched, when that
    resolves to another commit than `rev`. For the pre-push guard, never looser than `rev`'s own
    read: guarded_mains holds the union of both (a stale fetch of main can name no staging
    branch), and a ref that does not resolve, or a section there that cannot be read, leaves
    `rev`'s own setting."""
    cfg = load_at(root, rev)
    if remote and not gitrefs.bad_rev(remote):
        main, _ = gitrefs.resolve('refs/remotes/%s/%s' % (remote, cfg.main_branch), root)
        if main and main != rev:
            own = cfg.guarded_mains()
            try:
                overlay_staging(cfg, main)
            except ConfigError:
                pass
            cfg._held = tuple(own)
    return cfg


# A retired key a config still writes (Config.retired): gate.py and land.py say it once a run.
RETIRED_WARNING = 'WARNING: %s still writes "%s", a retired section or key: it is ignored; remove it'


def retired_warnings(root):
    """The RETIRED_WARNING lines of the working tree's `.kit.json` at `root`, one per retired
    section or key it still writes; none when it cannot be loaded (the tool's own load says why)."""
    try:
        cfg = load(root)
    except ConfigError:
        return []
    return [RETIRED_WARNING % (cfg.where, k) for k in cfg.retired]


def retired_text(root):
    """retired_warnings(root) as the one block a tool writes to stderr, once per run, each line
    newline-ended; '' when there is none (tools/gate.py and tools/land.py)."""
    return ''.join(line + '\n' for line in retired_warnings(root))


def config_path(root):
    return os.path.join(root, CONFIG_NAME)


def load(root, home=None, machine=None, sections=None):
    """The working tree's checked Config (a repository with no `.kit.json` is all defaults).
    `home`: the home folder whose machine config gives an unset owner email (None: the user's);
    `machine`: that machine config already read (Config). `sections`: the backlog store's read
    alone (kitlib.backlog.store_live.STORE_SECTIONS): only those sections, and the files they
    name, are read and checked; `.kit.json` is still parsed whole and an unknown section still
    refuses; any other section of the Config is a KeyError."""
    path = config_path(root)
    return _build(root, path, lambda rel: _read_file(path if rel is None else os.path.join(root, rel)),
                  home, machine, sections)


def load_at(root, rev, home=None, staging_from=None):
    """The Config revision `rev` holds (`.kit.json` and its section files read with git show).
    The defaults read from the repository read `root`'s files as they are now. `staging_from`: a
    revision whose "staging" section replaces `rev`'s (overlay_staging), the one loader a landing
    reads its base's config with (the base's gate and owner rules, <remote>/<main>'s staging)."""
    cfg = _build(root, '%s:%s' % (rev, CONFIG_NAME),
                 lambda rel: _git_show(root, rev, CONFIG_NAME if rel is None else rel), home)
    if staging_from is not None and staging_from != rev:
        overlay_staging(cfg, staging_from)
    return cfg


def check_value(type_, value, where):
    """schema type check for a caller's own value (ConfigError naming every problem)."""
    return check(type_, value, where)
