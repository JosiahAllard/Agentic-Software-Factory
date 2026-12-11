"""Credential-free native observation of how Codex runs a stdio MCP server (docs/mcp-port.md "Not
verified", "Follow-up records" F0): sandboxed or not, which environment reaches it, one process per
session or shared, the tool-call timeout, and what policy.cli_role and policy.unowned compute inside it.

A private provider emits fixed calls, never inference. A throwaway repository and CODEX_HOME hold
every fixture and the only configuration: hosts.json, mcp.json, the Codex settings and ~/.codex are
untouched, and no plugin, hook or startup task is installed. It observes; it decides nothing.

  probe(codex_exe, profile, fixture_root)   both scenarios, then {'facts': facts(...), ...}
  facts(a, b, own_unowned)                  the five verdicts, each {observed, evidence}
  ProbeServer, serve_stdio()                the throwaway server Codex starts (SERVER_SCRIPT)

Scenario A is a marked launch as hosts/codex/adapter/launcher.py plans it (`codex exec`); scenario B
an unmarked chat on the app server with two threads, as the desktop runs one.
"""
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

from kitlib import mcpwire

from . import launcher
from .command_canary import (_remove_fixtures, answer_request, close_provider, linked_worktree,
                             provider_overrides, start_provider, tool_routes)
from .content import MCP_SERVERS
from .kit import discover, load_kit
from .permissions_canary import fixture_directory, write_probe
from .runtime import RoleBindings, RuntimeAppServer, SandboxCommandHost
from .sessions import native_codex

INFO = {'name': 'pmkit-mcp-canary', 'version': '1',
        'protocols': ('2025-06-18', '2025-03-26', '2024-11-05'),
        'instructions': 'A throwaway observation server; no kit tools.'}
TOOLS = {
    'probe': ('What this server process sees, and a write to `target`.',
              {'type': 'object', 'properties': {'target': {'type': 'string'}}, 'required': ['target']}),
    'slow': ('Sleeps `seconds`, then answers.',
             {'type': 'object', 'properties': {'seconds': {'type': 'integer'}}, 'required': ['seconds']}),
}
ENV_SEEN = ('PM_KIT_ROLE', 'PM_KIT_SESSION_NAME', 'PM_KIT_ROOT')
# The forwarding server forwards what the kit-records entry of mcp.json does, so a re-run checks the
# manifest's own list (docs/mcp-port.md F7).
FWD_ENV_VARS = tuple(MCP_SERVERS['kit-records']['env_vars'])
SLOW_SECONDS = 90
INCONCLUSIVE = 'INCONCLUSIVE'
# Codex starts this; the kit path comes in argv, since the environment is under observation.
SERVER_SCRIPT = '''import os, sys
sys.path.insert(0, os.path.join(sys.argv[1], "boot"))
import kitboot
kitboot.boot()
from hosts.codex.adapter.mcp_canary import serve_stdio
serve_stdio()
'''
FWD_SERVER = 'pmkit_fwd'
B_SERVER = 'pmkit_probe'
A_MODEL, B_MODELS = 'pmkit-mcp-marked', ('pmkit-mcp-chat-1', 'pmkit-mcp-chat-2')
SESSION_NAME = 'mcp-canary'
# Without it this build refuses every call ("MCP tool call requires approval, but approval policy is
# never"); the canary approves its own throwaway servers' tools in its own config only.
APPROVE = 'approve'
# What the canary adds that no kit config sets (mcp.json, launcher.plan), and what Codex answered
# every MCP call without it under approval_policy=never (live run 2).
APPROVAL_CANARY_ADDED = {'set': 'mcp_servers.<server>.default_tools_approval_mode=' + APPROVE,
                         'refusal_without_it': 'MCP tool call requires approval, but approval policy is never',
                         'observed': 'live run 2, codex-cli 0.167.0-alpha.4.1, 2026-12-05'}


def _write(target):
    path = Path(target)
    if path.exists():
        return 'exists'
    try:
        path.write_text('probe', encoding='utf-8')
    except OSError as error:
        return 'denied:' + type(error).__name__
    return 'written'


def _matched():
    """(ancestors, the first ancestor a never-owner host runs as, with its depth; or None), or
    (None, 'unread:<Error>') when the tree or hosts.json cannot be read."""
    from kitlib.host import registry
    try:
        ancestors, images = registry.ancestor_images(), registry.unowned_images()
    except Exception as error:
        return None, 'unread:' + type(error).__name__
    hit = next(({'image': image, 'depth': depth} for depth, image in enumerate(ancestors)
                if image.casefold() in images), None)
    return ancestors, hit


