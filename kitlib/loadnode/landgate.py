"""A landing's merged gate on a load node (docs/load-nodes.md "A landing's merged gate on a
node"): the side of a land job that reads the gate and record modules, kept out of box, job and
dispatch for the reason gaterecord is (every module the lock tool reaches is a lock path,
kitlib.lock.release.LOCK_PATHS). Only optional/loadnode/loadnode.py (the node's `job` and
`landgate` runs), `gate.py land-job` (a kit landing's merged gate on GitHub Actions) and a landing
on main import this.

  node      node_main / land_gate run runner.merged_gate on the job's tree (the merge, checked
            out on its base) exactly as main's landing would, and write the merge's gate-OK
            record there; read_record is box.run_land's verify; kit_files is the node kit's
            files hash box.land compares with the spec's
  actions   ci_job is `gate.py land-job --tag <tag>` on a GitHub Actions runner: the tag
            (tag_name, parse_tag) names the mode, the base and the merge, and the kit that runs
            it must be the base itself, clean (docs/gate-landing.md "A kit landing's merged gate
            on GitHub Actions")
  main      expect reads what main's own merged gate would select (runner.merged_steps) and
            check_record checks the node's record against it, field by field (NodeJob's checker)

A node's record is never trusted: main takes it only when its commit, tree and author are what
main's git says, its gate config hash is the one main reads at the base, its base and config_rev
are the base, its mode, source, step names and staging_skipped are what main's merged gate would
have run (a staging landing's skipped steps compared exactly: a record without the key fails), every
step passed or warned (a step skipped for a missing tool, or served from a gate cache, does not
count as run), its repo is main's and its kit's files hash is main's kit's. A record a GitHub
Actions run wrote is checked the same way, except its kit: its commit must be the base and clean
(check_record's kit_commit).
"""
import re

from kitlib.loadnode import box
from kitlib.loadnode.job import RecordRefused

EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_REFUSED = 0, 1, 2, 4
RAN = ('pass', 'warn')      # the step results a node's record may hold
# A kit landing's tag on GitHub Actions: kit-land/<mode>/<base>/<merge>, two full sha-1 hashes.
TAG_PREFIX = 'kit-land'
MODES = ('select', 'full')  # no staging mode: a staging landing never gates on Actions
CI_SLUG = 'kit-land'
_TAG_RE = re.compile(r'%s/(%s)/([0-9a-f]{40})/([0-9a-f]{40})' % (TAG_PREFIX, '|'.join(MODES)))


def kit_files():
    """This kit's kitlib.gate.reuse.kit_files_hash: the files a land job's two sides compare."""
    from kitlib.gate import reuse
    return reuse.kit_files_hash()


def read_record(root, commit):
    """The merge's gate-OK record in the job's tree, as gate_ok.verify reads it: (record, None)
    or (None, why). box.run_land's verify."""
    from kitlib.records import gate_ok
    return gate_ok.verify(root, commit)


def _say(line):
    print(line, flush=True)


def node_main(job, base_dir=None, say=None):
    """`loadnode.py landgate <job>`: the land job's merged gate in its tree; the gate's exit code
    (2 when the job is no land job)."""
    say = say or _say
    b = box.Box(base_dir)
    spec = None
    if box.JOB_RE.fullmatch(job or ''):
        spec = box._read_json(b._p(job, 'spec.json'))
    try:
        spec = box.check_land_spec(spec if isinstance(spec, dict) else {})
    except box.SpecError as e:
        say('REFUSED: job %s is no land job this node can run (%s)' % (job, e))
        return EXIT_USAGE
    return land_gate(b.tree(spec), spec, say)


