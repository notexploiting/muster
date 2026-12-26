"""One local setup session. No endpoint accepts shell commands or server credentials."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import secrets
import time
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
ASSETS = {"/": ("tools/setup.html", "text/html"),
          "/setup.js": ("tools/setup.js", "text/javascript"),
          "/setup.css": ("tools/setup.css", "text/css"),
          "/style.css": ("web/style.css", "text/css"),
          "/icon.svg": ("web/icon.svg", "image/svg+xml")}


class Wizard(HTTPServer):
    def __init__(self, folder, settings, save):
        super().__init__(("127.0.0.1", 0), Handler)
        self.timeout = 1
        self.folder, self.settings, self.save = folder, settings, save
        self.origin = "http://127.0.0.1:%d" % self.server_port
        self.secret = secrets.token_urlsafe(32)
        self.pending = None
        self.done = False


class Handler(BaseHTTPRequestHandler):
    timeout = 5

    def log_message(self, *args):
        pass

    def reply(self, status, data, kind="application/json"):
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; form-action 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if "http://" + self.headers.get("Host", "") != self.server.origin:
            return self.reply(403, "Invalid host.")
        if self.path not in ASSETS:
            return self.reply(404, "Not found.")
        name, kind = ASSETS[self.path]
        self.reply(200, (ROOT / name).read_bytes(), kind)

    def do_POST(self):
        s = self.server
        if (s.done or "http://" + self.headers.get("Host", "") != s.origin
                or self.headers.get("Origin") != s.origin
                or not secrets.compare_digest(self.headers.get("X-Muster-Setup", "").encode(), s.secret.encode())):
            return self.reply(403, "Open the setup link from your terminal.")
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 4096 or "Transfer-Encoding" in self.headers:
                raise ValueError()
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError()
        except (ValueError, RecursionError):
            return self.reply(400, "Invalid setup request.")
        if self.path == "/review":
            try:
                values, password = s.settings(lambda name, prompt: data.get(name))
            except ValueError as error:
                return self.reply(400, str(error))
            ticket = secrets.token_urlsafe(24)
            s.pending = (ticket, values)
            return self.reply(200, {"ticket": ticket, "password": password, "url": values["MUSTER_URL"]})
        if self.path != "/save":
            return self.reply(404, "Not found.")
        if not s.pending or data.get("ticket") != s.pending[0]:
            return self.reply(409, "Review your settings again before saving.")
        try:
            s.save(s.folder, s.pending[1])
        except FileExistsError:
            return self.reply(409, "An existing .env was found. Nothing was replaced.")
        except OSError:
            return self.reply(500, "Could not write .env. Check the project folder permissions.")
        s.done, s.pending = True, None
        self.reply(200, "Saved")


def run(folder, settings, save):
    with Wizard(folder, settings, save) as server:
        link = server.origin + "/#" + server.secret
        print("Open this private setup link on this computer within 15 minutes:", link, flush=True)
        webbrowser.open(link)
        deadline = time.monotonic() + 900
        while not server.done and time.monotonic() < deadline:
            server.handle_request()
        if not server.done:
            raise SystemExit("Setup expired. Run setup again.")
        print("Saved .env. Follow the installation steps in your browser.")