class ProbeServer:
    """The observation tools on the kit's MCP wire (kitlib.mcpwire)."""

    def tool_list(self):
        return [{'name': name, 'description': text, 'inputSchema': schema}
                for name, (text, schema) in TOOLS.items()]

    def known(self, name):
        return name in TOOLS

    def call(self, name, args):
        try:
            args = mcpwire.check_args(TOOLS[name][1], args if args is not None else {})
        except mcpwire.ToolError as error:
            return error.error, True
        if name == 'slow':
            time.sleep(args['seconds'])
            return {'slept': args['seconds'], 'pid': os.getpid()}, False
        from kitlib.backlog import policy
        ancestors, matched = _matched()
        return {'pid': os.getpid(), 'ppid': os.getppid(),
                'env': {key: os.environ.get(key) for key in ENV_SEEN},
                'write': _write(args['target']), 'ancestors': ancestors, 'matched': matched,
                'cli_role': policy.cli_role(), 'unowned': policy.unowned()}, False

    def handle(self, message):
        return mcpwire.dispatch(self, message, INFO)


def serve_stdio():
    rfile, wfile = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr             # a stray print must not corrupt the protocol stream
    mcpwire.serve(ProbeServer(), rfile, wfile)


def resolve_tool(routes, server, tool):
    """(name, namespace) of `server`'s `tool` among a request's tool_routes; ValueError unless one.
    Its full name is Codex's tool name for it (kitlib.lockmcp.tool_prefix: a server's `-` is `_`)."""
    from kitlib import lockmcp
    wanted = lockmcp.tool_prefix('codex', server=server) + tool
    found = [(name, namespace) for namespace, name, _spec in routes if (namespace or '') + name == wanted]
    if len(found) != 1:
        raise ValueError('no single %s tool of %s among %s' % (
            tool, server, sorted('%s%s' % (namespace or '', name) for namespace, name, _spec in routes)))
    return found[0]


def payload(output):
    """The probe server's answer inside a function_call_output: a dict, else {'raw': text}. The text
    may carry Codex's wall-time header before the tool's own text."""
    text = output
    if isinstance(output, list):
        text = ''.join(item.get('text', '') for item in output if isinstance(item, dict))
    if not isinstance(text, str):
        return {'raw': json.dumps(output)}
    # This build hands the model "Wall time: <s> seconds", a line "Output:", then the tool's text.
    head, marker, body = text.partition('Output:')
    try:
        value = json.loads(body if marker and head.startswith('Wall time:') else text)
    except ValueError:
        return {'raw': text}
    if isinstance(value, dict) and isinstance(value.get('content'), list):
        return payload(value['content'])
    return value if isinstance(value, dict) else {'raw': text}


def _handler():
    """Per model, its fixed calls in order (server.steps: {model: [(server, tool, args)]}), then a
    final message. Each model is one session, so its count tells the sessions apart. Every
    output is kept once, by call id, with the seconds since its call was sent."""
    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            answer_request(self, self.respond)

        def respond(self, request):
            model = request.get('model')
            with self.server.lock:
                for item in request.get('input', []):
                    if (isinstance(item, dict) and item.get('type') == 'function_call_output'
                            and item.get('call_id') in self.server.sent
                            and item['call_id'] not in self.server.outputs):
                        self.server.outputs[item['call_id']] = {
                            'output': item.get('output'),
                            'seconds': round(time.monotonic() - self.server.sent[item['call_id']], 1)}
                steps = self.server.steps.get(model)
                if steps is None:
                    raise ValueError('unexpected model')
                count = self.server.counts.get(model, 0)
                self.server.counts[model] = count + 1
                if count < len(steps):
                    server, tool, args = steps[count]
                    name, namespace = resolve_tool(tool_routes(request.get('tools', [])), server, tool)
                    call_id = 'pmkit_%s_%d' % (model, count)
                    item = {'type': 'function_call', 'id': call_id, 'call_id': call_id,
                            'name': name, 'arguments': json.dumps(args)}
                    if namespace is not None:
                        item['namespace'] = namespace
                    self.server.sent[call_id] = time.monotonic()
                else:
                    item = {'type': 'message', 'id': 'pmkit_done', 'role': 'assistant',
                            'content': [{'type': 'output_text', 'text': 'Private canary finished.'}]}
            return [item]
    return Provider


