"""The Blender MCP server (docs/blender-mcp.md "Tools"): six tools over one Bridge (instance.py),
JSON-RPC 2.0 over stdio on the wire the kit's MCP servers share (kitlib.mcpwire).

A tool's failure comes back as a tool result with isError true and {ok: false, error: {code,
message}}, never as a crashed server. An add-on error (the code raised in Blender) is a result
with isError true that keeps the add-on's reply, its traceback included.

Server(bridge).handle(message) -> the response (or None for a notification); run(rfile, wfile)
serves until rfile ends, with the bridge's watcher running, and then closes every Blender.
"""
import traceback

from kitlib import mcpwire
from kitlib.mcpwire import ToolError

from . import IDLE_S, SERVER_NAME, TOOL_NAMES, addon, codes
from .instance import Bridge, BridgeError, WAIT_MAX_S

SERVER_VERSION = '0.1.0'
PROTOCOLS = ('2025-06-18', '2025-03-26', '2024-11-05')     # newest first
CALL_MAX_S = 3600.0
EXEC_S = 120.0
RENDER_S = 300.0
INSPECT_S = 60.0
SIZE_MAX = 8192
UNKNOWN_TOOL = 'unknown_tool'

_HANDLE = {'type': 'string', 'description': 'The handle blender_open gave (its lock run id).'}
_TIMEOUT = {'type': 'number', 'description': 'Seconds the call may take, at most %d; past it the '
            'Blender is ended (the add-on cannot stop running code).' % CALL_MAX_S}


def _obj(props, required=()):
    return {'type': 'object', 'properties': props, 'required': list(required),
            'additionalProperties': False}


