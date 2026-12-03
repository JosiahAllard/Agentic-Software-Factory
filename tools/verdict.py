"""verdict.py: the verdict queue, reviewed branches waiting to land (kitlib/landing/verdicts.py).

  verdict.py add --branch B --tip SHA --verdict V --risk R --reviewer TYPE --reviewer-model M
                 --reviewer-id ID --author A --range BASE..TIP --session S [--record ID ...]
                 [--follow-up ID ...] [-C DIR]
      queue B at SHA (the coordinator, after reading the review; never the reviewer). SHA must be
      B's head now. A re-add replaces B's entry. V: LAND | "LAND WITH FOLLOW-UP"; R: Low |
      Medium | High. Prints `QUEUED <branch> <tip>`. A verdict, of any risk, whose reviewer is the
      calling coordinator (--reviewer-id is --session, or --reviewer names the coordinator role)
      prints `REFUSED: ...` and an `Instead:` line naming a dispatched analyst (exit 2, nothing
      written; verdicts.self_review_why). Each --reviewer-id that is a subagent id of the host
      (its ADAPTER's optional agent_models(); Claude: hosts.claude.adapter.agent_models) has its
      transcript read for the models it ran on: one that is not --reviewer-model (`claude-haiku-5-5` for `opus`) prints
      `REFUSED: ...` and an `Instead:` line (exit 2, nothing written; verdicts.model_mismatch_why); an
      id with no transcript prints `NOTE: --reviewer-model <m> is not checked: ...` before QUEUED.
      Hosts with agent_code_review require a verified snapshot for every distinct ID. Their
      reviewers must share one exact model and agree on the exact requested decision.
      The same ids have the final `Verdict:` line of their final report read (the ADAPTER's
      optional agent_verdict(); Claude: hosts.claude.adapter.agent_models.verdict): a reviewer
      that said SEND BACK prints `REFUSED: ...` and an `Instead:` line naming a fresh review of
      the tip; one whose transcript has no `Verdict:` line, or cannot be read, prints `REFUSED:
      ...` and an `Instead:` line to resume it for its line (exit 2, nothing written;
      verdicts.reviewer_verdict_why); an
      id with no transcript prints `NOTE: the reviewer's verdict is not checked: ...`. Before
      QUEUED, each verdict read prints `reviewer <id> said <verdict> at <tip>`.
      The same final report must name the tip's first 10 hex characters (verdicts.tip_why).
      It must carry a `Checks:` line giving each verdicts.CODE_CHECKS id PASS,
      FAIL or N/A (skill specialty-review "Report"; verdicts.checks_why), and a plain LAND is
      refused when it reports a Done-when item UNMET, with an `Instead:` line naming
      `--verdict "LAND WITH FOLLOW-UP" --follow-up <ID>` (verdicts.done_when_why). LAND WITH
      FOLLOW-UP needs --follow-up naming a record whose state in the backlog store as last fetched
      is open, blocked, parked or pulled, not one the branch carries, and not one the landing of
      --tip onto main as fetched would close: held pulled by --branch in a store a landing closes
      in, with no Part-of line in its commits above main or a Closes line naming it (a `Part-of:`
      line naming any record releases it, so it stays; with a Closes line too it closes, unless a
      later Part-of line naming it takes that Closes line back; a
      live-proof record no Live-pass line cites is released; landable.follow_up_closes,
      verdicts.follow_up_why). A store that cannot be read, or a held one while main as fetched
      or its commits' lines cannot be read, is NOT DONE. When --range adds a new non-test source file or
      class (verdicts.new_sources), the branch's design review must approve it
      (verdicts.design_approval, approval_why): the analyst whose agent id kit-design-review in its
      linked worktree's git dir names, its report read through the ADAPTER's optional
      agent_review() (Claude: hosts.claude.adapter.agent_models.agent_review; Codex:
      hosts.codex.adapter.rollouts.agent_review; a host without one refuses) and judged as the guard judges it (verdicts.design_go, docs/guard-rules.md
      `design-first`) but for the design file's hash; else an old approval (kit-design.json) that
      names a reviewer other than the session that recorded it.
      Each refusal prints `REFUSED: ...` and an `Instead:` line (exit 2, nothing written).
      A High-risk verdict whose --reviewer-model is not a strong-tier model (hosts.json "tiers",
      or a full model id naming one) prints `REFUSED: ...` and an `Instead:` line naming a fresh
      strong-tier review, whoever built the branch (exit 2, nothing written; verdicts.tier_why,
      the rule land.py checks again at landing, where a strict branch needs one too); when
      hosts.json "tiers" cannot be read it is NOT DONE (exit 1, nothing written).
  verdict.py design [ANY ARGUMENTS]
      removed: prints `REFUSED: ...` and an `Instead:` line naming the pointer
      kit-design-review (exit 2, nothing written). A design review is named, not recorded: the
      coordinator writes the approving analyst's agent id to that file (skill branch-review, A.2).
  verdict.py carry --branch B [-C DIR]
      after a main sync of a queued branch: move B's verdict to B's head when every commit after
      the review is a conflict-free merge of main and B's own diff against main is the one
      reviewed (docs/gate-landing-policy.md "Carrying a verdict forward"), checked against main as last fetched
      (`<remote>/<work base>`: the staging branch when set, kitlib.config.work_base). Prints `CARRIED <branch> <head> from reviewed <sha>: ...`, or
      `NOT CARRIED: <why>` (exit 1, nothing written; review and queue the head instead).
  verdict.py list [-C DIR]
      first drops each entry that waits to land no more (verdicts.expire), one line each:
      `EXPIRED <branch> <tip>: landed: ...` when the tip is in main as last fetched
      (`<remote>/<work base>`), `EXPIRED <branch> <tip>: superseded: ...` when it is not and the
      branch is gone; `KEPT ALL: ...` when main as fetched cannot be read (nothing dropped). Then
      one line per entry left, oldest first: `<STATE> <branch> <tip> <risk> <verdict> <queued_utc> ...`
      (`carried_from=<sha>` on a carried one); `BAD <file>: <why>` for a file in the queue that is
      not an entry; `NOTHING QUEUED` when none is left.
  verdict.py drop BRANCH [--tip SHA] [-C DIR]
      remove BRANCH's entry (with --tip, only when it is queued at SHA). Prints `DROPPED <branch>`.

-C: a path in the repository (default: here); every work tree of it shares one queue.

A thin entry point (ARCHITECTURE.md, Layers): it parses, calls kitlib.landing.verdicts, prints and
exits. Exit codes: 0 done; 1 not done (git gave no answer, a queue file cannot be read or written,
the kit configuration cannot be read by add or carry,
nothing queued to drop or carry, a carry refused, or list found a file that is not an entry); 2 usage (the arguments, or an
entry add finds malformed, or a self-review, model mismatch, reviewer's SEND BACK, report lines,
follow-up, design approval or light review it refuses, or `design`, which is removed; nothing
written); 3 tip mismatch (add: SHA is not the branch's head, or
there is no such branch; nothing written).
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from kitlib.host import registry                                    # noqa: E402

STARTUP_ERROR = None
try:
    import _host
    from kitlib import config as kconfig
    from kitlib.coordstate.render import main_as_fetched
    from kitlib.landing import verdicts
    from kitlib.records import verdict_entry
    from kitlib.git import refs, repo
except registry.RegistryError as exc:
    if not os.environ.get(registry.ENV, '').strip():
        raise
    STARTUP_ERROR = str(exc)

DONE, NOT_DONE, USAGE, TIP_MISMATCH = 0, 1, 2, 3


class Parser(argparse.ArgumentParser):
    """argparse whose errors print `USAGE:` and exit 2."""

    def error(self, message):
        self.print_usage(sys.stderr)
        sys.stderr.write('USAGE: %s\n' % message)
        sys.exit(USAGE)


def parser():
    p = Parser(prog='verdict.py', description='The verdict queue: reviewed branches waiting to land.')
    sub = p.add_subparsers(dest='cmd', required=True, parser_class=Parser)

    def common(sp):
        sp.add_argument('-C', dest='root', default='.', help='a path in the repository (default: here)')
    ad = sub.add_parser('add', help='queue a reviewed branch')
    ad.add_argument('--branch', required=True)
    ad.add_argument('--tip', required=True, metavar='SHA', help='the full hash reviewed')
    ad.add_argument('--verdict', required=True, choices=verdict_entry.VERDICTS)
    ad.add_argument('--risk', required=True, choices=verdict_entry.RISKS)
    ad.add_argument('--reviewer', required=True, metavar='TYPE', help="the reviewer's agent type")
    ad.add_argument('--reviewer-model', required=True, metavar='MODEL')
    ad.add_argument('--reviewer-id', required=True, metavar='ID', help="the reviewer's agent id")
    ad.add_argument('--author', required=True, help='commit author and agent type')
    ad.add_argument('--range', required=True, metavar='BASE..TIP', help='the range reviewed')
    ad.add_argument('--session', required=True, help='the coordinator session queueing it')
    ad.add_argument('--record', action='append', default=[], metavar='ID',
                    help='a backlog record the branch carries (repeatable)')
    ad.add_argument('--follow-up', action='append', default=[], metavar='ID',
                    help='an open backlog record for the unmet part of a LAND WITH FOLLOW-UP '
                         '(repeatable)')
    common(ad)
    de = sub.add_parser('design', help='removed: refuses, nothing written', add_help=False)
    de.add_argument('words', nargs=argparse.REMAINDER)
    ca = sub.add_parser('carry', help="move a queued verdict to the branch's head after a main sync")
    ca.add_argument('--branch', required=True)
    common(ca)
    ls = sub.add_parser('list', help='the queue, oldest first')
    common(ls)
    dr = sub.add_parser('drop', help="remove a branch's entry")
    dr.add_argument('branch')
    dr.add_argument('--tip', metavar='SHA', help='only when it is queued at this full hash')
    common(dr)
    return p


def fail(prefix, msg, code):
    print('%s: %s' % (prefix, msg), flush=True)
    return code


def line(e):
    last = (e['last_result'] or '').splitlines()
    return ' '.join([e['state'].upper(), e['branch'], e['tip'], e['risk'], e['verdict'].replace(' ', '_'),
                     e['queued_utc'], 'reviewer=%s/%s' % (e['reviewer'], e['reviewer_model']),
                     'reviewer_id=%s' % e['reviewer_id'], 'records=%s' % (','.join(e['records']) or '-')]
                    + (['carried_from=%s' % e['carried']['from']] if 'carried' in e else [])
                    + (['last=%s' % last[0]] if last else []))


def _adapter(environ=None):
    env = os.environ if environ is None else environ
    try:
        return _host.adapter_module(environ=env).ADAPTER
    except (ImportError, AttributeError, registry.RegistryError) as exc:
        if env.get(registry.ENV, '').strip():
            raise verdict_entry.VerdictError('cannot load the selected review host: %s' % exc) from exc
        return None


def _reader(adapter, name):
    try:
        make = getattr(adapter, name, None)
        return make() if make is not None else None
    except (ImportError, registry.RegistryError) as exc:
        raise verdict_entry.VerdictError('cannot load the selected review reader: %s' % exc) from exc


def transcript_reader(environ=None):
    """The selected host's subagent model reader, from its ADAPTER's optional `agent_models()`
    (docs/new-host.md; id -> sorted models, [] for an agent id with no transcript, None for an id
    that is not one), or None when that host has none."""
    return _reader(_adapter(environ), 'agent_models')


def verdict_reader(environ=None):
    """The selected host's reviewer verdict reader, from its ADAPTER's optional `agent_verdict()`
    (docs/new-host.md; id -> `(found, verdict, report)`, None for an id that is not an agent id),
    or None when that host has none."""
    return _reader(_adapter(environ), 'agent_verdict')


def follow_up_states(root, ids, branch, tip, main):
    """`{id: (state, open, closes)}` for each --follow-up id (verdicts.follow_up_why), read from
    the live store, `closes` whether the landing of `branch` at the reviewed `tip` onto `main` (main
    as fetched, None when unread) would close it (kitlib.backlog.opener.follow_up_states).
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


