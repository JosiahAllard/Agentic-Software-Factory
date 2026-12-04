"""hub.py: the hub server of this machine (kitlib.hubsite) and the verbs that ask it.

  hub.py serve | status | setup | open | unpair | stop | restart
  hub.py questions | answer | todos | stories | inbox | pages | approvals | handoffs
         | skill-edit | pending | wait | validate

What each verb does and prints: kitlib/hubsite/cli/ (its package docstring lists the verbs by
module, with the shared --port, --json and --if-version rules and the exit codes; each module's
docstring has its verbs); `hub.py <verb> --help` gives each verb's options. The parser is
tools/_hub_args.py.

A thin entry point (ARCHITECTURE.md, Layers): it parses, calls kitlib.hubsite.cli with `OUT`,
the one writer of its lines, and exits with the code the verb returns. Exit codes: 0 ok;
1 refused; 2 usage error or a machine config that cannot be read; 3 the server is not running
(the start command is printed), or `restart` started nothing; 4 a wait, stop or restart ran out
of time (kitlib/hubsite/cli/__init__.py).
"""
import functools
import json
import os
import sys

TOOLS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(TOOLS))
if TOOLS not in sys.path:       # loaded by path (a test, the server's self-check): _hub_args, _host
    sys.path.insert(1, TOOLS)

import _hub_args                                                   # noqa: E402
from kitlib.config.types import ConfigError                        # noqa: E402
from kitlib.hubclient import client, scrub                         # noqa: E402
from kitlib.hubclient import errors as huberrors                   # noqa: E402
from kitlib.hubsite.cli import approvals, asks, common, pages, server, setup, usage  # noqa: E402

INTERRUPTED = 'interrupted'             # Ctrl+C anywhere else (a verb, or serve before it served)


class Out:
    """The writer of every line the tool and its verbs print (kitlib/hubsite/cli/__init__.py):
    each form writes as the verb that uses it always has, a closed console included."""

    @staticmethod
    def line(text, err=False):
        """A plain print to stdout, or stderr with `err`."""
        print(text, file=sys.stderr if err else sys.stdout)

    @staticmethod
    def put(text):
        """One line to stdout; a character the console cannot show is written as its escape."""
        try:
            print(text)
        except UnicodeEncodeError:
            enc = getattr(sys.stdout, 'encoding', None) or 'ascii'
            print(text.encode(enc, 'backslashreplace').decode(enc))

    @staticmethod
    def raw(text):
        """`pages show`'s page to stdout, as written; an unshowable character as its escape."""
        try:
            sys.stdout.write(text + '\n')
        except UnicodeEncodeError:
            enc = getattr(sys.stdout, 'encoding', None) or 'ascii'
            sys.stdout.write(text.encode(enc, 'backslashreplace').decode(enc) + '\n')

    @staticmethod
    def say(text, err=False):
        """One line of `serve` to the console (stderr with `err`). A console that was closed
        while the server served must not change how the server ends: the line is lost, nothing
        else."""
        try:
            print(text, file=sys.stderr if err else sys.stdout, flush=True)
        except (OSError, ValueError):
            pass


OUT = Out()


def _adapter_module():
    """The host adapter's module (tools/_host.py), for the server's push notifications."""
    import _host
    return _host.adapter_module()


def _machine_sources(sync=True):
    """The machine's Sources (kitlib.hubjobs), for `serve` alone: the server stack loads here."""
    from kitlib import hubjobs
    return hubjobs.machine_sources(sync=sync)


VERBS = {'serve': functools.partial(server.serve, machine_sources=_machine_sources,
                                    adapter_module=_adapter_module),
         'status': server.status, 'setup': setup.setup, 'open': server.open_page,
         'unpair': server.unpair, 'stop': server.stop, 'restart': server.restart,
         'questions': asks.questions, 'answer': asks.answer, 'todos': asks.todos,
         'stories': asks.stories, 'inbox': asks.inbox, 'pages': pages.pages,
         'approvals': approvals.approvals, 'handoffs': asks.handoffs,
         'skill-edit': pages.skill_edit, 'pending': asks.pending,
         'wait': asks.wait, 'validate': setup.validate}


def main(argv=None, stop=None):
    """`stop`: a threading.Event that ends `serve` when set (default: Ctrl+C only). The
    `machine config:` and `REFUSED` lines go through hubclient.scrub, as the server's log lines
    do: a reason may quote a remote URL."""
    p = _hub_args.parser()
    a = p.parse_args(argv)
    if not a.verb:
        p.error(usage.NO_VERB)
    if a.verb == 'setup' and a.check and (a.autostart or a.whatif):
        p.error('--check takes no other option: it writes nothing')
    if a.verb == 'setup' and a.whatif and not a.autostart:
        p.error('--whatif needs --autostart')
    if a.verb == 'wait' and a.for_key and not a.pending:
        p.error('--for picks among the pending items: give --pending with it')
    if a.verb == 'wait' and a.except_ids and not a.pending:
        p.error('--except leaves out pending items: give --pending with it')
    try:
        return VERBS[a.verb](a, OUT, stop)
    except ConfigError as e:
        OUT.line(scrub.scrub('machine config: %s' % e), err=True)
        return client.USAGE
    except huberrors.NotRunning as e:
        OUT.line('%s; start it with: %s' % (e, common.START), err=True)
        return client.exit_code(e)
    except client.Refused as e:         # the server's own refusal: its code, then its words
        if getattr(a, 'json', False):
            OUT.line(scrub.scrub(json.dumps(e.body, sort_keys=True)))
        OUT.line(scrub.scrub('REFUSED %s: %s' % (e.code, ' '.join(e.message.split()))), err=True)
        example = usage.example_line('hub.py %s %s' % (a.verb, getattr(a, 'sub', None) or ''))
        if e.field == 'record' and example:     # a --record the hub would not take: its form
            OUT.line(example.rstrip('\n'), err=True)
        return client.exit_code(e)
    except common.REFUSED_ERRORS as e:
        OUT.line(scrub.scrub('REFUSED: %s' % e), err=True)
        return client.REFUSED
    except KeyboardInterrupt:           # not in a server's close: server.serve answers that one
        OUT.line(INTERRUPTED, err=True)
        return 1


if __name__ == '__main__':
    sys.exit(main())
