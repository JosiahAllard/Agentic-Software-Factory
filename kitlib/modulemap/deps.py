"""kitlib.modulemap.deps: every Gradle module and C# project edge is one the deps lists allow
(docs/module-map.md "Module deps").

The lists file `.kit.json` "modules".deps names holds `piece`, `deps` and `deps-stage` lines
(every other line is another reader's and is ignored). A piece's build edges are its build
file's; each must be on a `deps <piece> | <dep>` line. An edge the lists do not name warns while
the lists say `deps-stage warn` and fails at `deps-stage refuse`; everything else fails at either
stage: a code piece with no `piece` line, a `piece` or `deps` line for no such piece, a listed dep
the build no longer has, a probe or link edge listed with no note, a kind note (`compileOnly`,
`test-only`) the edge's Gradle configurations contradict, a malformed line of the three kinds,
and a csproj that is no C# piece's (or a C# piece with none).

The pieces are the pieces table's (kitlib.pieces; the caller loads it and passes it in) of kind
gradle and dotnet. The forms read, and no others:
- a Gradle edge: `project(":x")`, `project(path = ":x")`, with `configuration = "c"` beside it or
  not, and the accessor `projects.x` (`projects.fooBar` is `:foo-bar`). Any other `project(...)`
  raises DepsError, so a new form is read, not skipped;
- a Gradle script: a module's build.gradle.kts, the scripts it applies (applied_scripts' forms)
  and the scripts those apply, each with its Kotlin comments and strings taken out (kotlin_code);
- the root build.gradle.kts, when the file list has one: the edges in its `subprojects { }` and
  `allprojects { }` blocks, and in the scripts those apply, are every module's; so are those
  blocks in a script the root applies. Its other edges are the root project's, which is no piece;
- a csproj: ProjectReference and Compile Includes, single- or double-quoted, its XML comments out;
  an Include holding a `$(`, `@(` or `%(` form other than a leading `$(MSBuildThisFileDirectory)`
  raises DepsError;
- Directory.Build.props: the same, from each one in the project's folder or above it that the
  file list has, as if in the csproj (a relative Include is the project's,
  `$(MSBuildThisFileDirectory)` the props file's). No Condition is evaluated.

Edges, besides those build edges:
- probe: a module applying (`id("...")`) one of the config's probe `plugins` gets each project
  edge of the probe `script` (a convention plugin's), as a test-only edge;
- link: a csproj Compile item whose file sits in another C# project's folder.

Not checked here: that every Gradle module is in the pieces table (a repository keeps its own
check for that); the csproj side is (csproj_errors).

`read(rel)` gives a file's text or None (check.reader). A required file that reads None, an
optional one the file list has that reads None, and a form the reader cannot read are DepsError:
the check never passes by default.
"""
import posixpath
import re

from .detectors.csproj import COMMENT as XML_COMMENT

ROOT_BUILD = 'build.gradle.kts'
MODULE_BUILD = 'build.gradle.kts'
DIRECTORY_PROPS = 'Directory.Build.props'
THIS_FILE_DIR = '$(MSBuildThisFileDirectory)'
CODE_KINDS = ('gradle', 'dotnet')
STAGES = ('warn', 'refuse')
PIECES_TABLE = 'the pieces table (.kit.json "pieces")'


class DepsError(ValueError):
    """The check cannot read what it checks: a missing setting, an unreadable file or a form the
    reader does not know. The tool reports it as NOT CHECKED."""


class Lists(object):
    """The piece, deps and deps-stage lines of a lists text. `errors` holds one line per malformed
    line of those kinds, `<where>:<line number>: ...`; other lines are ignored."""

    def __init__(self, text, where='lists'):
        self.pieces, self.deps, self.stage, self.errors = [], {}, None, []
        for n, line in enumerate(text.splitlines(), 1):
            s = line.strip()
            kind, _, rest = s.partition(' ')
            if kind not in ('piece', 'deps', 'deps-stage'):
                continue
            f = [x.strip() for x in rest.split('|', 2)]
            bad = None
            if kind == 'piece':
                if len(f) > 1 or not f[0]:
                    bad = 'a piece line is "piece <id>"'
                else:
                    self.pieces.append(f[0])
                    self.deps.setdefault(f[0], {})
            elif kind == 'deps':
                if len(f) < 2 or not f[0] or not f[1]:
                    bad = 'a deps line is "deps <piece> | <dep>" with an optional "| <note>"'
                else:
                    self.deps.setdefault(f[0], {})[f[1]] = f[2] if len(f) > 2 else ''
            elif len(f) > 1 or f[0] not in STAGES:
                bad = 'a deps-stage line is "deps-stage warn" or "deps-stage refuse"'
            else:
                self.stage = f[0]
            if bad:
                self.errors.append('%s:%d: %s: %s' % (where, n, bad, s))