def carry(a, common_dir):
    root = os.path.abspath(a.root)
    try:
        cfg = kconfig.load(root)
        remote, main = cfg.remote, kconfig.work_base(cfg)
    except kconfig.ConfigError as e:
        return fail('NOT CARRIED', 'the kit configuration cannot be read: %s' % e, NOT_DONE)
    base, why = refs.remote_tip(remote, main, root)
    if not base:
        return fail('NOT CARRIED', 'main as fetched (%s/%s) cannot be read: %s; fetch first'
                    % (remote, main, why), NOT_DONE)
    try:
        got = verdicts.carry(common_dir, root, a.branch, base)
    except verdicts.CarryRefused as e:
        return fail('NOT CARRIED', '%s; review and queue the head instead' % e, NOT_DONE)
    if got is None:
        return fail('NOT QUEUED', a.branch, NOT_DONE)
    _, e = got
    c = e['carried']
    n = len(c['merges'])
    print('CARRIED %s %s from reviewed %s: %d main merge%s, no conflict, the branch\'s own diff '
          'unchanged against %s/%s %s; %s by %s/%s (%s)'
          % (e['branch'], e['tip'], c['from'], n, '' if n == 1 else 's', remote, main,
             c['main'][:10], e['verdict'], e['reviewer'], e['reviewer_model'], e['reviewer_id']),
          flush=True)
    return DONE


