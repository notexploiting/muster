"""Check all signed agent packages against the release certificate before publishing."""
import base64
import hashlib
import json
from pathlib import Path

from agent.launcher import authenticate
from hub.bundle import PLATFORMS, releases


def verify_release(root):
    packages, pin = releases(root)
    if not pin:
        raise ValueError("This release has no signed agents.")
    fingerprint = hashlib.sha256(base64.b64decode(pin["certificate"], validate=True)).hexdigest()
    if fingerprint != (root / "tools" / "release-cert.sha256").read_text().strip():
        raise ValueError("The signing certificate differs from the project's pinned certificate.")
    for platform in PLATFORMS:
        envelope = json.loads(packages[f"/updates/{platform}.json"])
        package = authenticate(envelope, dict(pin, sequence=0), platform)
        if package["sequence"] != pin["sequence"]:
            raise ValueError("Release number mismatch.")


if __name__ == "__main__":
    verify_release(Path(__file__).resolve().parents[1])
    print("Verified the Mac, Windows and Linux agent releases.")
