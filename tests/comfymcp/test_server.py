"""kitlib.comfymcp.server: the tools' argument checks and command lines, how a comfy_gen.py run's
exit and output become a result, and real runs of optional/comfy/comfy_gen.py against a stand-in
ComfyUI (fakecomfy) with a stand-in machine lock (stublock, through KIT_MACHINE_LOCK)."""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from kitlib.comfymcp import SERVER_NAME, TOOL_NAMES, WRITE_TOOLS, server
from kitlib.config.user import FENCE_ENV
from kitlib.guard import rolepolicy
from kitlib.proc import process
from tests.comfymcp.fakecomfy import IMAGE, FakeComfy
from tests.lock.helpers import REPO, clean_env
from tests.platforms import windows_only

COMFY_GEN = os.path.join(REPO, 'optional', 'comfy', 'comfy_gen.py')
STUB = os.path.join(REPO, 'tests', 'comfymcp', 'stublock.py')
# The entry scripts the hosts' manifests start: Claude's creative pack and Codex's mcp.json.
ENTRIES = ('mcp/comfy_server.py', 'hosts/codex/shell/mcp/comfy_server.py')
INIT = {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {}}


def call(srv, name, args=None):
    """The tool result of one tools/call through the JSON-RPC handler: (payload, isError)."""
    res = srv.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                      'params': {'name': name, 'arguments': args or {}}})
    return res['result']['structuredContent'], res['result']['isError']


def serve_entry(rel, env, *requests):
    """The responses of entry script `rel` (ENTRIES), run as a child Python on `requests` (one
    JSON-RPC line each) until its stdin ends."""
    r = subprocess.run([sys.executable, os.path.join(REPO, *rel.split('/'))],
                       input=''.join(json.dumps(q) + '\n' for q in requests), capture_output=True,
                       text=True, encoding='utf-8', env=dict(env, PM_KIT_ROOT=REPO), timeout=180)
    if r.returncode:
        raise AssertionError('%s exited %d: %s' % (rel, r.returncode, r.stderr))
    return [json.loads(line) for line in r.stdout.splitlines()]


