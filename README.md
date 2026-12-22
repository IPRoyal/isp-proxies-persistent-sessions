# Persistent Sessions With ISP Proxies in Python

<a href="https://iproyal.com/isp-proxies/?utm_source=Github&utm_medium=Repo&utm_campaign=repos&utm_content=isp-proxies-persistent-sessions&utm_term=readme-product"><img width="2180" height="550" alt="IPRoyal ISP proxies" src="https://github.com/user-attachments/assets/c857fdbc-882d-4089-af87-cfa93408311d"></a>

[![tests](https://github.com/IPRoyal/isp-proxies-persistent-sessions/actions/workflows/test.yml/badge.svg)](https://github.com/IPRoyal/isp-proxies-persistent-sessions/actions/workflows/test.yml)

Persistent sessions keep each account or browser profile tied to one static IP address across script runs, with the associated cookies saved next to it. Our code ties each profile to its own IPRoyal ISP proxy.

It saves the cookies from a Requests session and a Playwright browser profile to disk and refuses to load them through any other proxy.

Before a script execution, a health check verifies that each proxy is still responding from its previous IP.

All code examples require Python 3.10+.

This repo goes with the guide [Static vs. Rotating Proxies: Which One Should You Use?](https://iproyal.com/blog/static-vs-rotating-proxies/?utm_source=Github&utm_medium=Repo&utm_campaign=repos&utm_content=isp-proxies-persistent-sessions&utm_term=readme-blog).

## Check each site's terms

Many websites have restrictions on the number of accounts one person may hold and how automated scripts can access their pages. Be sure to read the terms of each website that you intend to log in to with this code, and make sure that your use case is permitted before running the code against them.

## Quick start

```bash
git clone https://github.com/IPRoyal/isp-proxies-persistent-sessions.git
cd isp-proxies-persistent-sessions
pip install -r requirements.txt && python -m playwright install chromium
cp proxies.example.txt proxies.txt   # then paste your Formatted Proxy List
python examples/requests_profiles.py shop-a shop-b
```

Run the last command again. Now the script will load each profile's cookies from the previous run and send them with requests through the same proxy server.

It then prints out the data received from [httpbin.org](https://httpbin.org/), the cookie website that shows us what happened with the cookies:

```
profile      proxy                  exit IP          run  IP last run (from its cookie)
shop-a       203.0.113.10:12323     <exit IP A>      2    <exit IP A>
shop-b       203.0.113.11:12323     <exit IP B>      2    <exit IP B>
```

The `.env` file is not required, as the script will read `proxies.txt` by default. You can copy [`.env.example`](.env.example) into `.env` to change the proxy list, authentication method, or storage location.

## Which proxy this uses and why

By default, the code is written to work with [IPRoyal ISP proxies](https://iproyal.com/isp-proxies/?utm_source=Github&utm_medium=Repo&utm_campaign=repos&utm_content=isp-proxies-persistent-sessions&utm_term=readme-product) (also called static residential proxies). These proxies are purchased per IP address, and the IPs in an order will remain the same throughout the subscription period.

You can choose which IPs to keep when renewing or extending your order. Alternatively, if you enable the *Fresh IPs every renewal* option, you will receive a new list of IPs at each renewal, as described in the [ISP Proxies Quick-Start Guide](https://iproyal.com/quick-start-guides/static-residential-proxies/?utm_source=Github&utm_medium=Repo&utm_campaign=repos&utm_content=isp-proxies-persistent-sessions&utm_term=readme-product).

Our repository is built on that property: each profile gets assigned a single IP that you can return to. If a website associates your login with the IP address you came from, it will see the same IP each time you return to the profile.

How the proxies arrive ([IPRoyal docs](https://docs.iproyal.com/proxies/isp/using-proxy-strings)):

- **Proxy list:** dashboard → *ISP* → your order → *Proxy details* → *Formatted Proxy List*, one IP per line. *Copy list* or *Download List*, and paste it into `proxies.txt`.
- **Ports:** 12323 for HTTP/HTTPS and 12324 for SOCKS5 by default. You can change them in the order, and the list follows.
- **Auth:** a username and password, or IP whitelisting ([Order Configuration](https://docs.iproyal.com/proxies/isp/dashboard/order-configuration)). See [Login or IP Whitelisting](#login-or-ip-whitelisting) below.

Current prices: [ISP proxies pricing](https://iproyal.com/pricing/isp-proxies/?utm_source=Github&utm_medium=Repo&utm_campaign=repos&utm_content=isp-proxies-persistent-sessions&utm_term=readme-product).

### Static IPs and residential sticky sessions

[IPRoyal residential proxies](https://iproyal.com/residential-proxies/?utm_source=Github&utm_medium=Repo&utm_campaign=repos&utm_content=isp-proxies-persistent-sessions&utm_term=readme-product) are capable of maintaining a single IP address as well. Sticky sessions (`_session-` plus 8 letters or digits in the password) will maintain the same IP address until the `_lifetime-` you set (anywhere between 1 second and 7 days) expires, according to the [IPRoyal docs](https://docs.iproyal.com/proxies/residential/proxy/rotation).

When the specified lifetime expires (or when a new session ID is provided), the gateway will assign another IP from the pool.

An ISP proxy will maintain the same host, port, and IP for as long as the order is active.

A sticky session is useful when the user journey concludes within the lifetime of the session, for example, making a single registration or completing a single checkout. Returning to a profile over several weeks is the use case this repository covers.

If residential proxy credentials are provided, the live check will create a single sticky session to compare against the ISP proxies.

## How it works

### One proxy per profile

The mapping is stored in the `profiles.json` file by [`profiles.py`](profiles.py). Since each proxy is named by its `host:port` combination, the file won't have any credentials such as passwords, and changing the password on the dashboard won't move the profiles around. Here's an example file:

```json
{
  "profiles": {
    "shop-a": {"assigned": "2026-12-18T10:00:00+00:00", "proxy": "203.0.113.10:12323"},
    "shop-b": {"assigned": "2026-12-18T10:00:00+00:00", "proxy": "203.0.113.11:12323"}
  }
}
```

Assignment is deterministic: profiles that already have a proxy keep it, and new ones, in name order, take the first free proxy in list order. Each profile will be assigned a unique proxy.

If there are no free proxies left, a `NoFreeProxyError` exception will be raised.

Profiles are never moved automatically. If the assigned IP is no longer in the list (e.g., due to a renewal with fresh IPs or because you did not extend the IP), `assign` will raise `ProxyGoneError`.

`assign` will continue to fail until you manually move the profile, which you can do with these commands:

```bash
python assign.py shop-a shop-b shop-c   # assign; existing profiles keep theirs
python assign.py                        # show the mapping
python assign.py --reassign shop-b      # move shop-b to the next free IP
python assign.py --release shop-c       # free shop-c's IP
```

### Cookies on disk with Requests

[`http_session.py`](http_session.py) gives each profile a `requests.Session` on its own proxy:

```python
from http_session import ProfileSession
from profiles import ProfileMap
from proxy_config import proxies_from_env

proxies = proxies_from_env()
mapping = ProfileMap("profiles.json")
proxy = mapping.assign(["shop-a"], proxies)["shop-a"]
mapping.save()

with ProfileSession("shop-a", proxy) as session:   # loads state/cookies/shop-a.json
    session.get("https://example.com/account")
# on exit, the cookies are saved again, with the proxy they belong to
```

- **Cookies stay with their IP.** The cookie file records the proxy's `host:port`. If the profile's proxy has changed since, `ProfileSession` raises `ProxyMismatchError` instead of sending the old cookies from a new IP. Pass `allow_new_proxy=True` to send them anyway.
- **Session cookies are kept.** Cookies without an expiry date are saved too, so a login that relies on one carries over. Expired cookies are dropped when the file loads.
- **The environment can't swap the proxy.** With `trust_env` on (the default), Requests lets `HTTP_PROXY` and `HTTPS_PROXY` take priority over `Session.proxies`. `ProfileSession` turns it off, so every request goes through the profile's proxy.
- **A 407 raises `ProxyAuthError`,** for a plain response and for an HTTPS tunnel the proxy refused, and the cookies aren't saved. The User-Agent names this tool; pass `user_agent=` to change it.

### Persistent browser profiles with Playwright

Each browser profile is opened using Playwright's `launch_persistent_context` in [`browser_profile.py`](browser_profile.py). Data such as cookies, localStorage, and other parts of the profile are stored in its user-data folder, `state/browser/<profile>/`.

The browser is launched using the configured proxy for that specific profile, as can be seen in the code below:

```python
from playwright.sync_api import sync_playwright
from browser_profile import open_profile

with sync_playwright() as playwright:
    with open_profile(playwright, "shop-a", proxy) as context:
        page = context.new_page()
        page.goto("https://example.com/account")
```

We also create a marker file, `state/browser/<profile>.json`, which stores the assigned proxy. Attempting to open the profile with a different proxy will raise `ProxyMismatchError`, just like with the cookie files.

Browsers cannot have two instances running on the same user-data folder. So, you should make sure that each profile is opened only once at a time.

Playwright supports providing a username and password only for HTTP proxies. If you provide a SOCKS5 proxy with credentials, Playwright 1.66 will stop with "Browser does not support socks5 proxy authentication", so `open_profile` will proactively reject such cases.

With proxy credentials, your browser should use the HTTP port. You can also use IP whitelisting instead.

### Health check

[`health_check.py`](health_check.py) performs a single request through each proxy to [icanhazip](https://ipv4.icanhazip.com). It then compares the exit IP address with the one saved in `state/exit_ips.json`:

```bash
python health_check.py              # every proxy in the list
python health_check.py --profiles   # only proxies that have a profile
```

```
proxy               profiles  status   exit IP        last run       detail
203.0.113.10:12323  shop-a    ok       <exit IP A>    <exit IP A>
203.0.113.11:12323  shop-b    changed  <new IP>       <exit IP B>    not recorded; check it, then --accept-changes
203.0.113.12:12323  -         failed   -              <exit IP C>    HTTP 502
```

| Status | Meaning |
|---|---|
| `new` | First check of this proxy: its exit IP is recorded |
| `ok` | Same exit IP as last run |
| `changed` | A different exit IP. The stored IP stays until you run `--accept-changes` |
| `auth_failed` | The proxy answered 407: wrong credentials, or this machine's IP isn't whitelisted |
| `failed` | No answer, an error status, an answer that isn't an IP, or a profile's proxy that left the list |

The script will exit with code `1` if any of the proxies is `changed`, `auth_failed`, or `failed`. This allows your own scheduling system or a wrapper script to stop the run before any profile logs in.

### Login or IP whitelisting

IPRoyal ISP proxies take either method ([ISP Proxies Quick-Start Guide](https://iproyal.com/quick-start-guides/static-residential-proxies/?utm_source=Github&utm_medium=Repo&utm_campaign=repos&utm_content=isp-proxies-persistent-sessions&utm_term=readme-product)):

- **Username and password:** set per IP or for every IP in the order under *Change Proxies Credentials*. The guide says they can be changed or reset once per hour.
- **IP whitelisting:** add your machine's IP under *Whitelisted IPs*, and requests from it need no credentials. All ISP orders share one whitelist.

`IPROYAL_ISP_AUTH` in `.env` picks how the list is read:

| Value | What it does |
|---|---|
| `auto` (default) | Each line as written: with credentials, login; `host:port` only, whitelisting |
| `login` | Every proxy needs a username and password, from its line or from `IPROYAL_ISP_USERNAME` and `IPROYAL_ISP_PASSWORD`; a missing one stops at startup |
| `whitelist` | Credentials in the list are ignored; your IP must be on the whitelist |

Run `python assign.py` to see the authentication method for each profile. IP whitelisting works by the IP address of the machine that runs the code.

If you run the script from a laptop on a different network, a CI runner, etc., it will have an IP address that's not on your whitelist. In such cases, the login method should be used.

## Examples

| Script | What it does |
|---|---|
| [`assign.py`](assign.py) | Assign, show, move, or release profiles in `profiles.json` |
| [`requests_profiles.py`](examples/requests_profiles.py) | One `requests.Session` per profile: exit IP, a cookie run counter, and last run's IP from its cookie |
| [`playwright_profiles.py`](examples/playwright_profiles.py) | One persistent Chromium profile per profile: exit IP, a localStorage counter, and a cookie (`--headed` to watch) |
| [`health_check.py`](health_check.py) | Each proxy's exit IP against last run, with `--profiles` and `--accept-changes` |

## Changes from the guide's code

The guide compares static and rotating proxies in prose and has no code. What this repo adds:

- The guide's account-management case as code: one static IP per profile, a deterministic mapping, and no silent moves to another IP.
- Cookies and browser profiles saved per profile and tied to their proxy, for Requests and Playwright.
- A health check, so a run finds out that an IP changed or stopped answering before a profile uses it.
- Both auth methods from the ISP quick-start guide, and the dashboard's proxy list formats.

## Using another proxy

`proxies.txt` can accept static proxies from any provider, one per line. Acceptable formats are `host:port:user:pass`, `user:pass:host:port`, `user:pass@host:port`, a full `http://` or `socks5://` URL, or `host:port` for IP whitelisting.

If you have two lines that have the same host and port combination, that will be considered an error.

If you want to route every profile through one proxy instead, set `PROXY_URL` in your `.env` file. If set, the list will be ignored, and `assign.py` will let profiles share that proxy.

The other features will remain the same: each profile will still have its own cookies and browser folder.

If you want to use SOCKS5 proxies, set `IPROYAL_ISP_SCHEME=socks5` (or use `socks5://` lines) and run `pip install "requests[socks]"`. If your proxies use a login, the Playwright example will require the HTTP port.

## Tests

```bash
pip install -r requirements-dev.txt
python -m playwright install chromium
pytest
```

The offline tests do not require any proxy account or internet connection. Each profile will be assigned its own local mock proxy that forwards traffic to a local test website with its own "exit IP".

The website will set cookies and associate each login with the exit IP it has come from. Our tests check the following:

- the list parser reads every format and auth mode, and `PROXY_URL` overrides the list
- assignment is deterministic, survives a reload and a reordered list, and never moves a profile on its own
- across two runs, each profile's cookies come back and go out through its own proxy, and the site still knows the login
- cookies or a browser profile made on one proxy are refused on another, and when forced, the test site sees the IP change
- `HTTP_PROXY` in the environment doesn't take over a profile's session
- the health check reports `new`, `ok`, `changed`, `auth_failed`, and `failed`, and `--accept-changes` records a new IP
- login and whitelisting both work, and a wrong password or an IP off the whitelist raises `ProxyAuthError`
- headless Chromium keeps a persistent profile's cookies, localStorage, and IP over two launches, through a mock proxy that asks for credentials

[`tests/fixtures/README.md`](tests/fixtures/README.md) says where each fixture comes from. The tests run on every push ([`test.yml`](.github/workflows/test.yml)).

The live check is performed through IPRoyal ISP proxies. It checks the exit IP of each proxy over three new connections, runs the cookie example twice, runs the health check, and tries an incorrect password.

If `--browser` is provided, the live check will also launch each Playwright browser profile twice. Run it with this command:

```bash
python scripts/live_check.py --browser
```

On GitHub, the test is available as a manual workflow in the Actions tab ([`live-check.yml`](.github/workflows/live-check.yml)). It reads the `IPROYAL_ISP_PROXIES` secret, which should hold the Formatted Proxy List separated with commas.

Additionally, the test will read the `IPROYAL_USERNAME` and `IPROYAL_PASSWORD` secrets for the residential proxy comparison, if they are provided.

## Project layout

```
proxy_config.py          reads the proxy list from proxies.txt or .env (or PROXY_URL)
profiles.py              profiles.json: one proxy per profile, deterministic assignment
assign.py                command line for the mapping
http_session.py          requests.Session per profile, cookies saved with their proxy
browser_profile.py       Playwright persistent context per profile, on its proxy
health_check.py          exit IP per proxy against the last run
examples/                Requests and Playwright profiles, run twice to see the state carry over
proxies.example.txt      proxy list format
scripts/live_check.py    live run through IPRoyal ISP proxies
tests/                   offline tests with local mock proxies and a local test site
```

Runtime files (`proxies.txt`, `profiles.json`, `state/`) are in `.gitignore`.

## Read the full guide

Our guide explains static datacenter, ISP, and mobile proxies, rotating proxies, use cases for each, pricing models, and sticky sessions:

[Static vs. Rotating Proxies: Which One Should You Use?](https://iproyal.com/blog/static-vs-rotating-proxies/?utm_source=Github&utm_medium=Repo&utm_campaign=repos&utm_content=isp-proxies-persistent-sessions&utm_term=readme-blog)

## License

[MIT](LICENSE)
