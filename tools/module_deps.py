"""module_deps.py: every Gradle module and C# project edge is one the deps lists allow
(docs/module-map.md "Module deps").

  module_deps.py [-C DIR]      check the checkout's tracked build files against its lists

A thin entry point (ARCHITECTURE.md, Layers): it parses, loads .kit.json and its pieces table,
calls kitlib.modulemap.deps, prints and exits. It writes nothing. Each finding is one
`module_deps: ERROR  ...` or `module_deps: WARN  ...` line (WARN: an unlisted edge at deps-stage
warn), then `module_deps: OK (...)` or `module_deps: FAIL (...)`.
Exit codes: 0 OK (warnings alone included), 1 an error finding, 2 USAGE, refused config, or
`module_deps: NOT CHECKED: ...` (no "modules".deps, no pieces table, a file or form it cannot
read, git could not list the tree).
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kitlib import pieces as P                                      # noqa: E402
from kitlib.config import ConfigError, load as load_config          # noqa: E402
from kitlib.git import repo as gitrepo                              # noqa: E402
from kitlib.modulemap import MapError                               # noqa: E402
from kitlib.modulemap import check as C                             # noqa: E402
from kitlib.modulemap import deps as D                              # noqa: E402

PREFIX = 'module_deps:'


def say(line):
    print(line, flush=True)


class Parser(argparse.ArgumentParser):
    """argparse whose errors print `USAGE:` and exit 2."""

    def error(self, message):
        self.print_usage(sys.stderr)
        sys.stderr.write('USAGE: %s\n' % message)
        sys.exit(2)


def build_parser():
    p = Parser(prog='module_deps.py', description='The module deps check (docs/module-map.md "Module deps").')
    p.add_argument('-C', dest='root', default='.', help='the checkout to check (default .)')
    return p


def main(argv=None):
    a = build_parser().parse_args(argv)
    try:
        top, why = gitrepo.toplevel(os.path.abspath(a.root))
        if not top:
            raise MapError(why)
        cfg = load_config(top)
        table = P.load_repo(top, cfg)
        conf = (cfg.section('modules') or {}).get('deps')
        errors, warnings = D.run(conf, table, C.tree_files(top, untracked=False), C.reader(top))
    except ConfigError as e:
        say('%s refused: kit configuration: %s' % (PREFIX, e))
        return 2
    except (MapError, P.TableError, D.DepsError) as e:
        say('%s NOT CHECKED: %s' % (PREFIX, e))
        return 2
    for line in errors:
        say('%s ERROR  %s' % (PREFIX, line))
    for line in warnings:
        say('%s WARN  %s' % (PREFIX, line))
    if errors:
        say('%s FAIL (%d errors, %d warnings)' % (PREFIX, len(errors), len(warnings)))
        return 1
    say('%s OK (%d pieces, %d warnings)' % (PREFIX, len(D.code_pieces(table)), len(warnings)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
