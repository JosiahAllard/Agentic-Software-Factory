"""verdict.py: the verdict queue, reviewed branches waiting to land (kitlib/landing/verdicts.py;
add and carry are kitlib/landing/queueing.py's).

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
      line naming any record releases it, so it stays; with a Closes line too it closes; a
      live-proof record no Live-pass line cites is released; landable.follow_up_closes,
      verdicts.follow_up_why). A store that cannot be read, or a held one while main as fetched
      or its commits' lines cannot be read, is NOT DONE. When --range adds a new non-test source file or
      class (verdicts.new_sources), the branch's design review must approve it
      (verdicts.design_approval, approval_why): a record the branch holds pulled carries the
      approval, read as the guard's `design-first` reads it (docs/guard-rules.md).
      Each refusal prints `REFUSED: ...` and an `Instead:` line (exit 2, nothing written).
      A High-risk verdict whose --reviewer-model is not a strong-tier model (hosts.json "tiers",
      or a full model id naming one) prints `REFUSED: ...` and an `Instead:` line naming a fresh
      strong-tier review, whoever built the branch (exit 2, nothing written; verdicts.tier_why,
      the rule land.py checks again at landing, where a strict branch needs one too); when
      hosts.json "tiers" cannot be read it is NOT DONE (exit 1, nothing written).
  verdict.py design -C WORKTREE --record ID --review AGENT_ID [--session S]
      publish an approving design review of WORKTREE's branch (the coordinator, after reading it;
      the CLI form of the kit-coord tool design_review_publish with `record`;
      verdicts.publish_design): the analyst's report read through the ADAPTER's optional
      agent_review() (a host without one refuses) and judged (verdicts.design_said), then the
      approval written onto the record ID the branch holds (the backlog write `design-approve`,
      as backlog.py writes: the role check, the audit line; the sha of ID's `## Design` now).
      Prints the record write's lines and `published the design review ...`; a refusal prints
      `REFUSED: ...` and an `Instead:` line (exit 2, nothing written).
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
follow-up, design approval or light review it refuses, or a design review `design` refuses;
nothing written); 3 tip mismatch (add: SHA is not the branch's head, or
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
    from kitlib.landing import queueing, verdicts
    from kitlib.landing.queueing import DONE, NOT_DONE, USAGE
    from kitlib.records import verdict_entry
    from kitlib.git import refs, repo
except registry.RegistryError as exc:
    if not os.environ.get(registry.ENV, '').strip():
        raise
    STARTUP_ERROR = str(exc)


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
    de = sub.add_parser('design', help='publish an approving design review onto the record')
    de.add_argument('--record', required=True, metavar='ID', help='the backlog record the branch holds')
    de.add_argument('--review', required=True, metavar='AGENT_ID', help="the design reviewer's agent id")
    de.add_argument('--session', default=None, help="the coordinator session (the record write's commit)")
    common(de)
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


def design(a, adapter):
    """`design`: verdicts.publish_design with the record, written as backlog.py writes (via CLI)."""
    lines, why = verdicts.publish_design(os.path.abspath(a.root), a.record, a.review,
                                         _reader(adapter, 'agent_review'), session=a.session,
                                         environ=os.environ, via='cli')
    if why:
        return fail('REFUSED', '%s; nothing was written\n%s' % (why, verdicts.DESIGN_INSTEAD), USAGE)
    for text in lines:
        print(text, flush=True)
    return DONE


def emit(p, out):
    """Print the queueing Outcome's lines; one with the fact `usage` goes to stderr after the usage
    text, as argparse's errors do. Its code."""
    for text in out.lines:
        if out.facts.get('usage'):
            p.print_usage(sys.stderr)
            sys.stderr.write('%s\n' % text)
        else:
            print(text, flush=True)
    return out.code


def run(a, common_dir, adapter, p):
    if a.cmd == 'carry':
        return emit(p, queueing.carry(a.root, common_dir, a.branch))
    if a.cmd == 'design':
        return design(a, adapter)
    if a.cmd == 'add':
        entry = {'branch': a.branch, 'tip': a.tip, 'verdict': a.verdict, 'risk': a.risk,
                 'reviewer': a.reviewer, 'reviewer_model': a.reviewer_model,
                 'reviewer_id': a.reviewer_id, 'author': a.author, 'range': a.range,
                 'session': a.session, 'records': a.record}
        return emit(p, queueing.queue(a.root, common_dir, entry, a.follow_up,
                                      lambda name: _reader(adapter, name)))
    if a.cmd == 'list':
        good, bad = verdicts.scan(common_dir)
        main, why = queueing.main_as_fetched(a.root) if good else (None, None)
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


def main(argv=None):
    if STARTUP_ERROR is not None:
        # 1 is queueing.NOT_DONE, which could not be imported: kitlib.landing reads the registry
        return fail('NOT DONE', 'the selected host registry cannot be read: %s' % STARTUP_ERROR, 1)
    argv = sys.argv[1:] if argv is None else list(argv)
    p = parser()
    a = p.parse_args(argv)
    root = os.path.abspath(a.root)
    try:
        adapter = _adapter() if a.cmd in ('add', 'design') else None
        common_dir, why = repo.common_dir(root)
        if not common_dir:
            return fail('NOT DONE', 'no git repository at %s: %s' % (root, why), NOT_DONE)
        return run(a, common_dir, adapter, p)
    except verdict_entry.BadEntry as e:
        p.print_usage(sys.stderr)
        sys.stderr.write('USAGE: %s\n' % e)
        return USAGE
    except verdict_entry.VerdictError as e:
        return fail('NOT DONE', str(e), NOT_DONE)


if __name__ == '__main__':
    sys.exit(main())