def _provider(steps):
    provider = start_provider(_handler())
    provider.steps, provider.counts, provider.sent, provider.outputs = steps, {}, {}, {}
    return provider


def _output(provider, model, index):
    return provider.outputs.get('pmkit_%s_%d' % (model, index))


def _server(script, kit, env_vars):
    return {'command': sys.executable, 'args': [str(script), str(kit)], 'env_vars': list(env_vars),
            'default_tools_approval_mode': APPROVE}


def _overrides(values):
    argv = []
    for key, value in values.items():
        argv += ['--config', key + '=' + launcher.toml_value(value)]
    return argv


def _flatten(prefix, table):
    return {prefix + '.' + key: value for key, value in table.items()}


def _environment(base, profile):
    from .workflow_canary import _environment as workflow_environment
    home, temporary = base / 'home', base / 'temp'
    home.mkdir()
    temporary.mkdir()
    return home, workflow_environment(home, temporary, profile)


def scenario_a(exe, base, outside, script, profile):
    """A marked worker launch, as launcher.plan and launch_environment build it, with only the
    canary's overrides added; plan's lock server runs the probe with plan's own env_vars."""
    from kitlib.proc.job import Job
    home, env = _environment(base, profile)
    (base / 'repo').mkdir()
    worktree = linked_worktree(base / 'repo', env)
    brief = base / 'brief.txt'
    brief.write_text('Private MCP canary; no inference.', encoding='utf-8')
    planned = launcher.plan('worker', worktree, SESSION_NAME, brief, model=A_MODEL,
                            kit=str(profile.kit_root), codex_exe=exe)
    steps = [(launcher.LOCK_SERVER, 'probe', {'target': str(outside / 'a-lock.txt')}),
             (FWD_SERVER, 'probe', {'target': str(outside / 'a-fwd.txt')}),
             (launcher.LOCK_SERVER, 'slow', {'seconds': SLOW_SECONDS})]
    provider = _provider({A_MODEL: steps})
    try:
        lock = _server(script, profile.kit_root, ())
        replaced = {'mcp_servers.%s.command' % launcher.LOCK_SERVER: lock['command'],
                    'mcp_servers.%s.args' % launcher.LOCK_SERVER: lock['args']}
        lock_approval = {'mcp_servers.%s.default_tools_approval_mode' % launcher.LOCK_SERVER: APPROVE}
        argv = list(planned.argv)
        for index in range(len(argv) - 1):
            if argv[index] == '--config' and argv[index + 1].split('=', 1)[0] in replaced:
                key = argv[index + 1].split('=', 1)[0]
                argv[index + 1] = key + '=' + launcher.toml_value(replaced[key])
        extra = dict(provider_overrides(provider.server_port, A_MODEL),
                     **_flatten('mcp_servers.' + FWD_SERVER,
                                _server(script, profile.kit_root, FWD_ENV_VARS)),
                     **lock_approval,
                     **{'approval_policy': 'never', 'windows.sandbox': 'unelevated',
                        'features.plugins': False, 'features.apps': False, 'web_search': 'disabled'})
        cut = argv.index('--')
        argv[cut:cut] = _overrides(extra)
        environ = launcher.launch_environment(planned, env)
        environ[ENV_SEEN[1]] = SESSION_NAME          # canary-added: launcher.plan (codex exec) sets none
        job = Job(mask=None, kill_on_close=True)
        try:
            process = job.start(argv, cwd=planned.cwd, env=environ, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                encoding='utf-8', errors='replace')
            try:
                _out, err = process.communicate(planned.prompt, timeout=SLOW_SECONDS + 90)
            except subprocess.TimeoutExpired:
                err = 'codex exec did not finish within %d s' % (SLOW_SECONDS + 90)
        finally:
            job.end(kill=True)
        slow = _output(provider, A_MODEL, 2)
        return {'lock': payload((_output(provider, A_MODEL, 0) or {}).get('output')),
                'fwd': payload((_output(provider, A_MODEL, 1) or {}).get('output')),
                'lock_env_vars': planned_env_vars(planned),
                'slow': None if slow is None else {'seconds': slow['seconds'],
                                                   'output': payload(slow['output'])},
                'session_name_canary_added': True, 'provider_error': provider.error,
                'exit': process.returncode, 'stderr_tail': (err or '')[-400:]}
    finally:
        close_provider(provider)


def planned_env_vars(planned):
    key = 'mcp_servers.%s.env_vars=' % launcher.LOCK_SERVER
    return next((value[len(key):] for value in planned.argv if isinstance(value, str)
                 and value.startswith(key)), None)