# ---- Gradle -----------------------------------------------------------------------------------

KOTLIN_TOKEN = re.compile(r'''"""[\s\S]*?"""|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])'|//[^\n]*|/\*[\s\S]*?\*/''')
PLAIN_STRING = re.compile(r'"[\w./:-]*"$')


def kotlin_code(text):
    """`text` with its comments gone and every string blanked but a plain name or path: so a `//` or
    a `project(...)` inside a string is neither a comment nor an edge, and `project(":$name")`
    reads as the form it is not."""
    def keep(m):
        t = m.group(0)
        return '' if t[0] == '/' else t if PLAIN_STRING.match(t) else '""'
    return KOTLIN_TOKEN.sub(keep, text)


def blocks(code, head):
    """The bodies of the `{ ... }` blocks the regex `head` opens in `code` (kotlin_code's)."""
    out = []
    for m in head.finditer(code):
        depth, i = 1, m.end()
        while depth and i < len(code):
            depth += {'{': 1, '}': -1}.get(code[i], 0)
            i += 1
        out.append(code[m.end():i - 1])
    return out


APPLY_FROM = re.compile(r'apply\(\s*from\s*=\s*([^\n]*)\)')
APPLY_BLOCK = re.compile(r'(?<![\w.])apply\s*\{')
FROM_CALL = re.compile(r'(?<![\w.])from\(\s*([^\n]*)\)')
APPLY_ROOT = re.compile(r'^rootDir\.resolve\("([^"]+)"\)$')
APPLY_OWN = re.compile(r'^(?:layout\.projectDirectory\.file|file)\("([^"]+)"\)$')
EVERY_MODULE_BLOCK = re.compile(r'(?<!\w)(?:sub|all)projects\s*\{')
PROJECT_CALL = re.compile(r'\bproject\(')
PROJECT_PATH = re.compile(r'\s*(?:configuration\s*=\s*"[\w.-]*"\s*,\s*)?(?:path\s*=\s*)?":([\w-]+)"')
PROJECT_ACCESSOR = re.compile(r'(?<![\w.])projects\.(\w+)')
CONFIG_BEFORE = re.compile(r'(\w+)\(\s*(?:testFixtures\(\s*)?$')


def applied_scripts(build_text, module_dir):
    """The repo-relative paths of the script files a script applies, by `apply(from = ...)` or
    `from(...)` in an `apply { }` block: `rootDir.resolve("x")` is x, and
    `layout.projectDirectory.file("x")` or `file("x")` is x in `module_dir`, in a nested script too.
    Any other form raises DepsError, so a new one is read, not skipped."""
    code = kotlin_code(build_text)
    out = []
    args = APPLY_FROM.findall(code)
    for body in blocks(code, APPLY_BLOCK):
        args += FROM_CALL.findall(body)
    for arg in args:
        arg = arg.strip()
        m, own = APPLY_ROOT.match(arg), APPLY_OWN.match(arg)
        if m:
            out.append(m.group(1))
        elif own:
            out.append(posixpath.normpath(posixpath.join(module_dir, own.group(1))))
        else:
            raise DepsError('apply from %s: a form module_deps cannot resolve' % arg)
    return out


def applied_texts_of(text, module_dir, read):
    """The texts of the scripts `text` applies and of those they apply, each script once; `read`
    gives a script's text (or raises)."""
    out, seen, todo = [], set(), [text]
    while todo:
        for path in applied_scripts(todo.pop(), module_dir):
            if path not in seen:
                seen.add(path)
                todo.append(read(path))
                out.append(todo[-1])
    return out


