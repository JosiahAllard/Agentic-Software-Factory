"""The stdio JSON-RPC 2.0 wire and MCP tool shell every kit MCP server shares (kitlib.lockmcp,
kitlib.hubmcp, kitlib.blendermcp, kitlib.comfymcp): the response shapes, the line loop, the
argument check and the MCP methods. What each tool does is its server's own.

serve(server, rfile, wfile) reads one JSON message per line from rfile (binary), passes each to
server.handle(message) and writes each response as one line to wfile (binary) until rfile ends.

dispatch(server, msg, info) answers one message (or a batch) for a server that has
tool_list() -> [tool], known(name) -> bool and call(name, args) -> (payload, is_error). info is
{name, version, protocols (newest first), instructions}. check_args(schema, args) checks a tool's
arguments against its input schema and raises ToolError(code, message, field).
"""
import json


class ToolError(Exception):
    """A tool's refusal: error is {code, message, field}, the tool result's error."""

    def __init__(self, code, message, field=None):
        Exception.__init__(self, message)
        self.error = {"code": code, "message": message, "field": field}


def _is(v, t):
    if t == "integer":
        return isinstance(v, int) and not isinstance(v, bool)
    if t == "number":
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    py = {"string": str, "boolean": bool, "object": dict, "array": list, "null": type(None)}.get(t)
    return py is not None and isinstance(v, py)


def check_args(schema, args):
    """args checked against an object input schema: an object, its required keys, no other keys,
    each value one of its property's types (a type or a list of them, "null" among them) and in
    its enum when it has one. Returns args; raises ToolError("invalid", ..., field)."""
    props = schema["properties"]
    if not isinstance(args, dict):
        raise ToolError("invalid", "arguments must be an object")
    for k in args:
        if k not in props:
            raise ToolError("invalid", "unknown argument %s" % k, k)
    for k in schema["required"]:
        if k not in args:
            raise ToolError("invalid", "%s is required" % k, k)
    for k, v in args.items():
        prop = props[k]
        types = prop.get("type")
        types = types if isinstance(types, list) else [types]
        if not any(_is(v, t) for t in types):
            raise ToolError("invalid", "%s must be %s" % (k, " or ".join(types)), k)
        if "enum" in prop and v not in prop["enum"]:
            raise ToolError("invalid", "%s is one of %s" % (k, ", ".join(map(str, prop["enum"]))), k)
    return args


def dispatch(server, msg, info):
    """One JSON-RPC message, or a batch list, -> the response (None for notifications only).
    An empty batch is an invalid request (-32600), as the JSON-RPC spec says. Each message of a
    batch goes through server.handle, so a subclass's handle override runs inside a batch too."""
    if isinstance(msg, list):
        if not msg:
            return err(None, -32600, "invalid request: an empty batch")
        out = [r for r in (server.handle(m) for m in msg) if r is not None]
        return out or None
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(
            msg.get("method"), str):
        return err(msg.get("id") if isinstance(msg, dict) else None, -32600, "invalid request")
    mid, method, params = msg.get("id"), msg["method"], msg.get("params") or {}
    if "id" not in msg:
        return None                 # notifications/initialized, cancelled: nothing to say
    if not isinstance(params, dict):
        return err(mid, -32602, "params must be an object")
    if method == "initialize":
        want = params.get("protocolVersion")
        protocols = info["protocols"]
        return ok(mid, {"protocolVersion": want if want in protocols else protocols[0],
                        "capabilities": {"tools": {"listChanged": False}},
                        "serverInfo": {"name": info["name"], "version": info["version"]},
                        "instructions": info["instructions"]})
    if method == "ping":
        return ok(mid, {})
    if method == "tools/list":
        return ok(mid, {"tools": server.tool_list()})
    if method == "tools/call":
        name = params.get("name")
        if not server.known(name):
            return err(mid, -32602, "unknown tool %s" % (name,))
        payload, is_error = server.call(name, params.get("arguments"))
        text = json.dumps(payload, ensure_ascii=False, default=str)
        res = {"content": [{"type": "text", "text": text}], "isError": is_error}
        if isinstance(payload, dict):
            res["structuredContent"] = json.loads(text)
        return ok(mid, res)
    return err(mid, -32601, "method not found: %s" % method)


def ok(mid, result):
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def err(mid, code, message):
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def serve(server, rfile, wfile):
    """Reads one JSON message per line from rfile (binary) and writes each response as one line to
    wfile (binary) until rfile ends. A line that is not JSON gets a parse error (-32700)."""
    for raw in iter(rfile.readline, b""):
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            resp = err(None, -32700, "parse error")
        else:
            try:
                resp = server.handle(msg)
            except Exception as e:        # never down: the client gets an internal error
                mid = msg.get("id") if isinstance(msg, dict) else None
                resp = err(mid, -32603, "internal error: %s: %s" % (type(e).__name__, e))
        if resp is not None:
            wfile.write(json.dumps(resp, ensure_ascii=True, default=str).encode("utf-8") + b"\n")
            wfile.flush()