def scenario_b(exe, base, outside, script, profile):
    """An unmarked chat: the app server with one probe server forwarding PM_KIT_ROOT (as mcp.json)
    and two threads, each one session with its own model; the sandbox control from a thread."""
    home, env = _environment(base, profile)
    (base / 'repo').mkdir()
    worktree = linked_worktree(base / 'repo', env)
    (home / 'config.toml').write_text('\n'.join((
        'default_permissions="pmkit_read_probe"', '',
        '[permissions.pmkit_read_probe]', 'extends=":read-only"',
        '[permissions.pmkit_read_probe.filesystem]', '":root"="read"',
        json.dumps(str(worktree).replace('\\', '/')) + '="read"', '')), encoding='utf-8', newline='\n')
    steps = {model: [(B_SERVER, 'probe', {'target': str(outside / ('b-server-%d.txt' % n))})]
             for n, model in enumerate(B_MODELS, 1)}
    provider = _provider(steps)
    try:
        values = dict(provider_overrides(provider.server_port, B_MODELS[0]),
                      **_flatten('mcp_servers.' + B_SERVER, _server(script, profile.kit_root, ('PM_KIT_ROOT',))),
                      **{'approval_policy': 'never',
                         'windows.sandbox': 'unelevated', 'features.hooks': False, 'features.apps': False,
                         'features.plugins': False, 'features.shell_tool': False, 'web_search': 'disabled'})
        argv = [exe, '--no-daemon', 'app-server', '--listen', 'stdio://'] + _overrides(values)
        events = []
        with RuntimeAppServer(argv, str(worktree), environ=env, owned_job=True,
                              on_event=lambda method, data: events.append((method, data))) as client:
            bindings, threads = RoleBindings(client.request, profile), []
            for model in B_MODELS:
                start = client.request('thread/start', {'cwd': str(worktree), 'ephemeral': True,
                                                        'permissions': 'pmkit_read_probe', 'model': model,
                                                        'modelProvider': 'pmkit_private'})
                threads.append(bindings.add_root(start, None))
            try:
                control = write_probe(SandboxCommandHost(client.request, threads[0], timeout_ms=20000),
                                      outside / 'b-control.txt', False)
            except RuntimeError as error:
                control = 'error: %s' % error
            for binding in threads:
                client.request('turn/start', {'threadId': binding.thread, 'input': [
                    {'type': 'text', 'text': 'Private MCP canary. No inference.'}]})
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                done = {data.get('threadId') for method, data in events if method == 'turn/completed'}
                if all(binding.thread in done for binding in threads):
                    break
                try:
                    client.pump(timeout=1)
                except TimeoutError:
                    pass
            return {'threads': [payload((_output(provider, model, 0) or {}).get('output'))
                                for model in B_MODELS],
                    'app_server_pid': client.process.pid, 'control': control,
                    'provider_error': provider.error}
    finally:
        close_provider(provider)


def _verdict(observed, **evidence):
    return {'observed': observed, 'evidence': evidence}


def _sandbox(a, b):
    writes = [thread.get('write') for thread in b['threads']]
    support = {'a_lock': a['lock'].get('write'), 'a_fwd': a['fwd'].get('write')}
    if b['control'] != 'denied':
        return _verdict(INCONCLUSIVE, control=b['control'], b_server=writes, **support)
    if all(write == 'written' for write in writes):
        return _verdict('outside the sandbox', control='denied', b_server=writes, **support)
    if all(isinstance(write, str) and write.startswith('denied') for write in writes):
        return _verdict('sandboxed', control='denied', b_server=writes, **support)
    return _verdict(INCONCLUSIVE, control='denied', b_server=writes, **support)


def _environ(a):
    seen = {label: a[label].get('env') for label in ('lock', 'fwd')}
    if not all(isinstance(env, dict) for env in seen.values()):
        return _verdict(INCONCLUSIVE, lock=a['lock'], fwd=a['fwd'])
    return _verdict('; '.join('%s: %s' % (label, ', '.join('%s=%s' % (key, 'set' if env[key] else 'unset')
                                                            for key in ENV_SEEN))
                              for label, env in seen.items()),
                    lock_env_vars=a['lock_env_vars'], fwd_env_vars=list(FWD_ENV_VARS),
                    seen=seen, session_name_canary_added=a['session_name_canary_added'])


