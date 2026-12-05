"""The ComfyUI MCP server (docs/comfy-mcp.md "Tools"): eight tools, each one run of comfy_gen.py
(optional/comfy) as a child process, on the MCP tool shell every kit MCP server shares
(kitlib.mcpwire).

The lock: comfy_gen books it, not this server. A generating command re-runs itself under the
machine lock (kind local-ai, resource comfy-port:<port>, its `release` on release) unless a live
`up` session already holds the run; comfy_check books nothing. The script's path is given to
Server by the entry script, so kitlib names no optional/ path and never imports it.

A child (kitlib.proc.spawn: no window, never detached) runs with stdin closed and its output in
temporary files. Past its ceiling (timeout_s + lock_wait_s + margin_s) the whole tree is ended
(kitlib.proc.process.kill_tree): comfy_gen, the machine_lock.py run wrapper, the re-run generation
and a ComfyUI that run started. The lock drops the dead wrapper's booking; the run's on-release
never runs (the wrapper died), so VRAM is freed only when ComfyUI was in that tree.

A failure comes back as a tool result with isError true and {ok: false, error: {code, message,
field}}, never as a crashed server.

Server(comfy_gen, env, python, margin_s).handle(message) -> the response (or None for a
notification); an entry script serves it with mcpwire.serve.
"""
import os
import subprocess
import sys
import tempfile
import traceback

from kitlib import mcpwire
from kitlib.mcpwire import ToolError
from kitlib.proc import process, spawn

from . import SERVER_NAME, TOOL_NAMES

SERVER_VERSION = '0.1.0'
PROTOCOLS = ('2025-06-18', '2025-03-26', '2024-11-05')     # newest first
MARGIN_S = 420.0            # past timeout_s + lock_wait_s: ComfyUI's cold start (300 s) and slack
TIMEOUT_DEFAULT_S = 900     # comfy_gen's --timeout default
LOCK_WAIT_MAX_S = 540       # comfy_gen.py coerces --lock-wait to 1-540
CHECK_S = 120.0             # comfy_check's ceiling
TAIL = 4000
DEFAULT_URL = 'http://127.0.0.1:8188'

# comfy_gen's output tokens the results are keyed on.
SAVED_PREFIX = 'saved '
DOWN_TOKEN = 'GENERATOR UNAVAILABLE'
LOCK_TOKEN = '[machine-lock] refused'
OFF_TOKEN = 'ComfyUI is off'
# The machine lock's refusal exits a run passes through (kitlib/lock/store.py: busy, timeout,
# require, reserved, hold).
LOCK_EXITS = (6, 8, 10, 11, 12)
UNKNOWN_TOOL = 'unknown_tool'

_PATH = {'type': 'string', 'description': 'An absolute path.'}
_OUT = {'type': 'string', 'description': 'The folder to save into, an absolute path inside the '
        'repository the asset is for.'}
_NAME = {'type': 'string', 'description': 'The file name stem.'}
_SEED = {'type': 'integer'}
_RUN = {'timeout_s': {'type': 'integer', 'description': 'Seconds the ComfyUI job may take '
                      '(default %d).' % TIMEOUT_DEFAULT_S},
        'lock_wait_s': {'type': 'integer', 'description': 'Seconds to wait for the machine lock, '
                        '1-%d (default %d).' % (LOCK_WAIT_MAX_S, LOCK_WAIT_MAX_S)}}
# A property's comfy_gen flag when it is not --<name>.
FLAGS = {'timeout_s': '--timeout', 'lock_wait_s': '--lock-wait'}
# The properties that name a file or folder: absolute or refused.
PATHS = ('out', 'image', 'image2')


def _obj(props, required=()):
    return {'type': 'object', 'properties': props, 'required': list(required),
            'additionalProperties': False}


def _gen(props, required):
    p = dict(props, out=_OUT, name=_NAME, seed=_SEED, **_RUN)
    return _obj(p, list(required) + ['out', 'name'])