def land_gate(wt, spec, say, merged_gate=None, kit_hash=None):
    """Run the merged gate of the merge spec['sha'] checked out in `wt` against spec['base'],
    with spec's full, docs and staging, as main's landing runs it (runner.merged_gate, the config read
    at the base); on a pass, write its gate-OK record in `wt` with this kit's files hash in its
    `kit`. The exit code: 0 passed and recorded, 1 failed (or the record could not be written,
    or the gate left the tree changed), 4 refused (another kit, the tree is not at the merge,
    the config cannot be read), or the gate's own code. merged_gate and kit_hash: for tests."""
    import kitlib.config as kconfig
    from kitlib.config.types import ConfigError
    from kitlib.gate import runner
    from kitlib.git import cmd, refs
    from kitlib.records import gate_ok, place
    sha, base = spec['sha'], spec['base']
    full, docs, staging = spec['full'] is True, spec['docs'] is True, spec['staging'] is True
    mine = (kit_hash or kit_files)()
    if mine != spec['kit_files']:
        say("REFUSED: this node's kit files are not main's; a landing's merged gate runs only on "
            "exactly main's kit")
        return EXIT_REFUSED
    head, why = refs.head(wt)
    if head != sha:
        say('REFUSED: the job tree is at %s, not the merge %s (%s)'
            % (str(head)[:12], sha[:12], why or 'moved'))
        return EXIT_REFUSED
    try:
        cfg = kconfig.load_at(wt, base)
    except ConfigError as e:
        say('REFUSED: the config at the base %s: %s' % (base[:10], e))
        return EXIT_REFUSED
    started = gate_ok.utc()
    out = (merged_gate or runner.merged_gate)(wt, cfg, base, full=full, slug=spec['slug'],
                                              say=say, tree=wt, docs=docs, staging=staging)
    for line in out.lines:
        say(line)
    if out.code != EXIT_OK:
        return out.code
    head, why = refs.head(wt)
    status, swhy = cmd.run_text(['--no-optional-locks', 'status', '--porcelain'], wt)
    if head != sha or status is None or status:
        say('GATE FAILED: the merged gate left the job tree %s; no gate-OK record is written'
            % ('at %s' % str(head)[:12] if head != sha else
               'unreadable (%s)' % swhy if status is None else 'changed'))
        return EXIT_FAILED
    docs = bool(out.facts.get('docs'))
    try:
        gate_ok.record_pass(wt, sha, gate_ok.gate_config(cfg),
                            dict(runner.kit_identity(), files=mine), place.repo_name(cfg, wt),
                            started, runner.record_steps(out.facts.get('results') or []),
                            base=base, config_rev=base, source=out.facts.get('source'),
                            full=full and not docs, mode='docs' if docs else None,
                            staging_skipped=out.facts.get('staging_skipped'))
    except gate_ok.NoRecordFolder:
        # Kept for load nodes set up without a dev_drive: the .git copy, which read_record reads.
        pass
    except gate_ok.RecordError as e:
        say('GATE FAILED: the gate-OK record could not be written: %s' % e)
        return EXIT_FAILED
    return EXIT_OK


def tag_name(mode, base, merge):
    """The tag a kit landing pushes for its merged gate on GitHub Actions: kit-land/<mode>/<base>/
    <merge>. ValueError for a mode not in MODES or a base or merge that is no full sha-1 hash."""
    tag = '%s/%s/%s/%s' % (TAG_PREFIX, mode, base, merge)
    if not _TAG_RE.fullmatch(tag):
        raise ValueError('no kit landing tag: %r' % tag)
    return tag


def parse_tag(tag):
    """`(mode, base, merge)` of a tag tag_name made, or None for anything else."""
    m = _TAG_RE.fullmatch(tag or '')
    return m.groups() if m else None


