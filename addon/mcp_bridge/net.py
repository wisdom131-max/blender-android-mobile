"""Resilient HTTPS for the Blender Android app.

The device resolver cannot always be used: a VPN, a private-DNS setting or a
firewall app can answer with 127.0.0.1, and then every urllib call fails with
ECONNREFUSED even though the phone has working internet. This module keeps the
ordinary path first and adds a fallback that does not depend on the device
resolver at all:

  1. ask a public resolver over UDP (1.1.1.1, then 8.8.8.8) for the address,
  2. connect to that address, and still verify the certificate against the real
     hostname by passing server_hostname to the TLS layer.

diagnose() reports every layer, so a failure names the layer that broke instead
of surfacing as one opaque connection error.
"""

import http.client
import random
import socket
import ssl
import struct
from urllib.parse import urlsplit

PUBLIC_DNS = ("1.1.1.1", "8.8.8.8")

# The local bridge, used by diagnose() to prove sockets work at all when every
# remote connection fails. Defined here so this module needs no import from relay.
BRIDGE_HOST = "127.0.0.1"
BRIDGE_PORT = 9876

# Port 443, so these still work where UDP/53 is blocked. The IP-literal endpoint is
# first because it needs no lookup of its own, which is the point when the device
# resolver is the thing that is broken.
DOH_ENDPOINTS = (
    "https://1.1.1.1/dns-query?name=%s&type=A",
    "https://dns.google/resolve?name=%s&type=A",
    "https://cloudflare-dns.com/dns-query?name=%s&type=A",
)


def _skip_name(data, index):
    while index < len(data):
        length = data[index]
        if length == 0:
            return index + 1
        if length & 0xC0 == 0xC0:
            return index + 2
        index += length + 1
    return index


def _dns_a(name, server, timeout=5.0):
    """One A query over UDP. Returns the addresses, or an empty list."""
    query_id = random.randint(0, 0xFFFF)
    header = struct.pack("!HHHHHH", query_id, 0x0100, 1, 0, 0, 0)
    labels = b"".join(bytes([len(part)]) + part.encode("ascii") for part in name.split("."))
    question = labels + b"\x00" + struct.pack("!HH", 1, 1)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        sock.sendto(header + question, (server, 53))
        data = sock.recv(4096)
    finally:
        sock.close()

    if len(data) < 12:
        return []
    answers = struct.unpack("!H", data[6:8])[0]
    index = len(header) + len(question)
    found = []
    for _ in range(answers):
        index = _skip_name(data, index)
        if index + 10 > len(data):
            break
        rtype, _rclass, _ttl, length = struct.unpack("!HHIH", data[index:index + 10])
        index += 10
        payload = data[index:index + length]
        index += length
        if rtype == 1 and length == 4:
            found.append(".".join(str(byte) for byte in payload))
    return found


def _doh_a(name, timeout=8.0):
    """A lookup over DNS-over-HTTPS. Uses port 443, so it survives a blocked UDP/53."""
    import json

    last = None
    for base in DOH_ENDPOINTS:
        try:
            status, payload = request("GET", base % name,
                                      headers={"Accept": "application/dns-json"},
                                      timeout=timeout)
            if status != 200:
                last = "status %s from %s" % (status, base)
                continue
            document = json.loads(payload.decode("utf-8", "replace"))
            found = [answer["data"] for answer in (document.get("Answer") or [])
                     if answer.get("type") == 1 and answer.get("data")]
            if found:
                return found
            last = "no A record from %s" % base
        except Exception as exc:
            last = "%s: %s: %s" % (base, type(exc).__name__, exc)
    if last:
        raise OSError(last)
    return []


def resolve(name, timeout=5.0):
    """Addresses for a host: device resolver, then DoH, then plain public DNS.

    A device resolver that answers 127.0.0.1 or 0.0.0.0 is treated as a lie, not an
    answer: that is exactly what a VPN or an ad-blocker returns for a blocked host,
    and trusting it is what turns "no route" into a refused connection.
    """
    try:
        address = socket.gethostbyname(name)
        if address and not address.startswith(("127.", "0.")):
            return [address], "device"
    except Exception:
        pass
    try:
        found = _doh_a(name)
        if found:
            return found, "doh"
    except Exception:
        pass
    for server in PUBLIC_DNS:
        try:
            found = _dns_a(name, server, timeout)
            if found:
                return found, "public:%s" % server
        except Exception:
            continue
    return [], "none"


