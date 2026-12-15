"""kitlib.landing.pinbump: feed pins kept up to date across a repo group (docs/pin-bump.md).

A producer's `.kit.json` "feeds".publish names each feed it publishes and the one file on its main
branch holding the feed's exact pin text. A consumer's "feeds".pins names each feed it pins, the
producer (`from`, its repo.name) and the files the bump rewrites. The repositories are linked by
the machine config's guard_repo_groups (kitlib.config.pm.repo_group): a consumer is a main
checkout listed in a group with the producer's.

  file_bumps(root, cfg, old, new, say, deadline)
        the producer side, when a landing or a promotion moved its main from `old` to `new`
        (kitlib.landing.after file_pin_bumps, kitlib.staging.promote): for each pin file that
        changed, one unpriced record in the store of each grouped consumer that pins the feed,
        through kitlib.backlog.opener.open_filing_store. Lines go to `say`; nothing is raised.
  apply(worktree, rid)
        the consumer side (tools/pin_bump.py apply): the record's pin text, read from the
        producer's main checkout, written into the consumer's linked worktree. (code, lines).

Nothing here writes in another repository's checkout: the producer side writes the consumer's
store (a ref or branch store; a folder store is refused), and the consumer applies in its own
worktree.
"""
import os
import shutil
import subprocess
import sys
import time

import kitlib.config as kconfig
from kitlib import kitroot
from kitlib.backlog import opener, plan_edit
from kitlib.backlog import scope as bscope
from kitlib.backlog import store as bstore
from kitlib.backlog.errors import Failure, Refusal, Usage
from kitlib.config import pm as kpm
from kitlib.config import user as kuser
from kitlib.config.types import ConfigError
from kitlib.gate import steps as S
from kitlib.git import cmd as gitcmd
from kitlib.git import repo
from kitlib.records import inflight, place

PIN_BUMP_S = 120         # the producer side's cap, checked before each consumer
PIN_CMD_S = 600          # a pin's cmd's time
SESSION = 'pin-bump'     # the store commit's Session: line
REF = 'pin-bump'         # the ref's first word: `pin-bump <feed> <producer> <sha40> <pin path>`
NOT_FOLDED = ('filed when the producer\'s main branch moved; the bump is built in this '
              'repository, never in the producer\'s')
OK, REFUSED = 0, 1


def record_id(feed, blob):
    """`PIN-<FEED>-<first 10 hex of the pin file's blob, upper>`."""
    return 'PIN-%s-%s' % (feed.upper(), blob[:10].upper())


def _slash(path):
    return path.replace('\\', '/').strip()


def _main_top(path):
    """True when `path` is a main checkout's own top (not a folder in one, not a linked worktree)."""
    if not isinstance(path, str) or not os.path.isabs(path) or not os.path.isdir(path):
        return False
    there = repo.classify(path)
    return there.kind == repo.MAIN and bool(there.top) and repo.real(there.top) == repo.real(path)


def members(root):
    """`([(main checkout, Config)], notes)`: the main checkouts grouped with `root`'s
    (guard_repo_groups, kitlib.config.pm.repo_group) whose `.kit.json` loads; a note for each one
    that does not. ConfigError when the machine config cannot be read."""
    own = repo.main_checkout_toplevel(root)
    table = kpm.machine_config().get('guard_repo_groups')
    out, notes = [], []
    for top in kpm.repo_group(table, own and repo.real(own), real=repo.real, keep=_main_top):
        try:
            out.append((top, kconfig.load(top)))
        except ConfigError as e:
            notes.append('%s: its .kit.json does not load (%s)' % (top, ' '.join(str(e).split())))
    return out, notes