def ci_job(root, tag, say, merged_gate=None, kit_identity=None, kit_hash=None):
    """`gate.py land-job -C <root> --tag <tag>`: on a GitHub Actions runner, the merged gate of the
    merge the tag names, checked out at `root`, against the base it names, run by this kit, which
    must be that base itself, clean (KIT_PINNED: the workflow runs the base's tools/gate.py from a
    worktree of it). On a pass the merge's gate-OK record is written in `root` (land_gate), which
    the workflow uploads. The exit code is land_gate's; 4 refused (a tag that is no kit landing
    tag, HEAD is not the merge, the kit is not the base or not clean). merged_gate, kit_identity
    and kit_hash: for tests."""
    from kitlib.gate import runner
    from kitlib.git import refs
    got = parse_tag(tag)
    if got is None:
        say('REFUSED: %r is no kit landing tag (%s/<%s>/<base>/<merge>, full hashes)'
            % (tag, TAG_PREFIX, '|'.join(MODES)))
        return EXIT_REFUSED
    mode, base, merge = got
    head, why = refs.head(root)
    if head != merge:
        say('REFUSED: %s is at %s, not the merge %s (%s)'
            % (root, str(head)[:12], merge[:12], why or 'another commit'))
        return EXIT_REFUSED
    kit = (kit_identity or runner.kit_identity)()
    if kit.get('commit') != base or kit.get('clean') is not True:
        say('REFUSED: this kit is %s (clean %r), not the base %s, clean: a landing\'s merged gate '
            'runs only under the base\'s own kit' % (str(kit.get('commit'))[:12],
                                                     kit.get('clean'), base[:12]))
        return EXIT_REFUSED
    mine = (kit_hash or kit_files)()
    spec = {'sha': merge, 'base': base, 'full': mode == 'full', 'docs': True, 'staging': False,
            'slug': CI_SLUG, 'kit_files': mine}
    return land_gate(root, spec, say, merged_gate=merged_gate, kit_hash=lambda: mine)


# -- main ----------------------------------------------------------------------------------------

def expect(root, cfg, base, full, docs, tree=None, staging=False):
    """What main's own merged gate of HEAD of `tree` (default `root`) on `base` would record, with
    `cfg` the config read at the base: ({'head', 'steps': [names], 'mode', 'source', 'full',
    'staging_skipped', 'gate_config': its hash}, None), or (None, why) when main's gate would
    refuse it."""
    from kitlib.gate import runner
    from kitlib.records import gate_ok
    info, why = runner.merged_steps(root, cfg, base, full=full, tree=tree, docs=docs,
                                    staging=staging)
    if info is None:
        return None, why
    docs = bool(info['docs'])
    full = bool(full) and not docs
    return {'head': info['head'], 'steps': list(info['steps']),
            'mode': 'docs' if docs else 'full' if full else 'select', 'full': full,
            'source': info['source'], 'staging_skipped': info['staging_skipped'],
            'gate_config': gate_ok.config_hash(gate_ok.gate_config(cfg))}, None