class Shape(unittest.TestCase):
    """The tool list, the argument checks and the comfy_gen command lines; nothing is run."""

    def setUp(self):
        self.srv = server.Server(COMFY_GEN, python='no-such-python')
        self.out = os.path.abspath(tempfile.gettempdir())

    def test_the_tools_listed_are_the_names(self):
        res = self.srv.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'})
        self.assertEqual(tuple(t['name'] for t in res['result']['tools']), TOOL_NAMES)
        init = self.srv.handle({'jsonrpc': '2.0', 'id': 2, 'method': 'initialize', 'params': {}})
        self.assertEqual(init['result']['serverInfo']['name'], SERVER_NAME)

    def test_each_entry_serves_the_tools(self):
        """Both hosts' entries boot the kit and list the tools; tools/list runs no comfy_gen, so
        this holds where comfy_gen cannot load (Linux)."""
        for rel in ENTRIES:
            with self.subTest(rel=rel):
                init, listed = serve_entry(rel, clean_env(), INIT,
                                           {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'})
                self.assertEqual(init['result']['serverInfo']['name'], SERVER_NAME)
                self.assertEqual(tuple(t['name'] for t in listed['result']['tools']), TOOL_NAMES)

    def test_the_codex_mcp_json_serves_this_server_by_its_name(self):
        """The Codex adapter writes the name as a literal; the rendered mcp.json must match it."""
        with open(os.path.join(REPO, 'hosts', 'codex', 'shell', 'mcp.json'), encoding='utf-8') as f:
            s = json.load(f)['mcpServers'][SERVER_NAME]
        self.assertEqual(s['args'], [ENTRIES[1]])

    def test_the_guard_names_the_generating_tools(self):
        """rolepolicy names the tools that write files without importing this package."""
        self.assertEqual(rolepolicy.COMFY_WRITES, WRITE_TOOLS)

    def test_a_relative_path_is_refused_before_any_run(self):
        for args, field in (({'image': 'in.png', 'out': self.out, 'name': 'x'}, 'image'),
                            ({'image': os.path.join(self.out, 'in.png'), 'out': 'rel', 'name': 'x'}, 'out')):
            with self.subTest(field=field):
                payload, is_error = call(self.srv, 'comfy_upscale', args)
                self.assertTrue(is_error)
                self.assertEqual((payload['error']['code'], payload['error']['field']), ('invalid', field))
        payload, _ = call(self.srv, 'comfy_template', {'template': 't', 'out': self.out, 'name': 'x',
                                                       'load': ['17=rel.png']})
        self.assertEqual(payload['error']['field'], 'load')

    def test_the_schema_refuses_unknown_missing_wrong_and_out_of_range(self):
        img = os.path.join(self.out, 'in.png')
        for args, field in (({'out': self.out, 'name': 'x'}, 'prompt'),
                            ({'prompt': 'p', 'out': self.out, 'name': 'x', 'colour': 1}, 'colour'),
                            ({'prompt': 'p', 'out': self.out, 'name': 'x', 'width': '1024'}, 'width'),
                            ({'prompt': 'p', 'out': self.out, 'name': 'x', 'model': 'sdxl'}, 'model'),
                            ({'prompt': 'p', 'out': self.out, 'name': 'x', 'lock_wait_s': 541}, 'lock_wait_s'),
                            ({'prompt': 'p', 'out': self.out, 'name': 'x', 'lock_wait_s': 0}, 'lock_wait_s')):
            with self.subTest(field=field):
                payload, is_error = call(self.srv, 'comfy_image', args)
                self.assertTrue(is_error)
                self.assertEqual(payload['error']['field'], field)
        res = self.srv.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                               'params': {'name': 'comfy_nope', 'arguments': {'image': img}}})
        self.assertEqual(res['error']['code'], -32602)

    def test_the_command_line_maps_the_flags(self):
        self.assertEqual(server.argv('comfy_template', {'template': 't', 'set': ['1.a=2', '3.b=4'],
                                                        'timeout_s': 60, 'lock_wait_s': 30}),
                         ['template', '--template=t', '--set=1.a=2', '--set=3.b=4',
                          '--timeout=60', '--lock-wait=30'])
        self.assertEqual(server.argv('comfy_image', {'prompt': '-blurry'}), ['image', '--prompt=-blurry'])
        self.assertEqual(server.argv('comfy_check', {}), ['check'])


class Classify(unittest.TestCase):
    """A finished run's exit code and output -> its result code."""

    def code(self, name, exit_code, out='', err=''):
        payload, is_error = server.classify(name, exit_code, out, err)
        return payload['error']['code'] if is_error else 'ok'

    def test_exit_2_is_an_outage_only_with_its_token(self):
        self.assertEqual(self.code('comfy_image', 2, err='GENERATOR UNAVAILABLE: ComfyUI at x'), 'comfy_down')
        self.assertEqual(self.code('comfy_image', 2, err='usage: comfy_gen.py ...'), 'failed')

    def test_a_lock_refusal_wins_over_an_outage(self):
        self.assertEqual(self.code('comfy_image', 10), 'lock')
        self.assertEqual(self.code('comfy_image', 2, err='[machine-lock] refused: no tool'), 'lock')
        self.assertEqual(self.code('comfy_image', 2, err='[machine-lock] refused: x\nGENERATOR UNAVAILABLE'),
                         'lock')

    def test_the_other_exits(self):
        self.assertEqual(self.code('comfy_image', 3), 'missing_models')
        self.assertEqual(self.code('comfy_image', 5), 'no_output')
        self.assertEqual(self.code('comfy_image', 1), 'failed')
        payload, is_error = server.classify('comfy_rembg', 0, 'saved C:\\a\\b.png\n', '')
        self.assertEqual((is_error, payload['saved']), (False, ['C:\\a\\b.png']))

    def test_check_off_and_no_install_are_both_down(self):
        self.assertEqual(self.code('comfy_check', 0, out='ComfyUI is off; `comfy_gen.py up` ...'), 'comfy_down')
        self.assertEqual(self.code('comfy_check', 2, out='ComfyUI not reachable at x'), 'comfy_down')
        payload, is_error = server.classify('comfy_check', 3, 'ComfyUI fake\n  MISSING ...', '')
        self.assertEqual((is_error, payload['models_missing']), (False, True))


