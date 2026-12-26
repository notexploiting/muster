"""Sign a tested version tag with credentials from the release environment."""
import os
from pathlib import Path
import re
import tempfile

from tools.sign_agents import sign
from tools.verify_release import verify_release


def sequence(version, tag):
    # Fixed-width components keep the update order independent of workflow retries.
    part = r"(0|[1-9][0-9]{0,4})"
    match = re.fullmatch(r"\.".join([part] * 3), version)
    if not match or tag != "v" + version:
        raise ValueError("Use a matching vMAJOR.MINOR.PATCH tag with components below 100000.")
    major, minor, patch = map(int, match.groups())
    return (major * 100000 + minor) * 100000 + patch + 2


def run(root):
    number = sequence((root / "VERSION").read_text().strip(), os.environ["GITHUB_REF_NAME"])
    if not (root / "tools/release-cert.sha256").is_file():
        raise ValueError("Missing release certificate fingerprint.")
    key = os.environ.pop("MUSTER_SIGNING_KEY", "")
    password = os.environ.pop("MUSTER_SIGNING_PASSPHRASE", "")
    if not key or not password:
        raise ValueError("Configure the release environment signing secrets.")
    with tempfile.TemporaryDirectory() as folder:
        private = Path(folder) / "key.pem"
        phrase = Path(folder) / "passphrase"
        private.write_text(key.rstrip() + "\n")
        phrase.write_text(password)
        sign(root, number, private, root / "tools/release-cert.crt", phrase)
    verify_release(root)


if __name__ == "__main__":
    run(Path(__file__).resolve().parents[1])
