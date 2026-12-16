"""The verdict queue's two writes a lead makes before a landing (docs/gate-landing-policy.md): queue
a reviewed branch's verdict (`verdict.py add`) and carry a queued verdict to the branch's head after
a main sync (`verdict.py carry`). The checks and the queue itself are kitlib.landing.verdicts'; this
is what reads the repository for them and words the outcome, the one copy every entry calls.

  queue(root, common_dir, entry, follow_ups, readers)   verdict.py add
  carry(root, common_dir, branch)                       verdict.py carry
  host_readers(load, strict)     the readers(name) queue asks: the review host's reader of a name
  main_as_fetched(root)          (main as last fetched, None) or (None, why); no network
  follow_up_states(root, ids, branch, tip, main)        the --follow-up records' states
  test_source(root)              the repo module map's test-source test
  new_sources(root, rng)         the range's new non-test source files and classes

Each write gives a kitlib.gate.Outcome whose code is verdict.py's exit code: DONE 0; NOT_DONE 1 (git
or a file gave no answer, a carry refused, nothing queued); USAGE 2 (a malformed entry, with the
fact `usage`: the CLI prints its usage text before the line; or a refusal: self-review, model
mismatch, the reviewer's SEND BACK, report lines, follow-up, design approval, light review);
TIP_MISMATCH 3. Its lines are what verdict.py prints, in order. Nothing here prints or exits.
"""
import os

from kitlib import config as kconfig
from kitlib import gate as G
from kitlib.git import refs
from kitlib.landing import verdicts
from kitlib.records import verdict_entry

DONE, NOT_DONE, USAGE, TIP_MISMATCH = 0, 1, 2, 3


def main_as_fetched(root):
    """`(<remote>/<work base> as last fetched, None)`, or `(None, why)`; no network (the work base,
    kitlib.config.work_base: the main branch, or the staging branch landings merge onto). Shared
    with kitlib.coordstate.render and tools/verdict.py."""
    root = os.path.abspath(root)
    try:
        cfg = kconfig.load(root)
    except kconfig.ConfigError as e:
        return None, 'the kit configuration cannot be read: %s' % e
    base = kconfig.work_base(cfg)
    sha, why = refs.remote_tip(cfg.remote, base, root)
    return (sha, None) if sha else (None, '%s/%s: %s' % (cfg.remote, base, why))


def follow_up_states(root, ids, branch, tip, main):
    """`{id: (state, open, closes)}` for each --follow-up id (verdicts.follow_up_why), read from
    the live store, `closes` what the landing of `branch` at the reviewed `tip` onto `main` (main
    as fetched, None when unread) does to it: True closes, False releases, None does not act on it
    (kitlib.backlog.opener.follow_up_states).
    VerdictError (NOT DONE) when that cannot be read or told."""
    if not ids:
        return {}
    from kitlib.backlog import opener
    got, why = opener.follow_up_states(root, [i.strip() for i in ids], branch, tip, main)
    if why:
        raise verdict_entry.VerdictError('the --follow-up records cannot be checked: %s; nothing '
                                         'was queued' % why)
    return got


def test_source(root):
    """The repo module map's ModuleMap.is_test_source (.kit.json "modules".map), or the default
    map's (DEFAULT_TEST_SOURCES) when none is named or it cannot be read."""
    from kitlib.modulemap import MapError, ModuleMap, load_map
    from kitlib.modulemap.check import map_paths
    try:
        return load_map(map_paths(root, kconfig.load(root), require_owner=False)[0]).is_test_source
    except (MapError, kconfig.ConfigError, OSError):
        return ModuleMap({'modules': {}}).is_test_source


def new_sources(root, rng):
    """verdicts.new_sources for the range `rng` in `root`, with kitlib.docs.codemap's source
    extensions and type patterns, the repo's test sources (test_source) and main as fetched."""
    from kitlib.docs import codemap
    main, _ = main_as_fetched(root)
    return verdicts.new_sources(root, rng, codemap.EXTS, test_source(root),
                                (('.gd', codemap.GD_TYPE), (None, codemap.TYPE)), main)


def _outcome(write):
    """`write()`'s Outcome, or the one its VerdictError is (the module docstring's codes)."""
    try:
        return write()
    except (verdicts.SelfReview, verdicts.ModelMismatch, verdicts.ReviewerSaid,
            verdicts.LightReview) as e:
        return G.Outcome(USAGE, ['REFUSED: %s' % e])
    except verdict_entry.BadEntry as e:
        return G.Outcome(USAGE, ['USAGE: %s' % e], usage=True)
    except verdicts.TipMismatch as e:
        return G.Outcome(TIP_MISMATCH, ['TIP MISMATCH: %s' % e])
    except verdict_entry.VerdictError as e:
        return G.Outcome(NOT_DONE, ['NOT DONE: %s' % e])


