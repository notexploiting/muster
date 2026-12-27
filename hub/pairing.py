"""Short-lived installer requests. Only a signed-in browser can approve a device."""
from dataclasses import dataclass
import hashlib
import json
import secrets
from threading import Lock
from time import monotonic

from hub.storage import ALPHABET, CODE_TTL, PLATFORMS


@dataclass
class Request:
    name: str
    platform: str
    proof: bytes
    expires: float
    state: str = "review"
    device: str = ""
    update: str = ""


def proof(secret, device):
    # Bind the full enrollment to the installer without storing its existing token.
    return hashlib.sha256(json.dumps([secret, device], sort_keys=True).encode()).digest()


class Pairing:
    def __init__(self):
        self.pending = {}
        self.lock = Lock()

    def start(self, device):
        platform = device.get("platform") if isinstance(device, dict) else None
        if not isinstance(platform, str) or platform not in PLATFORMS:
            return 400, {"error": "invalid platform"}
        name = device.get("name")
        if not isinstance(name, str) or not name.strip() or not name.isprintable() or len(name) > 255:
            return 400, {"error": "invalid device name"}
        if any(not isinstance(value, str) for value in device.values()):
            return 400, {"error": "invalid device details"}
        with self.lock:
            now = monotonic()
            self.pending = {k: v for k, v in self.pending.items() if v.expires > now}
            if len(self.pending) >= 128:
                return 429, {"error": "too many pending devices"}
            while True:
                code = "".join(secrets.choice(ALPHABET) for _ in range(8))
                if code not in self.pending:
                    break
            secret = secrets.token_urlsafe(32)
            self.pending[code] = Request(name, platform, proof(secret, device), now + CODE_TTL)
            return 200, {"code": code, "secret": secret, "expires_in": CODE_TTL}

    def browser(self, code, action, signed):
        with self.lock:
            req = self.pending.get(code)
            if not req or req.expires <= monotonic():
                return 404, {"error": "Check the setup code or restart the installer."}
            if action in ("approve", "deny"):
                if req.state != "review":
                    return 409, {"error": "This request has already been handled."}
                req.state = "approved" if action == "approve" else "denied"
            result = dict(name=req.name, platform=req.platform, state=req.state, signed=signed)
            if req.update:
                result["update"] = req.update
            return 200, result

    def poll(self, data, store):
        code, secret, device = data.get("code"), data.get("secret"), data.get("device")
        if not isinstance(secret, str) or not isinstance(device, dict) or any(
                not isinstance(value, str) for value in device.values()):
            return 403, {"error": "request unavailable"}
        with self.lock:
            req = self.pending.get(code) if isinstance(code, str) else None
            if (not req or req.expires <= monotonic() or req.state not in ("approved", "review")
                    or not secrets.compare_digest(req.proof, proof(secret, device))):
                return 403, {"error": "request unavailable"}
            if req.state == "review":
                return 202, {}
            # Consume once, through the same identity and history rules as older installers.
            platform = req.platform
            device_id, token = store.enrol(store.new_code()[0], req.name, device.get("token"),
                                            None if platform == "linux" else device.get("serial"), platform)
            req.device, req.state = device_id, "enrolled"
            return 200, {"device_id": device_id, "token": token}

    def reported(self, device, report, versions):
        with self.lock:
            for req in self.pending.values():
                if (req.state == "enrolled" and req.device == device
                        and report.get("agent_version") == versions[req.platform]):
                    req.state = "connected"
                    mode = report["fast"].get("agent_update")
                    req.update = mode if isinstance(mode, str) and mode else "Manual"