_UNRESOLVED = object()


def run(a, common_dir, adapter=_UNRESOLVED):
    if a.cmd == 'carry':
        return carry(a, common_dir)
    if a.cmd == 'add':
        if adapter is _UNRESOLVED:
            adapter = _adapter()
        entry = {'branch': a.branch, 'tip': a.tip, 'verdict': a.verdict, 'risk': a.risk,
                 'reviewer': a.reviewer, 'reviewer_model': a.reviewer_model,
                 'reviewer_id': a.reviewer_id, 'author': a.author, 'range': a.range,
                 'session': a.session, 'records': a.record}
        main = main_as_fetched(a.root)[0] if a.follow_up else None
        well = not verdict_entry.check(entry, stored=False)
        if well and (why := verdicts.self_review_why(entry)):
            raise verdicts.SelfReview(why)
        seen, said = {}, {}
        if well:
            strict = _reader(adapter, 'agent_code_review')
            if strict is not None:
                seen, said = verdicts.strict_evidence(entry, strict)
            else:
                seen = verdicts.seen_models(entry, _reader(adapter, 'agent_models'))
                said = verdicts.seen_verdicts(entry, _reader(adapter, 'agent_verdict'))
        follow_ups = follow_up_states(a.root, a.follow_up, a.branch, a.tip, main) if well else None
        new = new_sources(a.root, a.range) if well else None
        approval = verdicts.design_approval(a.root, a.branch, _reader(adapter, 'agent_review')) \
            if new else None
        _, stored = verdicts.add(common_dir, entry, seen=seen, said=said, follow_ups=follow_ups,
                                 new=new, approval=approval)
        for rid in sorted(r for r, models in seen.items() if not models):
            print('NOTE: --reviewer-model %s is not checked: no transcript found for the reviewer '
                  'id %s' % (stored['reviewer_model'], rid), flush=True)
        for rid in sorted(r for r, (found, _, _) in said.items() if not found):
            print('NOTE: the reviewer\'s verdict is not checked: no transcript found for the '
                  'reviewer id %s' % rid, flush=True)
        for text in verdicts.said_lines(stored, said):
            print(text, flush=True)
        print('QUEUED %s %s' % (stored['branch'], stored['tip']), flush=True)
        return DONE
    if a.cmd == 'list':
        good, bad = verdicts.scan(common_dir)
        main, why = main_as_fetched(a.root) if good else (None, None)
        if good and not main:
            print('KEPT ALL: main as fetched cannot be read (%s), so no entry is dropped as landed '
                  'or superseded' % why)
        gone = verdicts.expire(common_dir, good, main)
        for e, why in gone:
            print('EXPIRED %s %s: %s' % (e['branch'], e['tip'], why))
        dropped = [id(e) for e, _ in gone]
        good = [e for e in good if id(e) not in dropped]
        for e in good:
            print(line(e))
        for path, why in bad:
            print('BAD %s: %s' % (path, why))
        if not good and not bad:
            print('NOTHING QUEUED')
        return NOT_DONE if bad else DONE
    if a.tip is not None and not refs.is_sha(a.tip):
        raise verdict_entry.BadEntry('--tip is a full commit hash, not %r' % a.tip)
    if not verdicts.drop(common_dir, a.branch, tip=a.tip):
        return fail('NOT QUEUED', '%s%s' % (a.branch, ' at %s' % a.tip if a.tip else ''), NOT_DONE)
    print('DROPPED %s' % a.branch, flush=True)
    return DONE


