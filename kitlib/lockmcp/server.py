"""The lock MCP server (ARCHITECTURE.md, Scheduler UI; docs/lock-mcp.md): MCP tools that are thin
wrappers over kitlib.lock.api, and nothing else. JSON-RPC 2.0 over stdio, one message per
line, written here on the standard library (the kit uses no packages, CLAUDE.md).

Read tools only, open to all (the owner's decision, docs/lock-mcp.md "No write tools"): the server has no write tool, so no session mark
and no process tree decides who may write through it. The owner changes the lock outside any agent
session (docs/lock-mcp.md). The retired write names are pinned in kitlib.lockmcp.OWNER_ONLY:
tools/list never lists one, tools/call answers it as an unknown tool, and the guard still denies
them. A lock error (HoldsUnreadable among them) comes back as a tool result with isError true,
never as a crashed server or a JSON-RPC error.

Server(store).handle(message) -> the response (or None for a notification);
serve(server, rfile, wfile) runs it over two binary streams until rfile ends.
"""
import traceback

from kitlib.lock import api
from kitlib.lock.store import ID_RE, Store
from kitlib import mcpwire
from kitlib.mcpwire import ToolError
from kitlib.lockmcp import OWNER_ONLY, SERVER_NAME

SERVER_VERSION = "0.1.0"
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")    # newest first
WAIT_MAX_S = 60.0
INFO = {"name": SERVER_NAME, "version": SERVER_VERSION, "protocols": PROTOCOLS,
        "instructions": "The machine lock (kitlib.lock.api): read tools only, open to all. The owner "
                        "changes the lock outside any agent session."}

_ISO = {"type": "string", "description": "An ISO time with its offset, like 2026-10-06T14:00:00Z."}
_RUN_ID = {"type": "string", "description": "A run id, like r-20261006T120000Z-abcdef."}
_HOLD_ID = {"type": "string", "description": "A hold id, like h-20261006T120000Z-abcd."}


def _obj(props, required=()):
    return {"type": "object", "properties": props, "required": list(required),
            "additionalProperties": False}


# name -> (description, input schema); every tool reads
TOOLS = {
    "lock_snapshot": (
        "The machine lock now (kitlib.lock.api.snapshot, docs/lock-api.md Snapshot): "
        "schema_version, revision, hardware, layout, slots, runs, queue, holds (and holds_error), "
        "game, kinds and stats. Large; prefer lock_run or lock_hold for one record.",
        _obj({"history_days": {"type": "number", "description": "Stats range in days (default 7)."},
              "since": _ISO, "until": _ISO})),
    "lock_wait_change": (
        "The snapshot once the lock's revision moves past `revision`, or after timeout_s "
        "(default 30, at most 60); the same revision back means nothing was written.",
        _obj({"revision": {"type": "integer"},
              "timeout_s": {"type": "number", "description": "Seconds to wait, at most 60."}},
             ["revision"])),
    "lock_stats": (
        "Run history per kind and repo (the snapshot's stats): runs, done, failed, interrupted, "
        "held_s, wait_s, cpu_s, peaks, running_s (background runs' summed running time).",
        _obj({"days": {"type": "number"}, "since": _ISO, "until": _ISO})),
    "lock_run": (
        "One run's record, live (live: true) or ended; found: false when there is none.",
        _obj({"id": _RUN_ID}, ["id"])),
    "lock_hold": (
        "One hold's record, live (live_record: true, as the snapshot shows it) or ended; "
        "found: false when there is none.",
        _obj({"id": _HOLD_ID}, ["id"])),
}


def check_read_only(tools, owner_only):
    """Raises RuntimeError when `tools` names a retired owner write: a real check, not an assert,
    so `python -O` keeps it. Run once at import, on TOOLS and OWNER_ONLY."""
    served = sorted(set(tools) & set(owner_only))
    if served:
        raise RuntimeError("the lock MCP server must not serve a retired owner write: %s"
                           % ", ".join(served))


check_read_only(TOOLS, OWNER_ONLY)

UNKNOWN_TOOL = "unknown_tool"


def _unknown(name):
    """True when `name` is no tool this server serves (a retired write among them)."""
    return not (isinstance(name, str) and name in TOOLS)