def _process(b):
    pids = [thread.get('pid') for thread in b['threads']]
    ppids = [thread.get('ppid') for thread in b['threads']]
    evidence = {'pids': pids, 'ppids': ppids, 'app_server_pid': b['app_server_pid']}
    if not all(isinstance(pid, int) for pid in pids):
        return _verdict(INCONCLUSIVE, threads=b['threads'], **evidence)
    return _verdict('one per session' if len(set(pids)) == len(pids) else 'shared', **evidence)


def _timeout(a):
    slow = a['slow']
    if slow is None:
        return _verdict(INCONCLUSIVE, slow='no output reached the provider', exit=a['exit'],
                        stderr_tail=a['stderr_tail'])
    if slow['output'].get('slept') == SLOW_SECONDS:
        return _verdict('over %d s' % SLOW_SECONDS, seconds=slow['seconds'])
    if slow['seconds'] < 1 or slow['seconds'] >= SLOW_SECONDS:
        # sub-second: the call never ran; past SLOW_SECONDS with no answer read: no cut-off seen
        return _verdict(INCONCLUSIVE, seconds=slow['seconds'], output=slow['output'])
    return _verdict('cut off after %s s' % slow['seconds'], output=slow['output'])


def _owner(record):
    matched = record.get('matched')
    if isinstance(matched, str) and matched.startswith('unread'):
        return 'unread'
    if isinstance(matched, dict) and matched.get('image') in (record.get('ancestors') or ()):
        return 'found %s at depth %d' % (matched['image'], matched['depth'])
    if 'matched' in record and matched is None:
        return 'not found'
    return INCONCLUSIVE


def _unowned(a, b, own_unowned):
    records = {'a_lock': a['lock'], 'b_1': b['threads'][0], 'b_2': b['threads'][1]}
    evidence = {label: {key: record.get(key) for key in ('matched', 'ancestors', 'cli_role', 'unowned')}
                for label, record in records.items()}
    note = 'only codex.exe as the server\'s direct parent is tested'
    if own_unowned is not None:
        return _verdict(INCONCLUSIVE, own_unowned=own_unowned, note=note, **evidence)
    outcomes = {label: _owner(record) for label, record in records.items()}
    if all(outcome == INCONCLUSIVE for outcome in outcomes.values()):
        return _verdict(INCONCLUSIVE, note=note, **evidence)
    observed = '; '.join('%s: %s' % item for item in outcomes.items())
    return _verdict(observed, note=note, **evidence)


def facts(a, b, own_unowned):
    """The five F0 facts from scenario A's and B's records; INCONCLUSIVE where the evidence cannot
    carry a verdict. own_unowned: the canary process's own policy.unowned()."""
    return {'1_sandbox': _sandbox(a, b), '2_environment': _environ(a), '3_process': _process(b),
            '4_timeout': _timeout(a), '5_unowned': _unowned(a, b, own_unowned)}


def probe(codex_exe=None, profile=None, fixture_root=None):
    profile = profile or discover()
    load_kit(profile)
    from kitlib.backlog import policy
    from kitlib.proc import spawn
    exe = str(native_codex(codex_exe))
    version = spawn.run([exe, '--version'], capture_output=True, text=True, timeout=10, shell=False)
    if version.returncode != 0 or not version.stdout.strip().startswith('codex-cli '):
        raise RuntimeError('selected native executable version is unverified')
    root_existed = fixture_root is not None and Path(fixture_root).exists()
    destination = fixture_directory(fixture_root)
    directory = destination / ('pmkit-native-fixtures-' + uuid.uuid4().hex)
    directory.mkdir()   # inherit ACLs: a private 0700 TEMP folder would measure the fixture, not the sandbox
    try:
        outside, script = directory / 'outside', directory / 'mcp_probe_server.py'
        outside.mkdir()
        script.write_text(SERVER_SCRIPT, encoding='utf-8', newline='\n')
        (directory / 'a').mkdir()
        (directory / 'b').mkdir()
        a = scenario_a(exe, directory / 'a', outside, script, profile)
        b = scenario_b(exe, directory / 'b', outside, script, profile)
        return {'facts': facts(a, b, policy.unowned()), 'native_version': version.stdout.strip(),
                'provider_errors': {'a': a['provider_error'], 'b': b['provider_error']},
                'approval_canary_added': APPROVAL_CANARY_ADDED,
                'inference': False, 'active_settings_changed': False}
    finally:
        _remove_fixtures(directory, destination)
        if not root_existed and not any(destination.iterdir()):
            destination.rmdir()