# name -> (description, input schema, comfy_gen command)
TOOLS = {
    'comfy_check': (
        'Whether ComfyUI answers and which approved models are present. Books no lock and starts '
        'nothing.', _obj({}), 'check'),
    'comfy_image': (
        'Text to image (Z-Image-Turbo or Krea 2), saved under out with a licence sidecar.',
        _gen({'prompt': {'type': 'string'}, 'model': {'type': 'string', 'enum': ['zimage', 'krea2']},
              'width': {'type': 'integer', 'description': 'A multiple of 16 (default 1024).'},
              'height': {'type': 'integer', 'description': 'A multiple of 16 (default 1024).'},
              'count': {'type': 'integer', 'description': '1-8 (default 1).'},
              'steps': {'type': 'integer'}}, ['prompt']), 'image'),
    'comfy_edit': (
        'Edits an image from a prompt (Qwen-Image-Edit 2511, 4 steps); image2 is an optional '
        'second reference.',
        _gen({'image': _PATH, 'image2': _PATH, 'prompt': {'type': 'string'}}, ['image', 'prompt']),
        'edit'),
    'comfy_rembg': ('Removes the background (BiRefNet) to an RGBA PNG.',
                    _gen({'image': _PATH}, ['image']), 'rembg'),
    'comfy_upscale': ('Upscales an image 4x (Real-ESRGAN).', _gen({'image': _PATH}, ['image']), 'upscale'),
    'comfy_to3d': (
        'Image to a textured 3D model (GLB).',
        _gen({'image': _PATH, 'engine': {'type': 'string', 'enum': ['trellis2', 'pixal3d', 'hunyuan3d']},
              'faces': {'type': 'integer'},
              'texture': {'type': 'integer', 'enum': [512, 1024, 2048, 4096]}}, ['image']), 'to3d'),
    'comfy_music': (
        'A music clip (ACE-Step 1.5).',
        _gen({'tags': {'type': 'string', 'description': 'Style, instruments, mood, BPM words.'},
              'lyrics': {'type': 'string'}, 'seconds': {'type': 'number'}, 'bpm': {'type': 'integer'}},
             ['tags']), 'music'),
    'comfy_template': (
        'Runs any installed, non-API ComfyUI template.',
        _gen({'template': {'type': 'string'},
              'set': {'type': 'array', 'description': 'NODE.INPUT=JSON-or-text, each.'},
              'load': {'type': 'array', 'description': 'NODE=absolute image path, each, for a '
                       'LoadImage node.'}}, ['template']), 'template'),
}
assert tuple(TOOLS) == TOOL_NAMES
INFO = {'name': SERVER_NAME, 'version': SERVER_VERSION, 'protocols': PROTOCOLS,
        'instructions': 'Local ComfyUI generation (docs/comfy-mcp.md). Each generating tool books '
                        'the machine lock (local-ai) for its run unless a comfy_gen.py `up` session '
                        'holds it, and starts ComfyUI headless when it is not up.'}


def argv(name, a):
    """comfy_gen's command line (after the script) for tool `name` with checked arguments `a`.
    Each value is joined to its flag (--prompt=-blurry), so one starting with '-' is never read
    as an option."""
    out = [TOOLS[name][2]]
    for k, v in a.items():
        flag = FLAGS.get(k, '--' + k)
        for one in (v if isinstance(v, list) else [v]):
            out.append('%s=%s' % (flag, one))
    return out


def _check_paths(a):
    for k in PATHS:
        if k in a and not os.path.isabs(a[k]):
            raise ToolError('invalid', '%s must be an absolute path' % k, k)
    for k in ('set', 'load'):
        if not all(isinstance(v, str) and '=' in v for v in a.get(k, [])):
            raise ToolError('invalid', 'each %s entry is NODE...=value' % k, k)
    if not all(os.path.isabs(v.split('=', 1)[1]) for v in a.get('load', [])):
        raise ToolError('invalid', 'each load path must be absolute', 'load')
    w = a.get('lock_wait_s', LOCK_WAIT_MAX_S)
    if not 1 <= w <= LOCK_WAIT_MAX_S:
        raise ToolError('invalid', 'lock_wait_s must be 1 to %d' % LOCK_WAIT_MAX_S, 'lock_wait_s')
    if a.get('timeout_s', TIMEOUT_DEFAULT_S) <= 0:
        raise ToolError('invalid', 'timeout_s must be more than 0', 'timeout_s')


def _tail(text):
    return text[-TAIL:]