def _id(v, prefix):
    """A run (r-) or hold (h-) id as the lock makes them (store.ID_RE, the whole string: a
    re.match `$` also matches before a final newline); anything else is refused before it
    reaches a path."""
    if not (isinstance(v, str) and v.startswith(prefix + "-") and ID_RE.fullmatch(v)):
        raise ToolError("invalid", "id must be a %s id like %s-20261006T120000Z-abcd" % (
            "run" if prefix == "r" else "hold", prefix), "id")
    return v



def _failed(rec):
    """True when a record read came back as the api's error result ({ok: false, error})."""
    return isinstance(rec, dict) and rec.get("ok") is False

class Server:
    """The read tools over one store (None: the machine's). actor is ignored: no tool writes, so no
    tool asks who is calling (tests/lockmcp/scratch_server.py still passes one)."""

    def __init__(self, store=None, actor=None):
        self.store = store      # None: built on the first call and kept for the server's life, so the
                                # hardware (10 s) and gpu VRAM probe (5 s) caches hit. Disk state
                                # (revision, holds, runs, queue) is still read on every call.

    # ---------------------------------------------------------------- tools
    def tool_list(self):
        return [{"name": n, "description": d, "inputSchema": s,
                 "annotations": {"readOnlyHint": True, "destructiveHint": False}}
                for n, (d, s) in TOOLS.items()]

    def call(self, name, args):
        """(payload, is_error) for one tool call. Never raises. A name this server does not serve
        is refused as handle refuses it over JSON-RPC (unknown tool), before any argument check."""
        if _unknown(name):
            return {"ok": False, "error": {"code": UNKNOWN_TOOL, "message": "unknown tool %s" % (name,),
                                           "field": "name"}}, True
        try:
            a = mcpwire.check_args(TOOLS[name][1], args if args is not None else {})
            if self.store is None:      # inside the try: a store that cannot be built is a reply
                self.store = Store()
            return getattr(self, "_t_" + name)(a)
        except ToolError as e:
            return {"ok": False, "error": e.error}, True
        except api.ApiError as e:
            return {"ok": False, "error": {"code": e.code, "message": e.message,
                                           "field": e.field}}, True
        except OSError as e:          # HoldsUnreadable, QueueUnreadable, a store that won't read
            return {"ok": False, "error": {"code": "store", "message": str(e) or repr(e),
                                           "field": None}}, True
        except Exception as e:        # a lock bug must not take the server down
            return {"ok": False, "error": {"code": "internal", "message": "%s: %s" % (
                type(e).__name__, e), "field": None,
                "trace": traceback.format_exc(limit=5)}}, True

    def _failure(self, res):
        """The api's error result ({ok: false, error, snapshot}) without the snapshot
        (lock_snapshot gives it), keeping its revision."""
        snap = res.get("snapshot")
        out = {k: v for k, v in res.items() if k != "snapshot"}
        out["revision"] = snap.get("revision") if isinstance(snap, dict) else None
        return out, not res.get("ok")

    def _t_lock_snapshot(self, a):
        return api.snapshot(self.store, history_days=a.get("history_days", 7),
                            since=a.get("since"), until=a.get("until")), False

    def _t_lock_wait_change(self, a):
        t = min(max(float(a.get("timeout_s", 30.0)), 0.0), WAIT_MAX_S)
        return api.wait_change(a["revision"], timeout_s=t, store=self.store), False

    def _t_lock_stats(self, a):
        return api.stats(self.store, days=a.get("days", 7), since=a.get("since"),
                         until=a.get("until")), False

    def _t_lock_run(self, a):
        rec = api.run_record(_id(a["id"], "r"), self.store)
        if _failed(rec):
            return self._failure(rec)
        return {"found": rec is not None, "run": rec}, False

    def _t_lock_hold(self, a):
        rec = api.hold_record(_id(a["id"], "h"), self.store)
        if _failed(rec):              # holds unreadable: the api's store error result
            return self._failure(rec)
        return {"found": rec is not None, "hold": rec}, False

    # ---------------------------------------------------------------- JSON-RPC
    def known(self, name):
        return not _unknown(name)

    def handle(self, msg):
        """One JSON-RPC message (or a batch list) -> the response, or None for notifications."""
        return mcpwire.dispatch(self, msg, INFO)


serve = mcpwire.serve   # the wire the kit's MCP servers share