def _dead_url():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return 'http://127.0.0.1:%d' % s.getsockname()[1]


@windows_only("comfy_gen.py is Windows only (optional/procwatch/winproc.py)")
class Runs(unittest.TestCase):
    """Real comfy_gen.py runs: its state, Comfy Desktop folder and shared temp in scratch (the
    tests' fence), the lock a stand-in that logs each booking."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='comfymcp-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.fake = FakeComfy(models=['RealESRGAN_x4plus.safetensors'])
        self.addCleanup(self.fake.close)
        self.log = os.path.join(self.tmp, 'lock.log')
        self.out = os.path.join(self.tmp, 'out')
        self.image = os.path.join(self.tmp, 'in.png')
        with open(self.image, 'wb') as f:
            f.write(b'png')
        for d in ('appdata', 'localappdata'):
            os.makedirs(os.path.join(self.tmp, d))
        self.env = clean_env(COMFY_URL=self.fake.url, KIT_MACHINE_LOCK=STUB, STUB_LOCK_LOG=self.log,
                             APPDATA=os.path.join(self.tmp, 'appdata'),
                             LOCALAPPDATA=os.path.join(self.tmp, 'localappdata'),
                             PYTHONPATH=REPO, **{FENCE_ENV: '1'})
        self.env.pop('COMFY_GEN_LOCKED', None)

    def srv(self, **env):
        return server.Server(COMFY_GEN, env=dict(self.env, **env), margin_s=60)

    def bookings(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding='utf-8') as f:
            return [json.loads(line)['argv'] for line in f]

    def upscale(self, srv, **extra):
        return call(srv, 'comfy_upscale', dict({'image': self.image, 'out': self.out, 'name': 'up',
                                                'timeout_s': 30, 'lock_wait_s': 5}, **extra))

    def test_a_generation_books_one_local_ai_run_on_the_comfy_port(self):
        payload, is_error = self.upscale(self.srv())
        self.assertFalse(is_error, payload)
        self.assertEqual(payload['saved'], [os.path.join(self.out, 'up.png')])
        with open(payload['saved'][0], 'rb') as f:
            self.assertEqual(f.read(), IMAGE)
        (argv,) = self.bookings()
        self.assertEqual(argv[0], 'run')
        for flag, value in (('--kind', 'local-ai'), ('--resource', 'comfy-port:%d' % self.fake.port),
                            ('--max-wait', '5s')):
            self.assertEqual(argv[argv.index(flag) + 1], value)
        self.assertEqual(self.fake.requests.count(('POST', '/prompt')), 1)

    def test_missing_models_are_named(self):
        self.fake.models = []
        payload, is_error = self.upscale(self.srv())
        self.assertEqual((is_error, payload['error']['code'], payload['exit']), (True, 'missing_models', 3))

    def test_comfyui_down_with_no_install_is_comfy_down(self):
        payload, is_error = self.upscale(self.srv(COMFY_URL=_dead_url()))
        self.assertTrue(is_error)
        self.assertEqual((payload['error']['code'], payload['exit']), ('comfy_down', 2))
        self.assertIn('GENERATOR UNAVAILABLE', payload['stderr'])
        self.assertIn('not running', payload['error']['message'])
        self.assertEqual(len(self.bookings()), 1)

    def test_lock_refusals(self):
        for mode, want_exit in (('refuse', 6), ('refuse-down', 2), ('exit:10', 10)):
            with self.subTest(mode=mode):
                payload, is_error = self.upscale(self.srv(STUB_LOCK_MODE=mode))
                self.assertEqual((is_error, payload['error']['code'], payload['exit']), (True, 'lock', want_exit))
        payload, _ = self.upscale(self.srv(STUB_LOCK_MODE='exit:2'))
        self.assertEqual(payload['error']['code'], 'failed')

    def test_check_books_no_lock(self):
        payload, is_error = call(self.srv(), 'comfy_check')
        self.assertFalse(is_error, payload)
        self.assertTrue(payload['models_missing'])        # the stand-in lists only Real-ESRGAN
        self.assertIn('ComfyUI fake', payload['stdout'])
        self.assertEqual(self.bookings(), [])

    def test_each_entry_finds_comfy_gen(self):
        """comfy_check comes back comfy_down, exit 2, with comfy_gen's own `ComfyUI not reachable`
        line (no ComfyUI at the URL, no install in the scratch APPDATA): Python's own exit 2 for a
        script it cannot open has no such line, so each entry ran the kit's comfy_gen.py."""
        for rel in ENTRIES:
            with self.subTest(rel=rel):
                _, res = serve_entry(rel, dict(self.env, COMFY_URL=_dead_url()), INIT,
                                     {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
                                      'params': {'name': 'comfy_check', 'arguments': {}}})
                payload = res['result']['structuredContent']
                self.assertTrue(res['result']['isError'])
                self.assertEqual((payload['error']['code'], payload['exit']), ('comfy_down', 2))
                self.assertIn('ComfyUI not reachable', payload['stdout'])
        self.assertEqual(self.bookings(), [])

    def test_check_down_with_and_without_an_install(self):
        payload, is_error = call(self.srv(COMFY_URL=_dead_url()), 'comfy_check')
        self.assertEqual((is_error, payload['error']['code'], payload['exit']), (True, 'comfy_down', 2))
        desk = os.path.join(self.tmp, 'appdata', 'Comfy Desktop')
        inst = os.path.join(self.tmp, 'install')
        for path in (os.path.join(inst, 'ComfyUI', '.venv', 'Scripts', 'python.exe'),
                     os.path.join(inst, 'ComfyUI', 'main.py')):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            open(path, 'w').close()
        os.makedirs(desk)
        with open(os.path.join(desk, 'installations.json'), 'w', encoding='utf-8') as f:
            json.dump([{'id': 'a', 'installPath': inst}], f)
        payload, is_error = call(self.srv(COMFY_URL=_dead_url()), 'comfy_check')
        self.assertEqual((is_error, payload['error']['code'], payload['exit']), (True, 'comfy_down', 0))
        self.assertIn('ComfyUI is off', payload['stdout'])
        self.assertEqual(self.bookings(), [])

    def test_past_its_ceiling_the_whole_tree_is_ended(self):
        """comfy_gen -> the lock run (stand-in) -> a stand-in ComfyUI: all three gone after the
        timeout, each checked by (pid, creation time) taken while it ran."""
        pids_file = os.path.join(self.tmp, 'pids.json')
        srv = server.Server(COMFY_GEN, env=dict(self.env, STUB_LOCK_MODE='hang', STUB_LOCK_PIDS=pids_file),
                            margin_s=13)
        got = {}
        t = threading.Thread(target=lambda: got.update(r=self.upscale(srv, timeout_s=1, lock_wait_s=1)))
        t.start()
        deadline = time.time() + 30
        while not os.path.exists(pids_file) and time.time() < deadline:
            time.sleep(0.1)
        with open(pids_file, encoding='utf-8') as f:
            pids = json.load(f)
        named = {k: (p, process.proc_ctime(p)) for k, p in pids.items()}
        # a failing run leaves none behind
        self.addCleanup(lambda: [process.terminate_verified(p, ct) for p, ct in named.values() if ct])
        for k, (p, ct) in named.items():
            self.assertIsNotNone(ct, '%s (pid %d) was not running' % (k, p))
        t.join(60)
        self.assertFalse(t.is_alive())
        payload, is_error = got['r']
        self.assertEqual((is_error, payload['error']['code'], payload['exit']), (True, 'timeout', None))
        # TerminateProcess returns before the process has ended: allow it a moment.
        deadline = time.time() + 15
        while any(process.alive(p, ct) for p, ct in named.values()) and time.time() < deadline:
            time.sleep(0.2)
        for k, (p, ct) in named.items():
            self.assertFalse(process.alive(p, ct), '%s (pid %d) outlived the timeout' % (k, p))


if __name__ == '__main__':
    unittest.main()
