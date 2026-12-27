"""Routes and access checks, independent of the HTTP server."""
import hmac, json, re, secrets
from collections import deque
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import NamedTuple
from urllib.parse import parse_qs, urlsplit

from hub import account, updates
from hub.pairing import Pairing
from hub.bundle import build, releases
from hub.storage import PLATFORMS, BadCode, BadReport, Removed, UnknownToken

LIMIT = 262144
READS = ("history", "speed", "timeline")  # the device paths that only read; the others change things
LOCAL = ("127.0.0.1", "localhost")
PAGES = {"/": ("index.html", "text/html; charset=utf-8"),
         "/app.js": ("app.js", "text/javascript; charset=utf-8"),
         "/style.css": ("style.css", "text/css; charset=utf-8"),
         "/icon.svg": ("icon.svg", "image/svg+xml"),
         "/setup": ("setup.html", "text/html; charset=utf-8"),
         "/setup.js": ("setup.js", "text/javascript; charset=utf-8"),
         "/settings": ("settings.html", "text/html; charset=utf-8"),
         "/settings.js": ("settings.js", "text/javascript; charset=utf-8"),
         "/common.js": ("common.js", "text/javascript; charset=utf-8"),
         "/platform.js": ("platform.js", "text/javascript; charset=utf-8"),
         "/charts.js": ("charts.js", "text/javascript; charset=utf-8"),
         "/timeline.js": ("timeline.js", "text/javascript; charset=utf-8"),
         "/speed.js": ("speed.js", "text/javascript; charset=utf-8")}
DOWNLOADS = {"/agent.tar.gz": "mac", "/agent-windows.tar.gz": "windows", "/agent-linux.tar.gz": "linux"}
INSTALLERS = {"/install.sh": "install.sh", "/install.ps1": "windows/install.ps1",
              "/install-linux.sh": "linux/install.sh"}
COMMANDS = {"mac": "curl -fsSL '%s/install.sh' | sh -s -- %s",
            "linux": "curl -fsSL '%s/install-linux.sh' | sh -s -- %s",
            "windows": "& ([scriptblock]::Create((irm '%s/install.ps1'))) %s"}
DEVICE = re.compile(r"^/api/devices/([0-9a-z]+)/(history|speed|timeline|retire|delete|clear)$")


class Response(NamedTuple):
    status: int
    content_type: str
    body: bytes
    location: str = ""
    cookie: str = ""


def reply(data, status=200):
    return Response(status, "application/json", json.dumps(data, allow_nan=False).encode())


def fail(status, message):
    return reply({"error": message}, status)


SESSION_SECONDS = 12 * 60 * 60
COOKIE = "__Host-muster="


def redirect(location, cookie=""):
    if cookie:
        cookie += "; Path=/; Secure; HttpOnly; SameSite=Strict"
    return Response(303, "text/plain", b"", location, cookie)


class AttemptLimit:
    """Bound attempts across the hub without trusting client-supplied forwarding headers."""
    def __init__(self, count=20):
        self.count = count
        self.times = deque()
        self.lock = Lock()

    def check(self, verify=None):
        """Return an HTTP error status or None. Successful logins cost no attempts."""
        with self.lock:
            now = monotonic()
            while self.times and self.times[0] <= now - 60:
                self.times.popleft()
            if len(self.times) >= self.count:
                return 429
            if verify and verify():
                return None
            self.times.append(now)
            return 401 if verify else None