# name -> (description, input schema, read only)
TOOLS = {
    'blender_open': (
        'Starts a headless Blender of your own for the worktree, booked through the machine lock '
        '(kind render, one gpu slot) and serving the Blender Lab MCP add-on on a port of its own '
        '(9877-9899). Returns its handle. It is closed by blender_close, after %d min with no call, '
        'or when this session ends. wait_s: how long to wait for the lock (default 0: refused at '
        'once when no slot is free).' % (IDLE_S // 60),
        _obj({'worktree': {'type': 'string', 'description': 'Your worktree, an absolute path; '
                           'Blender runs in it.'},
              'wait_s': {'type': 'number', 'description': 'Seconds to wait for the lock, at most '
                         '%d.' % WAIT_MAX_S}}, ['worktree']), False),
    'blender_list': (
        "This session's Blenders: open ones (handle, port, pid, lock run, calls, idle time) and "
        'the last ended ones with why they ended.',
        _obj({}), True),
    'blender_inspect': (
        'A summary of the Blender\'s open scene: objects (type, transform, dimensions, materials, '
        'modifiers, mesh counts; the first %d), camera, render engine and resolution, materials '
        'and collections.' % codes.OBJECT_LIMIT,
        _obj({'handle': _HANDLE}, ['handle']), True),
    'blender_render': (
        'Renders the scene to a PNG and returns its path (read it to see it). The scene\'s render '
        'settings are put back afterwards. With no camera named and none in the scene, a '
        'temporary camera frames every renderable object. engine: workbench (default, fast), '
        'eevee or cycles.',
        _obj({'handle': _HANDLE,
              'path': {'type': 'string', 'description': 'An absolute .png path (default: a new '
                       'file in the bridge\'s temp folder).'},
              'width': {'type': 'integer', 'description': 'Pixels, 16-%d (default 1280).' % SIZE_MAX},
              'height': {'type': 'integer', 'description': 'Pixels, 16-%d (default 720).' % SIZE_MAX},
              'engine': {'type': 'string', 'enum': sorted(codes.ENGINES)},
              'camera': {'type': 'string', 'description': 'A camera object to render from.'},
              'timeout_s': _TIMEOUT}, ['handle']), False),
    'blender_exec': (
        'Runs Python (bpy) in the Blender. Set `result` to a JSON-serialisable dict to get it '
        'back; print output comes back as stdout. An exception comes back as an error with its '
        'traceback. Default limit %d s.' % EXEC_S,
        _obj({'handle': _HANDLE, 'code': {'type': 'string', 'description': 'Python to run.'},
              'timeout_s': _TIMEOUT}, ['handle', 'code']), False),
    'blender_close': (
        'Stops the Blender and releases its lock booking (unsaved work is lost: save with '
        'blender_exec first).',
        _obj({'handle': _HANDLE}, ['handle']), False),
}
assert tuple(TOOLS) == TOOL_NAMES
INFO = {'name': SERVER_NAME, 'version': SERVER_VERSION, 'protocols': PROTOCOLS,
        'instructions': 'Headless Blenders of your own (docs/blender-mcp.md), each booked through '
                        'the machine lock. Open one with blender_open, close it with blender_close. '
                        'Blender Lab MCP add-on v%s.' % addon.ADDON_VERSION}


def _timeout(a, default):
    t = a.get('timeout_s', default)
    if not 0 < t <= CALL_MAX_S:
        raise ToolError('invalid', 'timeout_s must be more than 0 and at most %d' % CALL_MAX_S,
                        'timeout_s')
    return float(t)


def _size(a, k, default):
    v = a.get(k, default)
    if not 16 <= v <= SIZE_MAX:
        raise ToolError('invalid', '%s must be 16 to %d' % (k, SIZE_MAX), k)
    return v


def _reply(reply):
    """The add-on's reply as a tool result: ok -> {ok: true, ...}; error -> isError."""
    out = {'ok': reply.get('status') == 'ok'}
    out.update({k: v for k, v in reply.items() if k != 'status'})
    return out, not out['ok']


class Server:
    """The tools over one Bridge (None: one on the machine's lock with the real Blender)."""

    def __init__(self, bridge=None):
        self.bridge = bridge or Bridge()

    def tool_list(self):
        return [{'name': n, 'description': d, 'inputSchema': s,
                 'annotations': {'readOnlyHint': ro, 'destructiveHint': n == 'blender_close',
                                 'openWorldHint': False}}
                for n, (d, s, ro) in TOOLS.items()]

    def call(self, name, args):
        """(payload, is_error) for one tool call. Never raises."""
        if name not in TOOLS:
            return {'ok': False, 'error': {'code': UNKNOWN_TOOL, 'message': 'unknown tool %s'
                                           % (name,), 'field': 'name'}}, True
        try:
            a = mcpwire.check_args(TOOLS[name][1], args if args is not None else {})
            return getattr(self, '_t_' + name)(a)
        except ToolError as e:
            return {'ok': False, 'error': e.error}, True
        except BridgeError as e:
            return {'ok': False, 'error': {'code': e.code, 'message': e.message,
                                           'field': None}}, True
        except Exception as e:          # a bridge bug must not take the server down
            return {'ok': False, 'error': {'code': 'internal', 'message': '%s: %s' % (
                type(e).__name__, e), 'field': None, 'trace': traceback.format_exc(limit=5)}}, True

    def _t_blender_open(self, a):
        return {'ok': True, 'blender': self.bridge.open(a['worktree'], a.get('wait_s', 0))}, False

    def _t_blender_list(self, a):
        out = {'ok': True}
        out.update(self.bridge.list())
        return out, False

    def _t_blender_inspect(self, a):
        return _reply(self.bridge.call(a['handle'], codes.INSPECT, INSPECT_S))

    def _t_blender_render(self, a):
        return _reply(self.bridge.render(
            a['handle'], a.get('path'), _size(a, 'width', 1280), _size(a, 'height', 720),
            a.get('engine', 'workbench'), a.get('camera'), _timeout(a, RENDER_S)))

    def _t_blender_exec(self, a):
        return _reply(self.bridge.call(a['handle'], a['code'], _timeout(a, EXEC_S)))

    def _t_blender_close(self, a):
        return {'ok': True, 'blender': self.bridge.close(a['handle'])}, False

    # ---------------------------------------------------------------- JSON-RPC
    def known(self, name):
        return name in TOOLS

    def handle(self, msg):
        """One JSON-RPC message (or a batch list) -> the response, or None for notifications."""
        return mcpwire.dispatch(self, msg, INFO)


def run(rfile, wfile, server=None):
    """Serves `server` (default: Server()) on rfile/wfile until rfile ends, with its bridge's
    watcher running, then closes every Blender it opened."""
    server = server or Server()
    server.bridge.start_watcher()
    try:
        mcpwire.serve(server, rfile, wfile)
    finally:
        server.bridge.shutdown()