def every_module_texts(root_text, read):
    """The texts whose edges are every module's: the `subprojects { }` and `allprojects { }` blocks
    of the root build file and of the scripts it applies, and the scripts those blocks apply."""
    out = []
    for script in [root_text] + applied_texts_of(root_text, '', read):
        for body in blocks(kotlin_code(script), EVERY_MODULE_BLOCK):
            out += [body] + applied_texts_of(body, '', read)
    return out


def project_uses(text):
    """[(Gradle project name, configuration)] a script's text depends on, the configuration the
    function the edge is an argument of (`compileOnly(project(":x"))`, `testImplementation(
    testFixtures(project(":x")))`), or '?' when it is not one call's argument. A `project(...)` no
    read form fits raises DepsError."""
    code = kotlin_code(text)

    def config(src, at):
        m = CONFIG_BEFORE.search(src, max(0, at - 80), at)
        return m.group(1) if m else '?'

    out = []
    for call in PROJECT_CALL.finditer(code):
        m = PROJECT_PATH.match(code, call.end())
        if not m:
            raise DepsError('project(%s: a form module_deps cannot read' % code[call.end():][:40])
        out.append((m.group(1), config(code, call.start())))
    no_strings = re.sub(r'"[^"\n]*"', '""', code)
    for a in PROJECT_ACCESSOR.finditer(no_strings):
        out.append((re.sub('[A-Z]', lambda c: '-' + c.group(0).lower(), a.group(1)), config(no_strings, a.start())))
    return out


def project_names(text):
    """The Gradle project names a script's text depends on (project_uses')."""
    return [name for name, _ in project_uses(text)]


def applies_probe(build_text, plugins):
    """Whether a build file applies one of the probe `plugins` by `id("...")`."""
    if not plugins:
        return False
    pat = re.compile(r'id\("(?:%s)"\)' % '|'.join(re.escape(p) for p in plugins))
    return pat.search(kotlin_code(build_text)) is not None


def gradle_edges(build_text, own, applied_texts=(), probe=None):
    """{gradle project name: 'build' | 'probe'} a module's build file gives it, `own` its name:
    its own edges and those of `applied_texts` are build edges; `probe` is (script text, plugin
    ids) or None."""
    out = {m: 'build' for m in project_names(build_text) if m != own}
    for applied in applied_texts:
        for m in project_names(applied):
            if m != own:
                out.setdefault(m, 'build')
    if probe and applies_probe(build_text, probe[1]):
        for m in project_names(probe[0]):
            if m != own:
                out.setdefault(m, 'probe')
    return out


def gradle_configs(build_text, own, applied_texts=(), probe=None):
    """{gradle project name: set of configurations} a module's build file gives it, as gradle_edges
    reads its edges: the probe edges' configuration is the probe script's."""
    out = {}
    texts = [build_text] + list(applied_texts)
    if probe and applies_probe(build_text, probe[1]):
        texts.append(probe[0])
    for text in texts:
        for name, conf in project_uses(text):
            if name != own:
                out.setdefault(name, set()).add(conf)
    return out


# ---- csproj -----------------------------------------------------------------------------------

# A property, item or metadata form: read literally it names no file, so the edge would drop.
MSBUILD_FORM = re.compile(r'[$@%]\(')

def csproj_edges(text, proj_dir, file_dir=None):
    """(the repo-relative paths of its ProjectReference csprojs, of its Compile items) in a csproj
    or a props file's `text`, resolved against the project's folder `proj_dir`, and
    `$(MSBuildThisFileDirectory)` against the folder `file_dir` of that file (`proj_dir` unless
    given)."""
    text = XML_COMMENT.sub('', text)

    def resolve(inc):
        inc = inc.replace('\\', '/')
        rest = inc[len(THIS_FILE_DIR):] if inc.startswith(THIS_FILE_DIR) else inc
        if MSBUILD_FORM.search(rest):
            raise DepsError('Include="%s": an MSBuild $( ), @( ) or %%( ) form module_deps cannot resolve' % inc)
        if rest is not inc:
            return posixpath.normpath(posixpath.join(proj_dir if file_dir is None else file_dir, rest))
        return posixpath.normpath(posixpath.join(proj_dir, inc))

    def includes(tag):
        return [i for _, i in re.findall(r"""<%s\b[^>]*?\sInclude\s*=\s*(["'])(.+?)\1""" % tag, text)]

    refs = [resolve(i) for i in includes('ProjectReference')]
    compiles = [resolve(one) for i in includes('Compile') for one in i.split(';')]
    return refs, compiles