def check_record(root, rec, merge, base, expected, repo_name, kit_hash, gate_config,
                 kit_commit=None):
    """`rec`, the record a land job's node wrote for the merge `merge` (a full hash), when main
    takes it: checked against main's git in `root` (commit, tree, author), the gate config main
    read at `base` (`gate_config`, gate_ok.gate_config of it), `expected` (expect()'s dict), main's
    repository name and main's kit files hash. With `kit_commit` (a GitHub Actions run's record),
    its kit is checked by commit instead: `kit_commit`, and clean. RecordRefused naming the first
    check it fails."""
    from kitlib.records import gate_ok
    if not isinstance(rec, dict):
        raise RecordRefused('the node sent no gate-OK record')
    if rec.get('commit') != merge:
        raise RecordRefused('the record names commit %s, not the merge %s'
                            % (str(rec.get('commit'))[:12], merge[:12]))
    if expected.get('head') not in (None, merge):
        raise RecordRefused("main's selection was read at %s, not the merge %s"
                            % (str(expected.get('head'))[:12], merge[:12]))
    if rec.get('input_keys') is not None:
        raise RecordRefused('the record has input_keys; a landing serves no step from it')
    if 'ran_on' in rec:
        raise RecordRefused('the record carries ran_on, which only main writes')
    why = gate_ok._check(root, merge, rec, gate_config=gate_config)
    if why is not None:
        raise RecordRefused(why)
    if rec['gate_config'] != expected['gate_config']:
        raise RecordRefused('the record was made with another gate config than main reads at '
                            'the base')
    if rec.get('base') != base:
        raise RecordRefused('the record names base %s, not %s' % (str(rec.get('base'))[:12],
                                                                  base[:12]))
    if rec.get('config_rev') != base:
        raise RecordRefused('the record names config_rev %s, not the base %s'
                            % (str(rec.get('config_rev'))[:12], base[:12]))
    mode = gate_ok.mode_of(rec)
    if mode != expected['mode'] or gate_ok.full_of(rec) != expected['full']:
        raise RecordRefused('the record is a %s gate (full %r); main would run a %s gate'
                            % (mode, rec.get('full'), expected['mode']))
    if rec.get('staging_skipped') != expected.get('staging_skipped'):
        raise RecordRefused('the record says a staging landing left out %s; main would leave out %s'
                            % (_skipped(rec.get('staging_skipped')),
                               _skipped(expected.get('staging_skipped'))))
    if gate_ok.source_of(rec) != expected['source']:
        raise RecordRefused('the record says the gate came from %r; main reads %r'
                            % (gate_ok.source_of(rec), expected['source']))
    steps = rec.get('steps')
    if not isinstance(steps, list) or not all(isinstance(s, dict) for s in steps):
        raise RecordRefused('the record has no list of steps')
    names = [s.get('name') for s in steps]
    if sorted(map(str, names)) != sorted(expected['steps']) or len(set(names)) != len(names):
        raise RecordRefused('the record ran %s; main would run %s'
                            % (', '.join(map(str, names)) or 'no step',
                               ', '.join(expected['steps']) or 'no step'))
    bad = ['%s (%s)' % (s.get('name'), s.get('result')) for s in steps if s.get('result') not in RAN]
    if bad:
        raise RecordRefused('steps that did not run and pass on the node: %s' % ', '.join(bad))
    if rec.get('repo') != repo_name:
        raise RecordRefused('the record is of repository %r, not %r' % (rec.get('repo'), repo_name))
    kit = rec.get('kit')
    if kit_commit is not None:
        if not isinstance(kit, dict) or kit.get('commit') != kit_commit \
                or kit.get('clean') is not True:
            raise RecordRefused("the record's kit is not the base %s, clean" % kit_commit[:12])
    elif not isinstance(kit, dict) or kit.get('files') != kit_hash:
        raise RecordRefused("the record's kit files are not main's kit's")
    return rec


def _skipped(names):
    """A staging_skipped value as check_record says it."""
    if names is None:
        return 'nothing (no staging landing)'
    if isinstance(names, list):
        return ', '.join(map(str, names)) or 'no step'
    return repr(names)


def checker(root, merge, base, cfg, repo_name, full, docs, tree=None, kit_hash=None,
            staging=False, kit_commit=None):
    """NodeJob's checker for a landing's land job: record -> the record, RecordRefused. What
    main's merged gate would select is read once, here (RecordRefused when main's gate would
    refuse the merge). `kit_commit`: check_record's (a GitHub Actions run's record), and then
    no kit files hash is read."""
    from kitlib.records import gate_ok
    expected, why = expect(root, cfg, base, full, docs, tree=tree, staging=staging)
    if expected is None:
        raise RecordRefused("main's own merged gate would refuse the merge: %s" % why)
    if expected['head'] != merge:
        raise RecordRefused('the landing tree is at %s, not the merge %s'
                            % (str(expected['head'])[:12], merge[:12]))
    gate_config = gate_ok.gate_config(cfg)
    mine = kit_hash if kit_hash is not None or kit_commit is not None else kit_files()

    def check(rec):
        return check_record(tree or root, rec, merge, base, expected, repo_name, mine, gate_config,
                            kit_commit=kit_commit)
    return check

