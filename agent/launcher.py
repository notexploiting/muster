"""Stable bootstrap installed with the agent. Never replace the installed program in place."""
import argparse
import base64
import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit

BASE = Path(__file__).resolve().parent
PLATFORM = {"win32": "windows", "linux": "linux", "darwin": "mac"}[sys.platform]
LIMIT = 1000000
CHECK_INTERVAL = 3600
TRIAL_TIMEOUT = 180
TRIAL_LIMIT = 2


def verify(certificate, data, signature):
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root / "cert.der").write_bytes(certificate)
        (root / "signature").write_bytes(signature)
        (root / "payload").write_bytes(data)
        if sys.platform == "win32":
            from agent.windows import POWERSHELL, NO_WINDOW, environment
            result = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
                                     "Bypass", "-File", str(BASE / "windows" / "verify.ps1"), folder],
                                    creationflags=NO_WINDOW, env=environment(), capture_output=True,
                                    timeout=30, check=True)
            if result.stdout.strip() != b"verified":
                raise ValueError("Signature verification failed")
        else:
            def openssl(*args):
                return subprocess.run(["/usr/bin/openssl", *args], cwd=folder, capture_output=True,
                                      timeout=15, check=True).stdout
            public = openssl("x509", "-inform", "DER", "-in", "cert.der", "-pubkey", "-noout")
            (root / "public").write_bytes(public)
            openssl("dgst", "-sha256", "-verify", "public", "-signature", "signature", "payload")


def authenticate(envelope, pin, platform=PLATFORM):
    data = base64.b64decode(envelope["payload"], validate=True)
    verify(base64.b64decode(pin["certificate"], validate=True), data,
           base64.b64decode(envelope["signature"], validate=True))
    package = json.loads(data)
    if (package["format"] != 1 or package["platform"] != platform or
            type(package["sequence"]) is not int or package["sequence"] <= pin["sequence"]):
        raise ValueError("Incompatible release")
    files = package["files"]
    if "main.py" not in files or files["VERSION"].strip() != package["version"]:
        raise ValueError("Incomplete release")
    for name, text in files.items():
        if not re.fullmatch(r"(?:(?:windows|linux)/)?[A-Za-z0-9_]+(?:\.(?:py|ps1|sh|c))?", name) or not isinstance(text, str):
            raise ValueError("Invalid agent file")
    return package


def download(url, highest=0):
    origin = urlsplit(url)
    if origin.scheme != "https" or not origin.hostname or origin.username:
        raise ValueError("Updates require HTTPS")
    conn = http.client.HTTPSConnection(origin.hostname, origin.port, timeout=20)
    try:
        conn.request("GET", "/updates/" + PLATFORM + ".json?after=%d" % highest)
        response = conn.getresponse()
        if response.status in (204, 404):
            return None
        if response.status != 200:
            raise ValueError("Update request refused")
        raw = response.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError("Update too large")
        return json.loads(raw)
    finally:
        conn.close()


class Updates:
    def __init__(self, home, pin):
        self.home, self.pin = home, pin
        self.path = home / "agent-updates.json"
        self.state = {"highest": pin["sequence"], "active": None}
        if self.path.exists():
            stored = json.loads(self.path.read_text())
            if stored["highest"] > pin["sequence"]:
                self.state = stored
        self.trial = None
        self.started = time.monotonic()
        self.next_check = 0
        self.ready = threading.Event()
        self.worker = None
        self.failed = False

    def status(self):
        if self.trial:
            return "Testing"
        if self.ready.is_set():
            return "Restarting"
        if self.failed:
            return "Check failed"
        if self.state.get("rollback"):
            return "Rolled back"
        return "Automatic"

    def save(self, **changes):
        state = dict(self.state, **changes)
        f = tempfile.NamedTemporaryFile(dir=self.home, delete=False, mode="w")
        try:
            with f:
                json.dump(state, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(f.name, self.path)
        finally:
            Path(f.name).unlink(missing_ok=True)
        self.state = state

    def stage(self, envelope):
        package = authenticate(envelope, self.pin)
        if package["sequence"] <= self.state["highest"]:
            return False
        self.save(highest=package["sequence"], pending=envelope, tries=0)
        return True

    def select(self):
        pending = self.state.get("pending")
        if pending:
            # Count the try before running any new code. A reboot or logout can interrupt a good
            # release, so it gets a second try. After that, the last good version boots.
            tries = self.state.get("tries", 0) + 1
            if tries < TRIAL_LIMIT:
                self.save(tries=tries)
            else:
                self.save(pending=None, rollback=True)
            try:
                package = authenticate(pending, self.pin)
            except Exception:
                self.save(pending=None, rollback=True)
                raise
            self.trial = pending
            return package
        if self.state["active"]:
            return authenticate(self.state["active"], self.pin)
        return None

    def check(self, url):
        try:
            envelope = download(url, self.state["highest"])
            self.failed = False
            if envelope and self.stage(envelope):
                self.ready.set()
        except Exception as error:
            self.failed = True
            print("Update skipped:", type(error).__name__, flush=True)

    def reported(self, url):
        now = time.monotonic()
        if self.trial:
            if now - self.started >= 30:
                self.save(active=self.trial, pending=None, rollback=False)
                self.trial = None
                self.watchdog.cancel()
                print("Agent update confirmed", flush=True)
            return False
        if self.ready.is_set():
            return True
        if now >= self.next_check and not (self.worker and self.worker.is_alive()):
            self.next_check = now + CHECK_INTERVAL
            self.worker = threading.Thread(target=self.check, args=(url,), daemon=True)
            self.worker.start()
        return False


def run():
    import agent
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", required=True)
    home = Path(parser.parse_args().home)
    if (home / "removed").exists():
        return 0
    pin = BASE / "update-pin.json"
    updates = None
    with tempfile.TemporaryDirectory() as folder:
        if pin.exists() and not (home / "pause-updates").exists():
            try:
                updates = Updates(home, json.loads(pin.read_text()))
                package = updates.select()
                if package:
                    target = Path(folder) / "agent"
                    for name, text in package["files"].items():
                        path = target / name
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes(text.encode())
                    if updates.trial:
                        updates.watchdog = threading.Timer(TRIAL_TIMEOUT, os._exit, args=(1,))
                        updates.watchdog.daemon = True
                        updates.watchdog.start()
                    # Verification on Windows imports the installed platform module.
                    sys.modules.pop("agent.windows", None)
                    agent.__path__ = [str(target)]
            except Exception as error:
                print("Using installed agent:", type(error).__name__, flush=True)
                updates = None
        from agent import main
        return main.main(updates=updates)