def _changed(root, cfg, old, new):
    """`([(feed, pin path, blob)], None)` for each published pin file that differs between `old`
    and `new`, or `(None, why)`."""
    publish = [(e['name'], _slash(e['pin'])) for e in cfg.section('feeds')['publish']]
    if not publish or not old or not new or old == new:
        return [], None
    out, why = gitcmd.run_text(['diff', '--name-only', old, new, '--']
                               + [p for _n, p in publish], root)
    if out is None:
        return None, why
    moved = set(out.split('\n'))
    found = []
    for name, pin in publish:
        if pin not in moved:
            continue
        blob, why = gitcmd.run_text(['rev-parse', '%s:%s' % (new, pin)], root)
        if not blob:
            return None, why or '%s is not at %s' % (pin, new)
        found.append((name, pin, blob))
    return found, None


def _add_command(top, rid, summary, scopes, ref):
    words = [kitroot.command('backlog', top), 'add', rid, '--summary', '"%s"' % summary]
    for s in scopes:
        words += ['--scope', s]
    words += ['--ref', '"%s"' % ref, '--found-on', 'none', '--why-not-folded', '"%s"' % NOT_FOLDED]
    return ' '.join(words)


def _file_one(top, rid, summary, scopes, ref, body):
    """The lines of one add in the store of the main checkout `top`."""
    try:
        ctx, why = opener.open_filing_store(top, SESSION)
        if ctx is None:
            return None, why

        def add(s):
            if s.get(rid) is not None:
                return bstore.Change({}, '', ['%s is already filed' % rid])
            return plan_edit.plan_add(s, ctx, rid, summary, scopes, None, ref,
                                      found_on=bscope.NONE, why_not_folded=NOT_FOLDED, body=body)
        change, _tip = ctx.store.write(add)
    except (Refusal, Failure, Usage, ConfigError, OSError) as e:
        return None, ' '.join(str(e).split())
    return change.lines, None


def file_bumps(root, cfg, old, new, say, deadline):
    """For each pin file of `cfg`'s "feeds".publish that changed from `old` to `new` on the main
    branch of the repository at `root`, one unpriced record in the store of every grouped
    consumer whose "feeds".pins takes that feed from this repository (module docstring). Each
    consumer is started only before `deadline` (a time.monotonic() value); one past it gets a
    WARNING with the add command, as does every refusal. Lines go to `say`; never raises
    (but a KeyboardInterrupt, which the caller catches)."""
    def tell(line):
        say('pin-bump: %s' % line)
    try:
        changed, why = _changed(root, cfg, old, new)
    except (ConfigError, OSError) as e:
        changed, why = None, str(e)
    if changed is None:
        tell('WARNING: the published pins were not read (%s); nothing filed' % why)
        return
    if not changed:
        return
    try:
        group, notes = members(root)
    except (ConfigError, OSError) as e:
        tell('WARNING: the repo group was not read (%s); nothing filed' % ' '.join(str(e).split()))
        return
    for note in notes:
        tell(note)
    producer = place.repo_name(cfg, root)
    for feed, pin, blob in changed:
        rid = record_id(feed, blob)
        ref = '%s %s %s %s %s' % (REF, feed, producer, new, pin)
        summary = 'bump the %s pin from %s to %s' % (feed, producer, new[:10])
        body = ('Run `python <kit>/tools/pin_bump.py -C <worktree> apply %s`, then commit with '
                '`Closes: %s`.\n' % (rid, rid))
        for top, mcfg in group:
            pins = [e for e in mcfg.section('feeds')['pins']
                    if e['feed'] == feed and e['from'] == producer]
            if not pins:
                continue
            name = place.repo_name(mcfg, top)
            scopes = [_slash(p) for p in pins[0]['paths']]
            command = _add_command(top, rid, summary, scopes, ref)
            store = mcfg.written('backlog', 'store')
            if store is not None and store not in ('ref', 'branch'):
                tell('WARNING: %s %s not filed: its backlog store is the folder %s, a write in '
                     'its main checkout; file it with: %s' % (name, rid, store, command))
                continue
            if time.monotonic() > deadline:
                tell('WARNING: %s %s not filed: past the %d s cap; file it with: %s'
                     % (name, rid, PIN_BUMP_S, command))
                continue
            lines, why = _file_one(top, rid, summary, scopes, ref, body)
            if lines is None:
                tell('WARNING: %s %s not filed (%s); file it with: %s' % (name, rid, why, command))
                continue
            for line in lines:
                tell('%s: %s' % (name, line))