DESIGN_REMOVED = ('verdict.py design is removed; nothing was recorded\n'
                  'Instead: after an analyst\'s design review says APPROVE, write its agent id, alone, to '
                  '<worktree git dir>/kit-design-review (git -C <worktree> rev-parse --git-path kit-design-review)')


def main(argv=None):
    if STARTUP_ERROR is not None:
        return fail('NOT DONE', 'the selected host registry cannot be read: %s' % STARTUP_ERROR, NOT_DONE)
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] == ['design']:          # any arguments: argparse would refuse an option it lacks first
        return fail('REFUSED', DESIGN_REMOVED, USAGE)
    p = parser()
    a = p.parse_args(argv)
    root = os.path.abspath(a.root)
    try:
        adapter = _adapter() if a.cmd == 'add' else None
        common_dir, why = repo.common_dir(root)
        if not common_dir:
            return fail('NOT DONE', 'no git repository at %s: %s' % (root, why), NOT_DONE)
        return run(a, common_dir, adapter)
    except (verdicts.SelfReview, verdicts.ModelMismatch, verdicts.ReviewerSaid,
            verdicts.LightReview) as e:
        return fail('REFUSED', str(e), USAGE)
    except verdict_entry.BadEntry as e:
        p.print_usage(sys.stderr)
        sys.stderr.write('USAGE: %s\n' % e)
        return USAGE
    except verdicts.TipMismatch as e:
        return fail('TIP MISMATCH', str(e), TIP_MISMATCH)
    except verdict_entry.VerdictError as e:
        return fail('NOT DONE', str(e), NOT_DONE)


if __name__ == '__main__':
    sys.exit(main())
