# Test fixtures

The tests don't replay saved pages: a local test site (`tests/local_site.py`) answers through local mock proxies (`tests/mock_proxy.py`). These fixtures check that the local site answers in the same shape as the two services the examples use, and that the proxy list parser reads each format.

Captured on 2026-12-18, directly (no proxy), one plain `GET` each:

- `httpbin_cookies_set_headers.txt`: the status line and headers of `https://httpbin.org/cookies/set?runs=1&last_ip=203.0.113.7` (302 to `/cookies`, one `Set-Cookie` per cookie), with CRLF line endings turned into LF and the closing blank line left out. The `last_ip` value was a documentation address (RFC 5737) in the request, not a real IP. httpbin.org marks the cookies `Secure`; the local site leaves that out, because it's plain HTTP.
- `httpbin_cookies.json`: the body of `https://httpbin.org/cookies` sent with `Cookie: last_ip=203.0.113.7; runs=1`, byte for byte.
- `icanhazip_body.txt`: the body of `https://ipv4.icanhazip.com`, an IPv4 address and a newline. The captured address was the capturing machine's own, so it's replaced with `203.0.113.7`; the format is as received.

Hand-built:

- `proxy_list_formats.txt`: one proxy in each list format the parser accepts, with documentation addresses (203.0.113.0/24) and made-up credentials.
