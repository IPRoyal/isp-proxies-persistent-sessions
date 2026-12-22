"""A small local HTTP proxy that stands in for one static IP.

Each MockProxy has an ``exit_ip``. It forwards plain-HTTP requests for the
hosts in ``routes`` to the local test site and adds an ``X-Mock-Exit-IP``
header, so the site sees which "IP" a request came from. Tests start one mock
proxy per profile, each with its own exit IP.

Authentication works like a static proxy's two options:

- login: ``MockProxy(exit_ip, routes, username=..., password=...)`` answers
  407 until the request carries those credentials;
- whitelist: ``MockProxy(exit_ip, routes, whitelist=["127.0.0.1"])`` lets in
  requests from those client addresses without credentials, and answers 407 to
  any other address.

``fail_with = 502`` makes it fail every request; ``exit_ip`` can be changed
between requests to stand for a replaced IP. CONNECT gets a 502: the tests use
plain-HTTP URLs, so clients send whole requests to the proxy.
"""

from __future__ import annotations

import base64
import http.client
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, Iterable, Optional, Tuple
from urllib.parse import urlsplit

_HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authorization", "proxy-authenticate", "proxy-connection",
    "te", "trailers", "transfer-encoding", "upgrade",
}


class _Handler(BaseHTTPRequestHandler):
    server_version = "MockStaticProxy/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # keep test output quiet
        pass

    def _credentials(self) -> Tuple[Optional[str], Optional[str]]:
        auth = self.headers.get("Proxy-Authorization")
        if not auth:
            return None, None
        scheme, _, encoded = auth.partition(" ")
        if scheme.lower() != "basic":
            return None, None
        username, _, password = base64.b64decode(encoded).decode("utf-8").partition(":")
        return username, password

    def _allowed(self) -> bool:
        proxy = self.server.mock
        username, password = self._credentials()
        if proxy.username is not None:
            ok = (username, password) == (proxy.username, proxy.password)
        else:
            ok = self.client_address[0] in proxy.whitelist
        with proxy.lock:
            proxy.seen.append({"method": self.command, "url": self.path, "username": username, "allowed": ok})
            if not ok:
                proxy.challenges += 1
        if not ok:
            self._send(407, b"", {"Proxy-Authenticate": 'Basic realm="mock"'})
        return ok

    def _send(self, status: int, body: bytes, headers: Optional[Dict[str, str]] = None) -> None:
        self.send_response(status)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_CONNECT(self):
        if self._allowed():
            self._send(502, b"")

    def _forward(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        if not self._allowed():
            return
        proxy = self.server.mock
        if proxy.fail_with:
            self._send(proxy.fail_with, b"")
            return
        target = urlsplit(self.path)
        if target.scheme != "http" or target.hostname not in proxy.routes:
            self._send(502, b"no route")
            return
        host, port = proxy.routes[target.hostname]
        headers = {k: v for k, v in self.headers.items() if k.lower() not in _HOP_BY_HOP}
        headers["X-Mock-Exit-IP"] = proxy.exit_ip
        path = target.path or "/"
        if target.query:
            path += "?" + target.query
        upstream = http.client.HTTPConnection(host, port, timeout=10)
        try:
            upstream.request(self.command, path, body=body, headers=headers)
            response = upstream.getresponse()
            data = response.read()
            self.send_response(response.status, response.reason)
            for name, value in response.getheaders():  # keeps repeated Set-Cookie headers
                if name.lower() not in _HOP_BY_HOP and name.lower() != "content-length":
                    self.send_header(name, value)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        finally:
            upstream.close()

    do_GET = do_POST = do_HEAD = _forward


class MockProxy:
    def __init__(
        self,
        exit_ip: str,
        routes: Dict[str, Tuple[str, int]],
        *,
        username: Optional[str] = None,
        password: Optional[str] = None,
        whitelist: Iterable[str] = (),
    ) -> None:
        self.exit_ip = exit_ip
        self.routes = dict(routes)
        self.username = username
        self.password = password
        self.whitelist = set(whitelist)
        self.fail_with: Optional[int] = None
        self.seen: list = []
        self.challenges = 0
        self.lock = threading.Lock()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.server.daemon_threads = True
        self.server.mock = self
        self.port = self.server.server_address[1]
        self._thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)

    @property
    def key(self) -> str:
        return f"127.0.0.1:{self.port}"

    def entry(self) -> str:
        """This proxy as a line of an IPRoyal-style list: host:port:user:pass, or host:port."""
        if self.username is None:
            return self.key
        return f"{self.key}:{self.username}:{self.password}"

    def allowed_requests(self) -> list:
        return [record for record in self.seen if record["allowed"]]

    def start(self) -> "MockProxy":
        self._thread.start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def __enter__(self) -> "MockProxy":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()
