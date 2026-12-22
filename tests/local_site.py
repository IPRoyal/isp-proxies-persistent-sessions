"""A local test site that sets cookies and remembers which IP a login came from.

The mock proxies forward to it and add ``X-Mock-Exit-IP``, which the site
treats as the visitor's IP. Routes:

    /ip                    the visitor's IP and a newline, like ipv4.icanhazip.com
    /cookies/set?k=v&...   sets the cookies, then 302 to /cookies (like httpbin.org)
    /cookies               {"cookies": {...}} (like httpbin.org)
    /login?user=NAME       sets a ``sid`` cookie bound to the visitor's IP
    /account               200 for a known sid from the same IP; 401 for no or an
                           unknown sid; 403 when the sid arrives from another IP
    /                      a small HTML page (for localStorage in the browser)

The httpbin.org routes copy the status, Location and JSON shape captured in
tests/fixtures. The cookies are set without ``Secure``, because this site is
plain HTTP.
"""

from __future__ import annotations

import json
import secrets
import threading
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, List, Tuple
from urllib.parse import parse_qsl, urlsplit

HOST = "site.test"
BASE_URL = f"http://{HOST}"

REDIRECT_BODY = (
    b'<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 3.2 Final//EN">\n<title>Redirecting...</title>\n'
    b"<h1>Redirecting...</h1>\n<p>You should be redirected automatically to target URL: "
    b'<a href="/cookies">/cookies</a>.  If not click the link.'
)


class _Handler(BaseHTTPRequestHandler):
    server_version = "LocalSite/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _ip(self) -> str:
        return self.headers.get("X-Mock-Exit-IP") or self.client_address[0]

    def _cookies(self) -> Dict[str, str]:
        jar = SimpleCookie()
        jar.load(self.headers.get("Cookie", ""))
        return {name: morsel.value for name, morsel in jar.items()}

    def _send(self, status: int, body: bytes, content_type: str, extra: List[Tuple[str, str]] = ()) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        for name, value in extra:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        site = self.server.site
        url = urlsplit(self.path)
        query = dict(parse_qsl(url.query))
        ip = self._ip()
        with site.lock:
            site.visits.append({"path": url.path, "ip": ip, "cookies": self._cookies()})

        if url.path == "/ip":
            self._send(200, f"{ip}\n".encode(), "text/plain")
        elif url.path == "/cookies/set":
            headers = [("Location", "/cookies")]
            headers += [("Set-Cookie", f"{name}={value}; Path=/") for name, value in query.items()]
            self._send(302, REDIRECT_BODY, "text/html; charset=utf-8", headers)
        elif url.path == "/cookies":
            body = json.dumps({"cookies": self._cookies()}, indent=2, sort_keys=True) + "\n"
            self._send(200, body.encode(), "application/json")
        elif url.path == "/login":
            sid = secrets.token_hex(8)
            with site.lock:
                site.sessions[sid] = (query.get("user", "unknown-user"), ip)
            cookie = f"sid={sid}; Path=/; HttpOnly; Max-Age=86400"
            self._send(200, b"logged in\n", "text/plain", [("Set-Cookie", cookie)])
        elif url.path == "/account":
            sid = self._cookies().get("sid")
            with site.lock:
                session = site.sessions.get(sid)
            if session is None:
                self._send(401, b"not logged in\n", "text/plain")
            elif session[1] != ip:
                self._send(403, f"session started from {session[1]}, now {ip}\n".encode(), "text/plain")
            else:
                self._send(200, f"user {session[0]} from {ip}\n".encode(), "text/plain")
        elif url.path == "/":
            self._send(200, b"<!doctype html><title>local site</title><p>local test site</p>", "text/html")
        else:
            self._send(404, b"not found\n", "text/plain")


class LocalSite:
    def __init__(self) -> None:
        self.sessions: Dict[str, Tuple[str, str]] = {}
        self.visits: list = []
        self.lock = threading.Lock()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.server.daemon_threads = True
        self.server.site = self
        self.port = self.server.server_address[1]
        self._thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)

    @property
    def route(self) -> Dict[str, Tuple[str, int]]:
        """The routes argument for MockProxy: site.test goes to this server."""
        return {HOST: ("127.0.0.1", self.port)}

    def __enter__(self) -> "LocalSite":
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.server.shutdown()
        self.server.server_close()
