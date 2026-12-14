"""The gate job's side that reads the gate and record modules (docs/load-nodes.md "Gating a
branch on a node"), kept out of box, job and dispatch: the lock tool imports those
(tools/machine_lock.py, `run` sending a run to a node) and every module it reaches at any depth is
a lock path (kitlib.lock.release.LOCK_PATHS, tests/lock/test_release.py LockPaths), so a gate or
record module imported there would make each of them one. Only tools/node.py (main) and
optional/loadnode/loadnode.py `job` (the node's job runner) import this.

  main      gate_facts and repo_of read what the checkout's own gate would; import_gate_record
            takes a node's record into the checkout's record folder (NodeJob's importer)
  node      read_record reads the record the node's gate.py --full wrote (box.run_gate's verify)
"""
from kitlib.loadnode import registry
from kitlib.loadnode.job import EXIT_USAGE, JobError, RecordRefused


def read_record(root, commit):
    """The gate-OK record of a --full pass of `commit` in the checkout `root`, as
    gate_ok.verify_full reads it: (record, None) or (None, why)."""
    from kitlib.records import gate_ok
    return gate_ok.verify_full(root, commit)


def gate_facts(top):
    """What a gate job of the checkout `top` sends: {repo, kind, remote, main, base, slug}, read
    as its own gate reads them (its `.kit.json`, place.repo_name, the gate's lock kind, the
    default base: kitlib.config.work_base_ref, as a full hash, and `main` the branch it names).
    JobError(EXIT_USAGE) naming what cannot be read or does not resolve."""
    import kitlib.config as kconfig
    from kitlib.config.types import ConfigError
    from kitlib.git import refs
    from kitlib.records import place
    try:
        cfg = kconfig.load(top)
        kind = cfg.section('gate').get('kind')
        # the base work lands on: main, or the staging branch (main while staging is turned on)
        ref, main, why = kconfig.work_base_ref(cfg, top)
        if ref is None:
            raise ConfigError(why)
    except ConfigError as e:
        raise JobError(EXIT_USAGE, 'the config of %s cannot be read: %s' % (top, e))
    base, why = refs.resolve(ref, top)
    if not base:
        raise JobError(EXIT_USAGE, 'the default base of %s does not resolve (%s): neither %s/%s '
                       'nor %s' % (top, why, cfg.remote, main, main))
    branch, _ = refs.current_branch(top)
    slug = place.slug_of(branch or 'detached')
    return {'repo': place.repo_name(cfg, top), 'kind': kind, 'remote': cfg.remote or '',
            'main': main, 'base': base,
            'slug': slug if registry.repo_ok(slug) else 'gate'}


def repo_of(top):
    """The repository name the gate of the checkout `top` writes in its records
    (place.repo_name), or None when its config cannot be read."""
    import kitlib.config as kconfig
    from kitlib.config.types import ConfigError
    from kitlib.records import place
    try:
        return place.repo_name(kconfig.load(top), top)
    except ConfigError:
        return None


def import_gate_record(top, rec, commit, ran_on, repo_name):
    """Take the gate-OK record `rec` a node's gate wrote for `commit` into the record folder of
    the checkout `top` (kitlib.records.gate_ok.import_checked: a --full pass, checked against the
    gate config main reads at the commit; with no record folder, the .git copy and a warning):
    `(path, [warnings])`; a refusal is job.RecordRefused. A record whose kit commit is not main's
    kit's is taken with a warning: the config hash check is what refuses."""
    from kitlib.gate import runner
    from kitlib.records import gate_ok
    try:
        path, warnings = gate_ok.import_checked(top, rec, commit, ran_on, repo_name)
    except gate_ok.RecordError as e:
        raise RecordRefused(str(e)) from e
    warnings = list(warnings)
    theirs = (rec.get('kit') or {}).get('commit') if isinstance(rec.get('kit'), dict) else None
    try:
        mine = runner.kit_identity().get('commit')
    except Exception:                   # noqa: BLE001 - only a warning rides on it
        mine = None
    if theirs and mine and theirs != mine:
        warnings.append("the node's kit is at %s and this machine's at %s; the record's gate "
                        "config matched, so it is taken" % (str(theirs)[:12], str(mine)[:12]))
    return path, warnings