def props_paths(proj_dir):
    """The Directory.Build.props paths MSBuild's search from the folder `proj_dir` goes through."""
    out, d = [], proj_dir
    while True:
        out.append(posixpath.join(d, DIRECTORY_PROPS))
        if not d:
            return out
        d = posixpath.dirname(d)


# ---- the build graph --------------------------------------------------------------------------

def _required(read):
    def get(rel):
        text = read(rel)
        if text is None:
            raise DepsError('%s cannot be read' % rel)
        return text
    return get


def _optional(read, files):
    def get(rel):
        if rel not in files:
            return ''
        text = read(rel)
        if text is None:
            raise DepsError('%s is in the file list but cannot be read' % rel)
        return text
    return get


def code_pieces(t):
    return [pid for pid in t.ids() if t.get(pid)['kind'] in CODE_KINDS]


def _gradle(t, read, files, probe, reader):
    """{piece: reader(build text, own name, applied texts, probe)} for each Gradle piece, the
    names mapped back to piece ids (an unknown one as `:name`)."""
    need, maybe = _required(read), _optional(read, set(files))
    by_gradle = {t.get(pid)['gradle'].lstrip(':'): pid for pid in t.ids() if t.get(pid)['kind'] == 'gradle'}
    pieces = [pid for pid in code_pieces(t) if t.get(pid)['kind'] == 'gradle']
    if not pieces:
        return {}
    probe_in = (need(probe['script']), probe.get('plugins', ())) if probe else None
    every_module = every_module_texts(maybe(ROOT_BUILD), need)
    out = {}
    for pid in pieces:
        build = need(t.path(pid, MODULE_BUILD))
        applied = applied_texts_of(build, t.dir(pid), need) + every_module
        got = reader(build, t.get(pid)['gradle'].lstrip(':'), applied, probe_in)
        out[pid] = {by_gradle.get(m, ':' + m): v for m, v in got.items()}
    return out


def build_edges(t, read, files, probe=None):
    """{piece: {dep piece: 'build' | 'probe' | 'link'}} for every Gradle and C# piece of table `t`;
    `files` the repository's file list, `probe` the config's {script, plugins} or None."""
    need, maybe = _required(read), _optional(read, set(files))
    out = _gradle(t, read, files, probe, gradle_edges)
    for pid in code_pieces(t):
        if t.get(pid)['kind'] != 'dotnet':
            continue
        refs, compiles = csproj_edges(need(t.path(pid, pid + '.csproj')), t.dir(pid))
        for props in props_paths(t.dir(pid)):
            more = csproj_edges(maybe(props), t.dir(pid), posixpath.dirname(props))
            refs, compiles = refs + more[0], compiles + more[1]
        edges = {}
        for r in refs:
            if t.piece_of(r) != pid:
                edges[t.piece_of(r) or r] = 'build'
        for c in compiles:
            owner = t.piece_of(c)
            if owner and owner != pid and t.get(owner)['kind'] == 'dotnet':
                edges.setdefault(owner, 'link')
        out[pid] = edges
    return out


def build_configs(t, read, files, probe=None):
    """{piece: {dep piece: set of Gradle configurations}} for every Gradle piece of table `t`."""
    return _gradle(t, read, files, probe, gradle_configs)


# ---- the rules --------------------------------------------------------------------------------

# The kind notes a deps line may open with, and the configurations that make each true.
MAIN_CONFIGS = ('api', 'implementation', 'runtimeOnly', 'compile', 'runtime')
TEST_ONLY_NOTE = 'test-only'
COMPILE_ONLY_NOTE = 'compileOnly'


def is_test_config(conf, test_configs=()):
    return conf.startswith('test') or conf in test_configs


