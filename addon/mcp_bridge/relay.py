"""Remote control relay for the Blender Android MCP bridge.

The bridge listens on 127.0.0.1 inside the phone, so nothing outside can reach
it. This module turns that around: the phone polls a relay over plain HTTPS, so
there is no inbound port, no tunnel binary and no account on the device.

The relay is the app's own backend function, which keeps the queue in the app's
database. Every call carries the shared token, and the relay marks a request
delivered before returning it, so a request runs exactly once even if two polls
overlap.

Each request is one JSON-RPC message forwarded verbatim to the local bridge, so
the whole 29-tool surface is reachable. Replies are the bridge's own bytes.
"""

import json
import socket
import threading
import time
import urllib.request

RELAY_URL = "https://superagent-e15efe6b.base44.app/functions/blenderRelay"
LOCAL_HOST = "127.0.0.1"
LOCAL_PORT = 9876
TIMEOUT = 30
POLL_SECONDS = 2.0
RETRY_SECONDS = 6.0

_state = {
    "thread": None,
    "stop": False,
    "running": False,
    "token": None,
    "served": 0,
    "last_error": None,
}


def _relay(payload):
    """One call to the relay function. Returns its JSON reply.

    Goes through net.request rather than urllib, because a VPN or ad-blocker that
    answers the device resolver with 127.0.0.1 makes urllib fail with ECONNREFUSED
    even though the phone has internet. net.request falls back to DNS-over-HTTPS
    and an address-pinned TLS connection in that case.
    """
    data = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    try:
        from . import net
        status, raw = net.request("POST", RELAY_URL, data, headers, TIMEOUT)
        if status != 200:
            raise OSError("relay answered HTTP %s" % status)
    except ImportError:
        request = urllib.request.Request(RELAY_URL, data=data, method="POST",
                                         headers=headers)
        raw = urllib.request.urlopen(request, timeout=TIMEOUT).read()
    return json.loads(raw.decode("utf-8"))


def _ask_blender(body):
    """Forward one JSON-RPC message to the local bridge and return its reply.

    Talking to the bridge over its own socket rather than importing the module
    means this file also works when it is fetched and run on its own, which is
    how it can be started without waiting for a new build.
    """
    sock = socket.create_connection((LOCAL_HOST, LOCAL_PORT), timeout=TIMEOUT)
    try:
        stream = sock.makefile("rwb")
        stream.write((json.dumps(body) + "\n").encode("utf-8"))
        stream.flush()
        line = stream.readline()
        if not line:
            return {"jsonrpc": "2.0", "id": body.get("id"),
                    "error": {"code": -32000, "message": "bridge closed the connection"}}
        return json.loads(line.decode("utf-8"))
    finally:
        try:
            sock.close()
        except Exception:
            pass


def _loop():
    while not _state["stop"]:
        try:
            reply = _relay({"token": _state["token"], "op": "poll"})
            for item in reply.get("items") or []:
                result = _ask_blender(item.get("body") or {})
                _relay({"token": _state["token"], "op": "reply",
                        "id": item.get("id"), "body": result})
                _state["served"] += 1
            _state["last_error"] = None
            time.sleep(POLL_SECONDS)
        except Exception as exc:
            # Offline or the relay hiccuped: keep going, never require the user
            # to restart anything.
            _state["last_error"] = "%s: %s" % (type(exc).__name__, exc)
            time.sleep(RETRY_SECONDS)


def start(token):
    """Begin serving. Safe to call twice."""
    if _state["running"]:
        return True
    _state.update(token=token, stop=False, running=True, last_error=None)
    thread = threading.Thread(target=_loop, name="blender-relay", daemon=True)
    _state["thread"] = thread
    thread.start()
    return True


def stop():
    _state["stop"] = True
    _state["running"] = False


def status():
    return {
        "running": _state["running"],
        "served": _state["served"],
        "last_error": _state["last_error"],
    }


if __name__ == "__main__":
    import sys
    if len(sys.argv) >= 2:
        start(sys.argv[1])
        print("relay serving with token", sys.argv[1])
        while True:
            time.sleep(5)