def _raw_https(host, address, port, method, path, body, headers, timeout):
    """One request over TLS pinned to an address, verified against the hostname."""
    context = ssl.create_default_context()
    sock = socket.create_connection((address, port), timeout=timeout)
    try:
        tls = context.wrap_socket(sock, server_hostname=host)
        lines = ["%s %s HTTP/1.1" % (method, path)]
        for key, value in headers.items():
            lines.append("%s: %s" % (key, value))
        if body is not None:
            lines.append("Content-Length: %d" % len(body))
        request = ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")
        tls.sendall(request + (body or b""))

        chunks = []
        while True:
            piece = tls.recv(65536)
            if not piece:
                break
            chunks.append(piece)
    finally:
        sock.close()

    raw = b"".join(chunks)
    head, _, payload = raw.partition(b"\r\n\r\n")
    status_line = head.split(b"\r\n", 1)[0].split(b" ")
    status = int(status_line[1]) if len(status_line) > 1 else 0
    lowered = head.lower()
    if b"transfer-encoding: chunked" in lowered:
        payload = _dechunk(payload)
    return status, payload


def _dechunk(payload):
    out = []
    while payload:
        line, _, rest = payload.partition(b"\r\n")
        try:
            size = int(line.split(b";")[0].strip() or b"0", 16)
        except ValueError:
            break
        if size == 0:
            break
        out.append(rest[:size])
        payload = rest[size + 2:]
    return b"".join(out)


def request(method, url, body=None, headers=None, timeout=30):
    """(status, body) for a URL, trying the normal path before the fallback."""
    parts = urlsplit(url)
    host = parts.hostname
    port = parts.port or 443
    path = parts.path or "/"
    if parts.query:
        path = "%s?%s" % (path, parts.query)

    sent = dict(headers or {})
    sent.setdefault("Host", host)
    sent.setdefault("Connection", "close")
    if isinstance(body, str):
        body = body.encode("utf-8")

    errors = []
    try:
        conn = http.client.HTTPSConnection(host, port, timeout=timeout)
        conn.request(method, path, body=body, headers=sent)
        response = conn.getresponse()
        payload = response.read()
        conn.close()
        return response.status, payload
    except Exception as exc:
        errors.append("direct %s: %s" % (type(exc).__name__, exc))

    addresses, source = resolve(host)
    for address in addresses:
        try:
            return _raw_https(host, address, port, method, path, body, sent, timeout)
        except Exception as exc:
            errors.append("%s via %s: %s: %s"
                          % (source, address, type(exc).__name__, exc))

    raise OSError("no route to %s: %s" % (host, "; ".join(errors) or "unresolved"))


def diagnose(hosts=None, port=443, timeout=6.0):
    """A short report of what the network actually does, as plain lines.

    Written for a phone: each line stands alone, and no line needs a traceback to
    be understood. Interface enumeration is deliberately absent, because Android
    denies netlink sockets to ordinary apps and socket.if_nameindex() raises
    PermissionError there, which says nothing about connectivity.
    """
    if hosts is None:
        hosts = ("1.1.1.1", "8.8.8.8", "superagent-e15efe6b.base44.app",
                 "raw.githubusercontent.com")
    lines = []
    for host in hosts:
        try:
            address = socket.gethostbyname(host)
            lines.append("dns  %s -> %s" % (host, address))
        except Exception as exc:
            address = host
            lines.append("dns  %s FAILED %s" % (host, type(exc).__name__))
        try:
            sock = socket.create_connection((address, port), timeout)
            sock.close()
            lines.append("tcp  %s:%s OK" % (address, port))
        except Exception as exc:
            lines.append("tcp  %s:%s %s" % (address, port, type(exc).__name__))

    # The local bridge: proves sockets work at all when every remote one fails.
    try:
        sock = socket.create_connection((BRIDGE_HOST, BRIDGE_PORT), 3.0)
        sock.close()
        lines.append("bridge %s:%s OK" % (BRIDGE_HOST, BRIDGE_PORT))
    except Exception as exc:
        lines.append("bridge %s:%s %s" % (BRIDGE_HOST, BRIDGE_PORT, type(exc).__name__))

    addresses, source = resolve("superagent-e15efe6b.base44.app")
    lines.append("resolve via %s -> %s" % (source, ",".join(addresses) or "nothing"))
    return lines