def kind_errors(lists, configs, test_configs=()):
    """Errors for each deps line whose note opens with `compileOnly` or `test-only` while the build's
    configurations (build_configs') for that edge say otherwise: compileOnly means a compileOnly
    configuration and no main one; test-only means every configuration is a test one (test*, or
    one of `test_configs`). Edges the build has not are check's."""
    errors = []
    for pid, listed in sorted(lists.deps.items()):
        for d, note in sorted(listed.items()):
            confs = configs.get(pid, {}).get(d)
            if not confs:
                continue
            word = re.match(r'[\w-]+', note)
            word = word.group(0) if word else ''
            if word == COMPILE_ONLY_NOTE and ('compileOnly' not in confs or confs & set(MAIN_CONFIGS)):
                errors.append('%s -> %s: noted compileOnly, but the build configures it %s (fix the note, or the '
                              'edge)' % (pid, d, ', '.join(sorted(confs))))
            elif word == TEST_ONLY_NOTE and not all(is_test_config(c, test_configs) for c in confs):
                errors.append('%s -> %s: noted test-only, but the build configures it %s (fix the note, or the '
                              'edge)' % (pid, d, ', '.join(sorted(confs))))
    return errors


def csproj_errors(t, csproj_paths):
    """The real csproj set (`csproj_paths`, repo-relative) against the table's C# pieces: each
    csproj is `<dir>/<id>.csproj` of a dotnet piece, and each dotnet piece has its csproj. So a
    project cannot drop out of the pieces table, and with it out of the deps check, unnoticed."""
    errors = []
    have = set(csproj_paths)
    for path in sorted(have):
        pid = t.piece_of(path)
        if pid is None or t.get(pid)['kind'] != 'dotnet' or t.path(pid, pid + '.csproj') != path:
            errors.append('%s: a csproj that is no C# piece\'s <dir>/<id>.csproj (add its piece to %s, '
                          'and its piece and deps lines)' % (path, PIECES_TABLE))
    for pid in t.ids():
        if t.get(pid)['kind'] == 'dotnet' and t.path(pid, pid + '.csproj') not in have:
            errors.append('%s: a C# piece with no tracked %s.csproj' % (pid, pid))
    return errors


def check(ids, lists, edges):
    """(errors, warnings): `ids` the Gradle and C# pieces, `lists` a Lists, `edges` build_edges'."""
    errors, warnings = list(lists.errors), []
    if lists.stage not in STAGES:
        errors.append('the lists have no deps-stage warn|refuse line')
    for pid in ids:
        if pid not in lists.pieces:
            errors.append('%s: no piece line (every Gradle module and C# project has one)' % pid)
    for pid in lists.deps:
        if pid not in ids:
            errors.append('piece %s: no Gradle module or C# project of that id' % pid)
    for pid in ids:
        listed = lists.deps.get(pid, {})
        have = edges.get(pid, {})
        for d, kind in sorted(have.items()):
            if d not in listed:
                msg = '%s -> %s: a %s edge no deps line lists (only the owner adds one: fix the edge, ' \
                      'or ask for its grant line "deps %s | %s")' % (pid, d, kind, pid, d)
                (errors if lists.stage == 'refuse' else warnings).append(msg)
            elif kind != 'build' and not listed[d]:
                errors.append('%s -> %s: a %s edge, listed with no note saying what it is' % (pid, d, kind))
        for d in listed:
            if d not in have:
                errors.append('%s -> %s: listed, but the build has no such edge (remove the deps line)' % (pid, d))
    return errors, warnings


def lists_path(conf, t):
    """The lists file's repo-relative path: `lists` a path, or {piece, path} in the table."""
    lists = conf['lists']
    if isinstance(lists, dict):
        try:
            return t.path(lists['piece'], lists['path'])
        except KeyError as e:
            raise DepsError('"modules".deps.lists: %s' % e.args[0])
    return posixpath.normpath(lists.replace('\\', '/'))


def run(conf, t, files, read):
    """(errors, warnings) for the repository: `conf` its `.kit.json` "modules".deps (None: not
    configured), `t` its pieces table, `files` its tracked file list, `read` check.reader's."""
    if not conf or not conf.get('lists'):
        raise DepsError('.kit.json has no "modules".deps naming the lists (docs/module-map.md "Module deps")')
    where = lists_path(conf, t)
    lists = Lists(_required(read)(where), where)
    probe = conf.get('probe')
    ids = code_pieces(t)
    errors, warnings = check(ids, lists, build_edges(t, read, files, probe))
    errors += kind_errors(lists, build_configs(t, read, files, probe), conf.get('test_configs') or ())
    errors += csproj_errors(t, [f for f in files if f.endswith('.csproj')])
    return errors, warnings
