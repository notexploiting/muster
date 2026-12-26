"""Run with python3 -m tools.sign_agents SEQUENCE KEY CERTIFICATE on the signing computer."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

from hub.bundle import PLATFORMS, payload


def sign(root, sequence, key, certificate, passphrase_file=None):
    destination = root / "hub" / "agent-release.json"
    if sequence < 1 or (destination.exists() and sequence <= json.loads(destination.read_text())["sequence"]):
        raise ValueError("Choose a new, increasing release number.")
    if root.resolve() in key.resolve().parents:
        raise ValueError("Keep the private key outside the project.")
    cert = subprocess.check_output(["openssl", "x509", "-in", certificate, "-outform", "DER"])
    fingerprint = hashlib.sha256(cert).hexdigest()
    pin = root / "tools" / "release-cert.sha256"
    if pin.exists() and pin.read_text().strip() != fingerprint:
        raise ValueError("Use the original signing certificate. Existing agents pin it.")
    public = subprocess.check_output(["openssl", "x509", "-in", certificate, "-pubkey", "-noout"])
    release = {"sequence": sequence, "certificate": base64.b64encode(cert).decode()}
    with tempfile.TemporaryDirectory() as temp:
        pub, sig = Path(temp) / "public", Path(temp) / "signature"
        pub.write_bytes(public)
        subprocess.run(["openssl", "rsa", "-pubin", "-in", pub, "-noout"], check=True)
        for platform in PLATFORMS:
            data = payload(root / "agent", platform, sequence)
            if len(data) > 700000:
                raise ValueError("Agent exceeds the automatic update size limit.")
            options = ["-passin", "file:" + str(passphrase_file)] if passphrase_file else []
            subprocess.run(["openssl", "dgst", "-sha256", *options, "-sign", key, "-out", sig],
                           input=data, check=True)
            subprocess.run(["openssl", "dgst", "-sha256", "-verify", pub, "-signature", sig],
                           input=data, check=True, stdout=subprocess.DEVNULL)
            release[platform] = {"sha256": hashlib.sha256(data).hexdigest(),
                                 "signature": base64.b64encode(sig.read_bytes()).decode()}
    if not pin.exists():
        pin.parent.mkdir(exist_ok=True)
        with pin.open("x") as output:
            output.write(fingerprint + "\n")
    destination.write_text(json.dumps(release, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sequence", type=int)
    parser.add_argument("key", type=Path)
    parser.add_argument("certificate", type=Path)
    args = parser.parse_args()
    sign(Path(__file__).resolve().parents[1], args.sequence, args.key, args.certificate)
