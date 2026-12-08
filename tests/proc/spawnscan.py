"""The reader of process starts that tests/proc/test_spawn_sites.py and
tests/hubsite/test_package.py share: a helper, not a test module, so importing it runs no tests.

  scan_source(text, rel)    [(rel, function, what, line)] for one module's source
  locale_decoded(text, rel) [(rel, line, tool)] of console-tool runs decoded by text=True alone

What it finds and what it cannot see: tests/proc/test_spawn_sites.py, its docstring.
"""
import ast

SPAWNERS = ('run', 'Popen', 'call', 'check_call', 'check_output', 'getoutput', 'getstatusoutput')
# Windows console tools whose pipe output is in a console code page, never the locale's
# (kitlib.platform.windows.console.output_encoding)
CONSOLE_TOOLS = ('powershell', 'schtasks', 'icacls')
OS_STARTS = ('system', 'startfile', 'popen')
ASYNC_STARTS = ('create_subprocess_exec', 'create_subprocess_shell')
POOLS = ('ProcessPoolExecutor',)


class _Scan(ast.NodeVisitor):
    """Collects (function, what, line) for one module."""

    def __init__(self):
        self.where = []                 # the enclosing classes and functions
        self.modules = set()            # the names `subprocess` is imported under
        self.os_names = set()
        self.called = set()             # id() of the Attribute nodes that are a call's function
        self.found = []

    def add(self, what, node):
        self.found.append(('.'.join(self.where) or '<module>', what, node.lineno))

    def scoped(self, node):
        self.where.append(node.name)
        self.generic_visit(node)
        self.where.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = scoped

    def visit_Import(self, node):
        for a in node.names:
            top = a.name.split('.')[0]
            if a.name == 'subprocess':
                self.modules.add(a.asname or 'subprocess')
            elif a.name == 'os':
                self.os_names.add(a.asname or 'os')
            elif top == 'multiprocessing':
                self.add('import multiprocessing', node)

    def visit_ImportFrom(self, node):
        mod = node.module or ''
        for a in node.names:
            if mod == 'subprocess' and a.name in SPAWNERS + ('*',):
                self.add('from subprocess import %s' % a.name, node)
            elif mod == 'os' and (a.name in OS_STARTS or a.name.startswith('spawn')):
                self.add('from os import %s' % a.name, node)
            elif mod.split('.')[0] == 'multiprocessing':
                self.add('import multiprocessing', node)
            elif a.name in POOLS + ASYNC_STARTS:
                self.add('from %s import %s' % (mod, a.name), node)

    def spawner(self, node):
        """'subprocess.run' when node is <a subprocess name>.<spawner>, else None."""
        if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                and node.value.id in self.modules and node.attr in SPAWNERS):
            return 'subprocess.%s' % node.attr
        return None

    def visit_Call(self, node):
        what = self.spawner(node.func)
        if what:
            self.called.add(id(node.func))
            if not any(k.arg == 'creationflags' for k in node.keywords):
                self.add(what, node)
        self.generic_visit(node)

    def visit_Attribute(self, node):
        what = self.spawner(node)
        if what and id(node) not in self.called:
            self.add('ref %s' % what, node)
        elif (isinstance(node.value, ast.Name) and node.value.id in self.os_names
              and (node.attr in OS_STARTS or node.attr.startswith('spawn'))):
            self.add('os.%s' % node.attr, node)
        elif node.attr in ASYNC_STARTS + POOLS:
            self.add(node.attr, node)
        self.generic_visit(node)

    def visit_Name(self, node):
        if node.id in ASYNC_STARTS + POOLS:
            self.add(node.id, node)


def scan_source(text, rel):
    """[(rel, function, what, line)] for one module's source."""
    scan = _Scan()
    tree = ast.parse(text, rel)
    for node in ast.walk(tree):         # the imports first: a function may use a later import
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name == 'subprocess':
                    scan.modules.add(a.asname or 'subprocess')
                elif a.name == 'os':
                    scan.os_names.add(a.asname or 'os')
    scan.visit(tree)
    return [(rel, func, what, line) for func, what, line in scan.found]


def _tool(node, lists):
    """The CONSOLE_TOOLS name an argv expression starts with, or None: a list literal, a name
    bound to one at module level (`lists`), or either with more added (`POWERSHELL + [script]`)."""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _tool(node.left, lists)
    if isinstance(node, ast.Name):
        node = lists.get(node.id)
    if isinstance(node, ast.List) and node.elts and isinstance(node.elts[0], ast.Constant):
        first = str(node.elts[0].value).lower()
        first = first[:-4] if first.endswith('.exe') else first
        return first if first in CONSOLE_TOOLS else None
    return None


def locale_decoded(text, rel):
    """[(rel, line, tool)] of every call, through any name, whose argv starts with one of
    CONSOLE_TOOLS and that asks for text (text= or universal_newlines=) with no encoding=: such
    output is read in the locale code page, which these tools never write."""
    tree = ast.parse(text, rel)
    lists = {t.id: n.value for n in tree.body if isinstance(n, ast.Assign)
             for t in n.targets if isinstance(t, ast.Name)}
    found = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and node.args):
            continue
        tool = _tool(node.args[0], lists)
        kws = {k.arg for k in node.keywords}
        if tool and kws & {'text', 'universal_newlines'} and 'encoding' not in kws:
            found.append((rel, node.lineno, tool))
    return found
