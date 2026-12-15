"""pin_bump.py: write a filed pin bump into a worktree (docs/pin-bump.md).

  pin_bump.py -C <worktree> apply <ID>

<ID> is a pin-bump record a producer's landing or promotion filed in this repository's store
(kitlib.landing.pinbump). Its pin text is read from the producer's main checkout and written into
the linked worktree -C names: over the one path "feeds".pins names, or through its cmd. A thin
entry point (ARCHITECTURE.md, Layers): it parses, calls kitlib.landing.pinbump.apply, prints and
exits. Exit codes: 0 written; 1 refused, nothing written; 2 usage; 130 Ctrl+C.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kitlib.git import repo as gitrepo                              # noqa: E402
from kitlib.landing import pinbump                                  # noqa: E402

USAGE = 2


class Parser(argparse.ArgumentParser):
    """argparse whose errors print `USAGE:` and exit 2 (a usage error is never worded as a refusal)."""

    def error(self, message):
        self.print_usage(sys.stderr)
        sys.stderr.write('USAGE: %s\n' % message)
        sys.exit(USAGE)


def parser():
    p = Parser(prog='pin_bump.py', description='Write a filed pin bump into a worktree.')
    p.add_argument('-C', dest='root', default='.', help='the linked worktree (default: here)')
    sub = p.add_subparsers(dest='verb', required=True)
    a = sub.add_parser('apply', help='write the pin of a pin-bump record')
    a.add_argument('id', help='the pin-bump record id')
    return p


def main(argv=None):
    p = parser()
    a = p.parse_args(argv)
    if not a.id.strip() or a.id.startswith('-'):
        p.error('a record id is needed')
    top, why = gitrepo.toplevel(a.root)
    if top is None:
        p.error('-C: %s' % why)
    try:
        code, lines = pinbump.apply(top, a.id.strip())
    except KeyboardInterrupt:
        return 130
    for line in lines:
        print(line, flush=True)
    return code


if __name__ == '__main__':
    sys.exit(main())
