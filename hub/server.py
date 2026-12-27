"""Run the hub: `python3 -m hub.server` (add --dev to try it on one computer)."""
import os, re, sys, threading, time, traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from agent.speed import POLL
from hub.app import LIMIT, LOCAL, App, fail
from hub.nas import NasCollector
from hub.speedtest import make_tester
from hub.storage import Store

ROOT = Path(__file__).resolve().parent.parent


class Handler(BaseHTTPRequestHandler):
    timeout = 30
    app = None

    def do_GET(self):
        self._answer("GET")

    def do_POST(self):
        self._answer("POST")

    def _answer(self, method):
        try:
            self._send(self._respond(method))
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            traceback.print_exc()
            self._send(fail(500, "hub error"))

    def _respond(self, method):
        # In development there is no login, so refuse other Host names (DNS rebinding).
        if self.app.dev and urlsplit("//" + self.headers.get("Host", "")).hostname not in LOCAL:
            return fail(403, "not allowed")
        if "Transfer-Encoding" in self.headers:
            return fail(411, "length required")
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            return fail(400, "bad length")
        if not 0 <= length <= LIMIT:
            return fail(413, "too large")
        body = self.rfile.read(length)
        return self.app.handle(method, self.path, dict(self.headers.items()), body)

    def _send(self, response):
        self.send_response(response.status)
        if response.location:
            self.send_header("Location", response.location)
        if response.cookie:
            self.send_header("Set-Cookie", response.cookie)
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Type", response.content_type)
        self.send_header("Content-Length", str(len(response.body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(response.body)

    def log_message(self, *args):
        pass


def nas_loop(store, collector, sleep=time.sleep, speed=None):
    """Record the NAS's own readings. A failure is logged once and never stops the hub."""
    failing = False
    while True:
        try:
            report = collector.report()
            section = speed and speed.section()
            if section:
                report["speed"] = section
            store.ingest("nas", report)
            failing = False
        except Exception as e:
            if not failing:
                print("NAS reading failed:", type(e).__name__, e, flush=True)
            failing = True
        sleep(5)


def speed_loop(tester, sleep=time.sleep):
    """Its own thread: a test takes a while and must not delay the readings."""
    while True:
        tester.step()
        sleep(POLL)


def create(argv):
    dev = "--dev" in argv
    url, owner = os.environ.get("MUSTER_URL"), os.environ.get("MUSTER_OWNER")
    mode = os.environ.get("MUSTER_AUTH", "tailscale")
    admin_hash = key = None
    setup_hash = None
    if dev:
        owner = None
    elif not url or not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::[0-9]{1,5})?/?", url):
        raise SystemExit("Set MUSTER_URL to an HTTPS hostname with an optional port.")
    elif mode == "password":
        owner = None
        setup_hash = os.environ.get("MUSTER_SETUP_HASH") or None
        admin_hash = os.environ.get("MUSTER_ADMIN_HASH") or None
        if bool(setup_hash) == bool(admin_hash) or not re.fullmatch(r"[0-9a-f]{64}", setup_hash or admin_hash):
            raise SystemExit("Configure exactly one setup code or existing administrator hash.")
    elif mode == "tailscale" and owner:
        key = os.environ.get("MUSTER_PROXY_KEY", "")
        admin_hash = os.environ.get("MUSTER_ADMIN_HASH") or None
        if admin_hash and not re.fullmatch(r"[0-9a-f]{64}", admin_hash):
            raise SystemExit("Invalid MUSTER_ADMIN_HASH.")
    else:
        raise SystemExit("Set MUSTER_OWNER for Tailscale or choose MUSTER_AUTH=password.")
    if not dev:
        try:
            port = urlsplit(url).port
        except ValueError:
            raise SystemExit("Invalid MUSTER_URL port.")
        if port == 0:
            raise SystemExit("Invalid MUSTER_URL port.")
        url = url.lower().rstrip("/")
        if port == 443:
            url = url.rsplit(":", 1)[0]
    if key is not None and not re.fullmatch(r"[A-Za-z0-9_-]{32,}", key):
        raise SystemExit("Set MUSTER_PROXY_KEY to at least 32 letters and digits (see README).")
    data = Path(os.environ.get("MUSTER_DATA") or ("data" if dev else "/data"))
    data.mkdir(parents=True, exist_ok=True)
    address = ("127.0.0.1" if dev else "0.0.0.0", int(os.environ.get("MUSTER_PORT", 8787)))
    httpd = ThreadingHTTPServer(address, Handler)
    url = url or "http://127.0.0.1:%d" % httpd.server_address[1]
    store = Store(str(data / "muster.db"))
    app = App(store, ROOT, url, owner, admin_hash=admin_hash or setup_hash, first_run=bool(setup_hash),
              repo=os.environ.get("MUSTER_GITHUB_REPO"), token=os.environ.get("MUSTER_GITHUB_TOKEN"), key=key)
    httpd.RequestHandlerClass = type("Handler", (Handler,), {"app": app})
    httpd.app = app
    # In development this computer is not the NAS, so its readings are off unless asked for.
    httpd.nas = httpd.speed = None
    if os.environ.get("MUSTER_NAS", "0" if dev else "1") == "1":
        httpd.nas = NasCollector(volume=str(data))
        store.ensure_nas(os.environ.get("MUSTER_NAS_NAME") or "Server", httpd.nas.serial())
        httpd.speed = make_tester(data, os.environ)
    return httpd


def main(argv=None):
    httpd = create(sys.argv[1:] if argv is None else argv)
    if httpd.nas:
        threading.Thread(target=nas_loop, args=(httpd.app.store, httpd.nas),
                         kwargs={"speed": httpd.speed}, daemon=True).start()
    if httpd.speed:
        threading.Thread(target=speed_loop, args=(httpd.speed,), daemon=True).start()
    print("Muster hub on port %d for %s" % (httpd.server_address[1], httpd.app.url), flush=True)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