def host_readers(load, strict):
    """The `readers(name)` queue asks, the one copy verdict.py and the kit-land server pass (and
    verdict.py design asks for agent_review). `load()` gives the review host's adapter module: the
    entry point's probe (ARCHITECTURE.md dependency rule 3), so kitlib imports no host. Nothing
    loads until a name is asked, and each ask loads afresh (a failed import is tried again).
    Per ask: `load().ADAPTER`, whose ImportError, AttributeError or RegistryError is
    VerdictError('cannot load the selected review host: ...') when `strict` (the host was named
    explicitly), else the answer None; then the adapter's `name` made (`make()`), whose ImportError
    or RegistryError is VerdictError('cannot load the selected review reader: ...'); an adapter
    without `name` answers None. queue turns a VerdictError into NOT DONE."""
    from kitlib.host import registry

    def readers(name):
        try:
            adapter = load().ADAPTER
        except (ImportError, AttributeError, registry.RegistryError) as exc:
            if strict:
                raise verdict_entry.VerdictError('cannot load the selected review host: %s' % exc) from exc
            return None
        try:
            make = getattr(adapter, name, None)
            return make() if make is not None else None
        except (ImportError, registry.RegistryError) as exc:
            raise verdict_entry.VerdictError('cannot load the selected review reader: %s' % exc) from exc
    return readers


def queue(root, common_dir, entry, follow_ups, readers):
    """`verdict.py add`: queue `entry` (the verdict_entry fields a lead gives: branch, tip, verdict,
    risk, reviewer, reviewer_model, reviewer_id, author, range, session, records) in the queue at
    `common_dir`, `follow_ups` the --follow-up record ids. `readers(name)`: the review host's reader
    of that name (agent_code_review, agent_models, agent_verdict), or None; asked only for a
    well-formed entry, agent_code_review first, the other two only when it is None. The Outcome:
    the NOTE lines, the reviewers' verdicts read (verdicts.said_lines) and `QUEUED <branch> <tip>`
    last, or one refusal (the module docstring's codes), nothing written."""
    return _outcome(lambda: _queue(root, common_dir, entry, follow_ups, readers))


def _queue(root, common_dir, entry, follow_ups, readers):
    main = main_as_fetched(root)[0] if follow_ups else None
    well = not verdict_entry.check(entry, stored=False)
    if well and (why := verdicts.self_review_why(entry)):
        raise verdicts.SelfReview(why)
    seen, said = {}, {}
    if well:
        strict = readers('agent_code_review')
        if strict is not None:
            seen, said = verdicts.strict_evidence(entry, strict)
        else:
            seen = verdicts.seen_models(entry, readers('agent_models'))
            said = verdicts.seen_verdicts(entry, readers('agent_verdict'))
    states = (follow_up_states(root, follow_ups, entry['branch'], entry['tip'], main) if well
              else None)
    new = new_sources(root, entry['range']) if well else None
    approval = verdicts.design_approval(root, entry['branch']) if new else None
    _, stored = verdicts.add(common_dir, entry, seen=seen, said=said, follow_ups=states,
                             new=new, approval=approval)
    lines = []
    for rid in sorted(r for r, models in seen.items() if not models):
        lines.append('NOTE: --reviewer-model %s is not checked: no transcript found for the '
                     'reviewer id %s' % (stored['reviewer_model'], rid))
    for rid in sorted(r for r, (found, _, _) in said.items() if not found):
        lines.append('NOTE: the reviewer\'s verdict is not checked: no transcript found for the '
                     'reviewer id %s' % rid)
    lines += verdicts.said_lines(stored, said)
    lines.append('QUEUED %s %s' % (stored['branch'], stored['tip']))
    return G.Outcome(DONE, lines)


def carry(root, common_dir, branch):
    """`verdict.py carry`: move `branch`'s queued verdict to its head (verdicts.carry), checked
    against main as last fetched. The Outcome: `CARRIED ...`, or `NOT CARRIED: <why>` or `NOT
    QUEUED <branch>` (NOT_DONE, nothing written)."""
    return _outcome(lambda: _carry(os.path.abspath(root), common_dir, branch))


def _carry(root, common_dir, branch):
    try:
        cfg = kconfig.load(root)
        remote, main = cfg.remote, kconfig.work_base(cfg)
    except kconfig.ConfigError as e:
        return G.Outcome(NOT_DONE, ['NOT CARRIED: the kit configuration cannot be read: %s' % e])
    base, why = refs.remote_tip(remote, main, root)
    if not base:
        return G.Outcome(NOT_DONE, ['NOT CARRIED: main as fetched (%s/%s) cannot be read: %s; '
                                    'fetch first' % (remote, main, why)])
    try:
        got = verdicts.carry(common_dir, root, branch, base)
    except verdicts.CarryRefused as e:
        return G.Outcome(NOT_DONE, ['NOT CARRIED: %s; review and queue the head instead' % e])
    if got is None:
        return G.Outcome(NOT_DONE, ['NOT QUEUED: %s' % branch])
    _, e = got
    c = e['carried']
    n = len(c['merges'])
    return G.Outcome(DONE, [
        'CARRIED %s %s from reviewed %s: %d main merge%s, no conflict, the branch\'s own diff '
        'unchanged against %s/%s %s; %s by %s/%s (%s)'
        % (e['branch'], e['tip'], c['from'], n, '' if n == 1 else 's', remote, main,
           c['main'][:10], e['verdict'], e['reviewer'], e['reviewer_model'], e['reviewer_id'])])
