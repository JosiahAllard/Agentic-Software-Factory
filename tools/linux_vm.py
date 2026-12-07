"""linux_vm.py: a test run on the reference VM, the Hyper-V guest kit-linux-ref, which is started
for the run and stopped after it unless the owner started it (docs/linux-support-plan.md
"Running tests on the reference VM").

  linux_vm.py run -C <worktree> --repo R --slug S [--rev REV] -- <command...>
        books the machine lock (kind test, resource vm:kit-linux-ref, waiting up to 60 min),
        starts the VM when it is off, syncs REV (default HEAD) of the worktree into
        ~/kit-runs/<slug> on it, runs the command there (each word one word: shell syntax goes in
        `bash -c '...'`) and the containment probe, removes the folder, lists any pmkit-* unit or
        kitvm python3 process left (LEFT BEHIND lines), and stops the VM when the kit started it
        and no other run holds or waits for it
  linux_vm.py sweep
        stops the VM when the kit started it and no run holds it (the hub's linux-vm-sweep job)

A thin entry point (ARCHITECTURE.md, Layers): it parses, calls kitlib.tooldeps.linuxvm, prints and
exits. Exit codes of run: the command's own (last line `linux_vm: the command exited N`); 1 when
the machine lock stopped the run; 2 usage; 3 the VM could not be used and nothing ran (off
Windows, a Hyper-V refusal, a Get-VM or Start-VM with no answer in 30 s, a VM neither Off nor
Running, no ssh answer in 180 s or ssh refusing the key, the marker not written, the sync failed,
the VM lock not had in time); 4 the machine lock's own 1 or 2; the lock's 6, 8, 10, 11 and 12 as
they are; 130 Ctrl+C. An ssh that fails mid-command exits 255, which reads as the command's.
Exit codes of sweep: 0 stopped, nothing to do or skipped; 1 a call failed; 2 usage.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kitlib.tooldeps import linuxvm                                 # noqa: E402

USAGE = 2


class Parser(argparse.ArgumentParser):
    """argparse whose errors print `USAGE:` and exit 2."""

    def error(self, message):
        self.print_usage(sys.stderr)
        sys.stderr.write('USAGE: %s\n' % message)
        sys.exit(USAGE)


def build_parser():
    p = Parser(prog='linux_vm.py', description='A test run on the reference VM kit-linux-ref '
                                               '(docs/linux-support-plan.md).')
    sub = p.add_subparsers(dest='verb', metavar='{run,sweep}')
    sub.required = True
    r = sub.add_parser('run', help='run a command on the VM: ... -- <command...>')
    r.add_argument('-C', dest='root', default='.', help='the worktree (default: here)')
    r.add_argument('--repo', required=True, help='the repository, for the machine lock')
    r.add_argument('--slug', required=True, help='the run\'s name: the lock slug and the folder')
    r.add_argument('--rev', default=None, help='the commit to sync (default: HEAD)')
    sub.add_parser('sweep', help='stop the VM when the kit started it and no run holds it')
    return p


def main(argv=None, out=None, run=None, sweep=None):
    """`run` and `sweep` are seams for tests (linuxvm.run and linuxvm.sweep's signatures)."""
    out = sys.stdout if out is None else out

    def say(line):
        out.write(line + '\n')
        out.flush()
    argv = list(sys.argv[1:] if argv is None else argv)
    command = []
    if '--' in argv:
        i = argv.index('--')
        argv, command = argv[:i], argv[i + 1:]
    parser = build_parser()
    a = parser.parse_args(argv)
    try:
        if a.verb == 'sweep':
            if command:
                parser.error('sweep takes no command')
            return (sweep or linuxvm.sweep)(say=say)
        if not command:
            parser.error('run needs a command after --')
        return (run or linuxvm.run)(os.path.abspath(a.root), a.repo, a.slug, command,
                                    rev=a.rev, say=say)
    except KeyboardInterrupt:
        return 130


if __name__ == '__main__':
    sys.exit(main())