def classify(name, code, out, err):
    """(payload, is_error) for a finished comfy_gen run: exit `code`, stdout `out`, stderr `err`.
    A lock refusal wins over an outage (comfy_gen books the lock before it reaches ComfyUI)."""
    text = out + '\n' + err
    saved = [ln[len(SAVED_PREFIX):].strip() for ln in out.splitlines() if ln.startswith(SAVED_PREFIX)]
    base = {'exit': code, 'saved': saved, 'stdout': _tail(out), 'stderr': _tail(err)}

    def fail(c, message):
        return dict(base, ok=False, error={'code': c, 'message': message, 'field': None}), True

    if LOCK_TOKEN in text or code in LOCK_EXITS:
        return fail('lock', 'the machine lock refused the run (exit %d); see stderr' % code)
    if DOWN_TOKEN in text or (name == 'comfy_check' and (code == 2 or (code == 0 and OFF_TOKEN in text))):
        return fail('comfy_down', None)
    if code == 0 or (name == 'comfy_check' and code == 3):
        return dict(base, ok=True, models_missing=code == 3), False
    if code == 3:
        return fail('missing_models', 'model files are missing (still downloading, or not installed)')
    if code == 5:
        return fail('no_output', 'the run finished but saved no file')
    return fail('failed', 'comfy_gen exited %d; see stderr' % code)


class Server:
    """The tools over one comfy_gen.py. comfy_gen: the script's path; env: its environment (None:
    os.environ); python: the interpreter; margin_s: added to a call's timeout_s + lock_wait_s for
    its ceiling."""

    def __init__(self, comfy_gen, env=None, python=sys.executable, margin_s=MARGIN_S):
        self.comfy_gen, self.env, self.python, self.margin_s = comfy_gen, env, python, margin_s

    def tool_list(self):
        return [{'name': n, 'description': d, 'inputSchema': s,
                 'annotations': {'readOnlyHint': n == 'comfy_check', 'destructiveHint': False,
                                 'openWorldHint': False}}
                for n, (d, s, _) in TOOLS.items()]

    def known(self, name):
        return name in TOOLS

    def call(self, name, args):
        """(payload, is_error) for one tool call. Never raises."""
        if name not in TOOLS:
            return {'ok': False, 'error': {'code': UNKNOWN_TOOL, 'message': 'unknown tool %s'
                                           % (name,), 'field': 'name'}}, True
        try:
            a = mcpwire.check_args(TOOLS[name][1], args if args is not None else {})
            _check_paths(a)
            ceiling = CHECK_S if name == 'comfy_check' else (
                a.get('timeout_s', TIMEOUT_DEFAULT_S) + a.get('lock_wait_s', LOCK_WAIT_MAX_S)
                + self.margin_s)
            return self._run(name, argv(name, a), ceiling)
        except ToolError as e:
            return {'ok': False, 'error': e.error}, True
        except Exception as e:          # a bug here must not take the server down
            return {'ok': False, 'error': {'code': 'internal', 'message': '%s: %s' % (
                type(e).__name__, e), 'field': None, 'trace': traceback.format_exc(limit=5)}}, True

    def _run(self, name, args, ceiling):
        env = os.environ if self.env is None else self.env
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            p = spawn.popen([self.python, self.comfy_gen] + args, stdin=subprocess.DEVNULL,
                            stdout=out, stderr=err, env=env)
            ctime = process.proc_ctime(p.pid)
            try:
                code = p.wait(ceiling)
            except subprocess.TimeoutExpired:
                if ctime is not None:       # comfy_gen, the lock run and all they started
                    process.kill_tree(p.pid, ctime)
                p.kill()
                p.wait()
                code = None
            texts = []
            for f in (out, err):
                f.seek(0)
                texts.append(f.read().decode('utf-8', 'replace'))
        if code is None:
            return {'ok': False, 'exit': None, 'stdout': _tail(texts[0]), 'stderr': _tail(texts[1]),
                    'error': {'code': 'timeout', 'field': None, 'message': 'no answer within %d s: '
                              'comfy_gen and everything it started were ended' % ceiling}}, True
        payload, is_error = classify(name, code, texts[0], texts[1])
        if payload.get('error', {}).get('code') == 'comfy_down':
            payload['error']['message'] = (
                'ComfyUI at %s is not running and could not be started; see stderr. Report the '
                'outage: never write placeholders in place of outputs.' % env.get('COMFY_URL', DEFAULT_URL))
        return payload, is_error

    def handle(self, msg):
        """One JSON-RPC message (or a batch list) -> the response, or None for notifications."""
        return mcpwire.dispatch(self, msg, INFO)