def _refused(why):
    return REFUSED, ['REFUSED: pin_bump apply: %s; nothing written' % why]


def apply(worktree, rid):
    """Write the pin of record `rid` into the linked worktree `worktree`: `(OK, lines)`, or
    `(REFUSED, lines)` with nothing written. The record is read from the store file_bumps files
    in (opener.open_filing_store: the PM data store when the configured one is the implicit
    default)."""
    there = repo.classify(worktree)
    if there.kind != repo.LINKED:
        return _refused('%s is not a linked worktree (a bump is built on a branch, never in a '
                        'main checkout)' % worktree)
    top = there.top
    try:
        cfg = kconfig.load(top)
        ctx, why = opener.open_filing_store(top, SESSION)     # the store file_bumps wrote
        rec = ctx.store.load().get(rid) if ctx is not None else None
    except (Refusal, Failure, ConfigError, OSError) as e:
        return _refused(' '.join(str(e).split()))
    if ctx is None:
        return _refused(why)
    if rec is None:
        return _refused('no record %s in this repository\'s store' % rid)
    words = (rec.get('ref') or '').split()
    if len(words) != 5 or words[0] != REF:
        return _refused('%s is not a pin-bump record (its ref is %r)' % (rid, rec.get('ref')))
    _w, feed, producer, sha, path = words
    pins = [e for e in cfg.section('feeds')['pins'] if e['feed'] == feed and e['from'] == producer]
    if not pins:
        return _refused('"feeds".pins in .kit.json takes no feed %s from %s' % (feed, producer))
    pin = pins[0]
    try:
        group, _notes = members(top)
    except (ConfigError, OSError) as e:
        return _refused('the repo group was not read (%s)' % ' '.join(str(e).split()))
    mains = [t for t, c in group if place.repo_name(c, t) == producer]
    if not mains:
        return _refused('%s is in no guard_repo_groups group with this repository' % producer)
    data, why = gitcmd.run(['show', '%s:%s' % (sha, path)], mains[0])
    if data is None:
        return _refused('%s:%s is not in %s (%s)' % (sha[:10], path, mains[0], why))
    if pin.get('cmd') is None:
        target = os.path.join(top, _slash(pin['paths'][0]))
        try:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, 'wb') as f:
                f.write(data)
        except OSError as e:
            return _refused('%s could not be written (%s)' % (target, e))
        return OK, ['pin_bump apply: wrote %s from %s %s:%s'
                    % (_slash(pin['paths'][0]), producer, sha[:10], path)]
    return _run_cmd(top, pin, data, producer, sha, path)


def _run_cmd(top, pin, data, producer, sha, path):
    folder, _note = kuser.make_temp(top, 'pin-bump-')
    try:
        pin_file = os.path.join(folder, os.path.basename(path) or 'pin')
        with open(pin_file, 'wb') as f:
            f.write(data)
        cmd = S.substitute(pin['cmd'], {'python': sys.executable, 'root': top, 'pin': pin_file})
        try:
            rc, out, err = inflight.run(cmd, top, PIN_CMD_S)
        except OSError as e:
            return _refused('its cmd did not start (%s)' % e)
        except subprocess.TimeoutExpired:
            return REFUSED, ['REFUSED: pin_bump apply: its cmd ran past %d s and was ended; what '
                             'it wrote is left for you to check' % PIN_CMD_S]
    except OSError as e:
        return _refused('the pin text could not be written for its cmd (%s)' % e)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    tail = [line for line in gitcmd.text((out or b'') + (err or b'')).split('\n') if line.strip()]
    if rc != 0:
        return REFUSED, tail[-20:] + ['REFUSED: pin_bump apply: its cmd exited %s; what it wrote '
                                      'is left for you to check' % rc]
    return OK, tail[-20:] + ['pin_bump apply: its cmd rewrote %s from %s %s:%s'
                             % (', '.join(pin['paths']), producer, sha[:10], path)]