class App:
    def __init__(self, store, root, public_url, owner, repo=None, token=None, fetch=updates.fetch,
                 key=None, admin_hash=None, first_run=False):
        """Without an owner or admin hash the hub runs in development mode: no login is required, local origins are accepted.
        key, when set, must be the first part of every path. Tailscale Serve adds it, so that nobody can
        reach the port another way and send a made-up login header."""
        self.login_limit = AttemptLimit()
        self.sessions = {}
        self.session_lock = Lock()
        self.enrol_limit = AttemptLimit()
        self.pair_limit = AttemptLimit()
        self.pairing = Pairing()
        self.admin_hash = admin_hash
        self.first_run = first_run
        self.dev = owner is None and admin_hash is None
        self._prefix = None if key is None else ("/%s/" % key).encode()
        self.store, self.root, self.owner = store, Path(root), owner
        self.repo, self._token, self._fetch = repo, token, fetch  # the GitHub token stays on the NAS
        self.url = public_url.rstrip("/")
        parts = urlsplit(self.url)
        self.origins = {"%s://%s" % (parts.scheme, parts.netloc)}
        if self.dev:
            self.origins |= {"%s://%s:%s" % (parts.scheme, host, parts.port) for host in LOCAL}
        self.releases, pin = releases(self.root)
        self.sequence = pin["sequence"] if pin else None
        built = {platform: build(self.root / "agent", platform, pin) for platform in PLATFORMS}
        self.bundles = {platform: data for platform, (data, _) in built.items()}
        self.versions = {platform: version for platform, (_, version) in built.items()}
        try:
            self.release = (self.root / "VERSION").read_text().strip() or "unknown"
        except OSError:
            self.release = "unknown"

    def handle(self, method, path, headers, body):
        headers = {k.lower(): v for k, v in headers.items()}
        if self._prefix is not None:
            n = len(self._prefix)
            if not hmac.compare_digest(path[:n].encode(), self._prefix):
                return fail(403, "not allowed")
            path = "/" + path[n:]
        if self.owner is not None and \
                headers.get("tailscale-user-login", "").lower() != self.owner.lower():
            return fail(403, "not allowed")
        if len(body) > LIMIT:
            return fail(413, "too large")
        url = urlsplit(path)
        if self.admin_hash:
            agent = ((method == "GET" and (url.path in INSTALLERS or url.path in DOWNLOADS or url.path in self.releases))
                     or (method == "POST" and url.path in ("/api/enrol", "/api/report", "/api/setup/start", "/api/setup/poll")))
            if not agent:
                response = self._dashboard(method, url.path, headers, body, url.query == "setup")
                if response is not None:
                    return response
        if method == "GET":
            return self._get(url.path, parse_qs(url.query))
        if method == "POST":
            return self._post(url.path, headers, body)
        return fail(404, "not found")

    def _dashboard(self, method, path, headers, body, setup):
        destination = "/setup" if setup else "/"
        if method == "GET" and path in ("/style.css", "/icon.svg"):
            return None
        session = next((v for item in headers.get("cookie", "").split(";")
                        for k, _, v in [item.strip().partition("=")] if k == "__Host-muster"), "")
        saved = account.current(self.store)
        with self.session_lock:
            expiry, identity = self.sessions.get(session, (0, None))
            valid = expiry > monotonic() and identity == saved
        creating = self.first_run and saved is None
        if path == "/account" and (creating or valid):
            return self._account(method, headers, body, saved, creating, setup)
        if creating:
            if method == "GET" and path in ("/", "/login", "/settings", "/setup"):
                return redirect("/account?setup" if setup or path == "/setup" else "/account")
            return fail(401, "Create the administrator account first.")
        if path == "/account":
            return redirect("/login") if method == "GET" else fail(401, "Sign in first.")
        if method == "GET" and path == "/login":
            return redirect(destination) if valid else self._login_page(setup=setup)
        if method == "POST" and path in ("/login", "/logout"):
            if headers.get("origin") not in self.origins:
                return fail(403, "wrong origin")
            if path == "/logout":
                with self.session_lock:
                    self.sessions.pop(session, None)
                return redirect("/login", COOKIE + "; Max-Age=0")
            if headers.get("content-type", "").split(";")[0] != "application/x-www-form-urlencoded":
                return fail(415, "expected form data")
            status = self.login_limit.check(lambda: self._credentials(body, saved))
            if status:
                return self._login_page(status, setup)
            token = secrets.token_hex(32)
            with self.session_lock:
                self.sessions.pop(session, None)
                now = monotonic()
                while self.sessions:
                    oldest = next(iter(self.sessions))
                    if self.sessions[oldest][0] > now and len(self.sessions) < 64:
                        break
                    del self.sessions[oldest]
                self.sessions[token] = (now + SESSION_SECONDS, saved)
            return redirect(destination, COOKIE + token + "; Max-Age=%d" % SESSION_SECONDS)
        if not valid:
            if method == "GET" and path == "/setup":
                return redirect("/login?setup")
            if method == "GET" and path in ("/", "/settings"):
                return redirect("/login")
            return fail(401, "admin login required")
        return None

    def _credentials(self, body, saved):
        try:
            form = parse_qs(body.decode(), max_num_fields=2, errors="strict")
        except ValueError:
            return False
        password = form.get("password", [""])[0]
        return (account.verify(saved, self.admin_hash, password)
                and form.get("username") == [saved[0] if saved else "admin"])

    def _account(self, method, headers, body, saved, creating, setup):
        page = self._file(self.root / "web/account.html", "text/html; charset=utf-8")
        if page.status != 200:
            return page
        html = page.body.replace(b"USERNAME", saved[0].encode() if saved else b"admin")
        if creating:
            html = (html.replace(b"Change password", b"Create administrator account")
                    .replace(b"Current password", b"One-time setup code")
                    .replace(b"current-password", b"one-time-code")
                    .replace(b"Save changes", b"Create account")
                    .replace(b'<a href="/settings">Cancel</a>', b""))
        if setup:
            html = html.replace(b'action="/account"', b'action="/account?setup"')

        def show(status=200, message=""):
            return page._replace(status=status, body=html.replace(b"<!--error-->", message.encode()))

        if method == "GET":
            return show()
        if method != "POST" or headers.get("origin") not in self.origins:
            return fail(403, "wrong origin")
        if headers.get("content-type", "").split(";")[0] != "application/x-www-form-urlencoded":
            return fail(415, "expected form data")
        try:
            fields = dict(parse_qs(body.decode(), max_num_fields=4, errors="strict"))
            username, current, new, confirm = (fields[k][0] for k in ("username", "current", "new", "confirm"))
        except (ValueError, KeyError):
            return show(400, "Complete all four fields.")
        status = self.login_limit.check(lambda: account.verify(saved, self.admin_hash, current))
        if status == 429:
            return show(429, "Too many attempts. Try again in a minute.")
        if status:
            return show(401, "Incorrect setup code." if creating else "Incorrect current password.")
        if current == new:
            return show(400, "Choose a different password.")
        try:
            account.save(self.store, saved, username, new, confirm)
        except ValueError as error:
            return show(400, str(error))
        with self.session_lock:
            self.sessions.clear()
        return redirect("/login?setup" if setup else "/login", COOKIE + "; Max-Age=0")

    def _login_page(self, status=200, setup=False):
        page = self._file(self.root / "web/login.html", "text/html; charset=utf-8")
        if account.current(self.store):
            page = page._replace(body=page.body.replace(b'value="admin"', b"").replace(b" required autofocus", b" required"))
        if setup:
            page = page._replace(body=page.body.replace(b'action="/login"', b'action="/login?setup"')
                                 .replace(b"Sign in to your dashboard", b"Sign in to connect a device"))
        if status == 200 or page.status != 200:
            return page
        message = (b"Too many attempts. Try again in a minute." if status == 429
                   else b"Incorrect username or password.")
        return page._replace(status=status, body=page.body.replace(b"<!--error-->", message))

    def _get(self, path, query):
        if path in self.releases:
            after = query.get("after", ["0"])[0]
            if re.fullmatch(r"[0-9]{1,18}", after) and int(after) >= self.sequence:
                return Response(204, "application/json", b"")
            return Response(200, "application/json", self.releases[path])
        if path in PAGES:
            name, kind = PAGES[path]
            page = self._file(self.root / "web" / name, kind)
            if self.admin_hash and path == "/settings":
                page = page._replace(body=page.body.replace(b"<!--account-->",
                    b'<a class="button" href="/account">Change password</a>'))
            if self.admin_hash and path in ("/", "/settings", "/setup"):
                return page._replace(body=page.body.replace(b"<!--logout-->", (
                    b'<form method="post" action="/logout"><button>Sign out</button></form>')))
            return page
        if path == "/api/setup/commands":
            return reply({"commands": {k: v % (self.url, "setup") for k, v in COMMANDS.items()},
                          "signed": bool(self.sequence)})
        if path == "/api/devices":
            return reply({"now": self.store.clock(), "devices": self.store.devices(self.versions)})
        if path == "/api/settings":
            return reply({"version": self.release, "agent_versions": self.versions,
                          "signed_release": self.sequence,
                          "database_bytes": self.store.size(),
                          "updates_set_up": bool(self.repo and self._token), "devices": self.store.overview(self.versions)})
        if path in INSTALLERS:
            found = self._file(self.root / "agent" / INSTALLERS[path], "text/plain; charset=utf-8")
            return found._replace(body=found.body.replace(
                b"__MUSTER_URL__", self.url.encode()).replace(
                b"__MUSTER_AUTH__", b"password" if self.admin_hash and not self.owner else b"tailscale"))
        if path in DOWNLOADS:
            return Response(200, "application/gzip", self.bundles[DOWNLOADS[path]])
        match = DEVICE.match(path)
        if match and match.group(2) in READS:
            try:
                if match.group(2) == "timeline":
                    return reply(self.store.timeline(match.group(1)))
                read = self.store.history if match.group(2) == "history" else self.store.speed_history
                return reply(read(match.group(1), query.get("range", [""])[0]))
            except KeyError:
                return fail(404, "no such device")
            except ValueError:
                return fail(400, "unknown range")
        return fail(404, "not found")

    def _file(self, path, kind):
        try:
            return Response(200, kind, path.read_bytes())
        except FileNotFoundError:
            return fail(404, "not found")

    def _post(self, path, headers, body):
        match = DEVICE.match(path)
        if path in ("/api/codes", "/api/updates/check") or (match and match.group(2) not in READS):
            # Only the page itself may change things; browsers always say where a POST came from.
            if headers.get("origin") not in self.origins:
                return fail(403, "wrong origin")
            if path == "/api/updates/check":
                return reply(updates.check(self.release, self.repo, self._token, fetch=self._fetch))
            return self._new_code() if path == "/api/codes" else self._act(match.group(2), match.group(1))
        if path.startswith("/api/setup/"):
            return self._setup(path[len("/api/setup/"):], headers, body)
        if path not in ("/api/enrol", "/api/report"):
            return fail(404, "not found")
        if "origin" in headers:  # agents are not browsers
            return fail(403, "wrong origin")
        try:
            data = json.loads(body.decode())
        except (ValueError, RecursionError):
            return fail(400, "bad JSON")
        if not isinstance(data, dict):
            return fail(400, "not an object")
        if path == "/api/enrol":
            if self.admin_hash and self.enrol_limit.check() == 429:
                return fail(429, "too many enrollment attempts")
            return self._enrol(data)
        return self._report(headers, data)

    def _setup(self, action, headers, body):
        browser = action in ("review", "approve", "deny")
        if not browser and action not in ("start", "poll"):
            return fail(404, "not found")
        if (browser and headers.get("origin") not in self.origins) or (not browser and "origin" in headers):
            return fail(403, "wrong origin")
        try:
            data = json.loads(body.decode()) if len(body) <= 4096 else None
        except (ValueError, RecursionError):
            data = None
        if not isinstance(data, dict):
            return fail(400, "invalid setup request")
        if browser:
            code = data.get("code")
            if not isinstance(code, str):
                return fail(400, "missing setup code")
            status, result = self.pairing.browser(code, action, bool(self.sequence))
        elif action == "start":
            if self.pair_limit.check():
                return fail(429, "too many setup requests")
            status, result = self.pairing.start(data.get("device"))
        else:
            status, result = self.pairing.poll(data, self.store)
        return reply(result, status)

    def _new_code(self):
        code, expires = self.store.new_code()
        commands = {platform: command % (self.url, code) for platform, command in COMMANDS.items()}
        return reply({"code": code, "expires_at": expires, "commands": commands})

    def _act(self, action, device):
        try:
            getattr(self.store, "clear_history" if action == "clear" else action)(device)
        except KeyError:
            return fail(404, "no such device")
        except ValueError as e:
            return fail(400, str(e))
        return reply({"ok": True})

    def _enrol(self, data):
        if not isinstance(data.get("code"), str):
            return fail(403, "code refused")
        platform = data.get("platform", "mac")  # a Mac agent from before platforms sends none
        if not isinstance(platform, str) or platform not in PLATFORMS:  # checked first, so that the code stays usable
            return fail(400, "unknown platform")
        try:
            device, token = self.store.enrol(data["code"], data.get("name"), data.get("token"),
                                             None if platform == "linux" else data.get("serial"), platform)
        except BadCode:
            return fail(403, "code refused")
        return reply({"device_id": device, "token": token})

    def _report(self, headers, data):
        kind, _, token = headers.get("authorization", "").partition(" ")
        try:
            if kind != "Bearer":
                raise UnknownToken()
            device = self.store.device_for_token(token)
            want = self.store.ingest(device, data)
            if "fast" in data:
                self.pairing.reported(device, data, self.versions)
        except UnknownToken:
            return fail(401, "unknown device")
        except Removed:
            return fail(410, "removed")
        except BadReport as e:
            return fail(400, str(e))
        return reply({"ok": True, "want": want})
