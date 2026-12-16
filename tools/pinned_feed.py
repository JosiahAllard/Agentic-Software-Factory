"""pinned_feed.py: check named files of a sha256-pinned feed folder before use (docs/plugin-source.md).

  pinned_feed.py verify <folder> --pin <sha256> --file <path> [--file <path> ...]

<pin> is the sha256 of <folder>/SHA256SUMS; each --file is a `/` path below the folder that
SHA256SUMS must list with its own sha256. A thin entry point (ARCHITECTURE.md, Layers): it parses,
calls kitlib.pinnedfeed.verify, prints and exits. `OK <n> files` and each path, or `REFUSED:
<reason>`, go to stdout; a usage error goes to stderr. Exit codes: 0 verified; 1 refused, trust
nothing; 2 usage; 130 Ctrl+C.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kitlib.pinnedfeed import verify                                # noqa: E402

USAGE = 2


class Parser(argparse.ArgumentParser):
    """argparse whose errors print `USAGE:` and exit 2 (a usage error is never worded as a refusal)."""

    def error(self, message):
        self.print_usage(sys.stderr)
        sys.stderr.write('USAGE: %s\n' % message)
        sys.exit(USAGE)


def parser():
    p = Parser(prog='pinned_feed.py', description='Check named files of a sha256-pinned feed folder.')
    sub = p.add_subparsers(dest='verb', required=True)
    v = sub.add_parser('verify', help='check the named files against the pinned SHA256SUMS')
    v.add_argument('folder', help='the feed folder holding SHA256SUMS')
    v.add_argument('--pin', required=True, help='the sha256 of its SHA256SUMS')
    v.add_argument('--file', action='append', required=True, dest='files',
                   help='a / path below the folder to check (repeat for more)')
    return p


def main(argv=None):
    a = parser().parse_args(argv)
    try:
        checked = verify.verify(a.folder, a.pin, a.files)
    except (verify.Refused, OSError) as e:
        print('REFUSED: %s' % e, flush=True)
        return 1
    except KeyboardInterrupt:
        return 130
    print('OK %d files' % len(checked))
    for path in checked:
        print(path)
    return 0


if __name__ == '__main__':
    sys.exit(main())
