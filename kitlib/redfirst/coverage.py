"""`redfirst.py --check-runners` (docs/redfirst.md "Checking runners"): whether `.kit.json`
"redfirst".runners take every .NET test file of a tree, checked statically, nothing run.

A test project is a tracked file ending `.Tests.csproj`; its test files are the tracked files ending
`Tests.cs` under its folder, at any depth (a project at the root: the whole tree), each belonging to
the deepest project folder that holds it. For each test file, the first runner that takes it
(kitlib.redfirst.run.taken, the one `--tests` uses) must be a dotnet runner naming its project. A
dotnet runner whose csproj is no tracked file is a finding too. csproj paths are compared by
same_path: case-blind, `\\` read as `/`.

The runners are the tree's own: `.kit.json` as the working tree at -C has it (kitlib.config.load),
written or the defaults (run.runners_for); the files are `git ls-files`. Any checkout, a main one
included: nothing is written. Output is returned as lines; nothing here prints or exits.
"""
import posixpath

from kitlib.config import load as load_config
from kitlib.config.types import ConfigError
from kitlib.git import repo as gitrepo
from kitlib.redfirst import run as R
from kitlib.redfirst import verdict as V
from kitlib.worktree import scratch

PROJECT_END = '.Tests.csproj'
TEST_END = 'Tests.cs'
EXIT_OK, EXIT_FINDINGS = 0, 1         # 1 here is findings, never GREEN (V.EXIT_GREEN)
OK = 'RUNNERS OK - '
BAD = 'RUNNERS BAD - '


def norm(path):
    """A repo-relative path as compared here: `/` for `\\`, normalised, lower case."""
    return posixpath.normpath(path.replace('\\', '/').strip()).lower()


def same_path(a, b):
    return norm(a) == norm(b)


def _folder(proj):
    return proj.rsplit('/', 1)[0] if '/' in proj else ''


def project_of(path, projects):
    """The deepest project in `projects` whose folder holds `path`, or None."""
    best = None
    for proj in projects:
        folder = _folder(proj)
        if folder and not path.startswith(folder + '/'):
            continue
        if best is None or len(folder) > len(_folder(best)):
            best = proj
    return best


def findings(runners, files):
    """`(lines, counts)`: one line per finding; counts `(test files, test projects, runners)`."""
    projects = [f for f in files if f.endswith(PROJECT_END)]
    tracked = {norm(f) for f in files}
    lines, n = [], 0
    for f in files:
        if not f.endswith(TEST_END):
            continue
        proj = project_of(f, projects)
        if proj is None:
            continue
        n += 1
        try:
            sel = R.taken(f, runners)
        except V.Usage as e:
            lines.append('REFUSED       %s  %s' % (f, str(e).splitlines()[0]))
            continue
        if sel is None:
            lines.append('NO RUNNER     %s  (project %s)' % (f, proj))
        elif sel.kind != 'dotnet' or not same_path(sel.runner['csproj'], proj):
            runs = sel.runner['csproj'] if sel.kind == 'dotnet' else 'a %s runner' % sel.kind
            lines.append('WRONG RUNNER  %s  first match %r (%s) runs %s, not %s'
                         % (f, sel.runner['glob'], sel.kind, runs, proj))
    for r in runners:
        if r['kind'] == 'dotnet' and r.get('csproj') and norm(r['csproj']) not in tracked:
            lines.append('NO PROJECT    runner %r: csproj %s is no tracked file'
                         % (r['glob'], r['csproj']))
    return lines, (n, len(projects), len(runners))


def check(where):
    """`(lines, exit code)` for the tree at `where`; V.Usage when it is no checkout or its
    configuration is refused."""
    place = gitrepo.classify(where)
    if place.kind not in (gitrepo.MAIN, gitrepo.LINKED) or not place.top:
        raise V.Usage('usage: %s is in no git checkout (%s%s)'
                      % (where, place.kind, ': ' + place.detail if place.detail else ''))
    top = place.top
    try:
        cfg = load_config(top)
    except ConfigError as e:
        raise V.Usage('refused: kit configuration: %s' % e)
    rc, out, err = scratch.git(top, 'ls-files', '-z')
    if rc != 0:
        raise V.Usage('refused: git ls-files failed in %s: %s' % (top, err or 'exit %d' % rc))
    runners, _ = R.runners_for(cfg)
    lines, (n, m, k) = findings(runners, [f for f in out.split('\0') if f])
    if lines:
        return lines + [BAD + '%d finding(s); set %s (docs/redfirst.md "Checking runners")'
                        % (len(lines), R.KEY)], EXIT_FINDINGS
    return [OK + '%d test file(s) in %d test project(s), %d runner(s)' % (n, m, k)], EXIT_OK
