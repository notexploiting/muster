"""The files a device downloads to install or update its agent: shared files plus its platform's."""
import base64, gzip, hashlib, io, json, tarfile
from pathlib import Path

PLATFORMS = {"mac": "Mac", "windows": "PC", "linux": "Linux"}
SUFFIXES = (".py", ".c", ".sh", ".ps1")
MAC_ONLY = ("readers.py", "temps.c", "install.sh", "uninstall.sh")  # OS-specific folders are isolated below.


def _belongs(name, platform):
    if "/" in name:
        return name.startswith(platform + "/")
    return platform == "mac" or name not in MAC_ONLY


def contents(agent_dir, platform):
    agent_dir = Path(agent_dir)
    found = ((p.relative_to(agent_dir).as_posix(), p) for p in agent_dir.rglob("*")
             if p.is_file() and p.suffix in SUFFIXES)
    files = sorted((name, p.read_bytes()) for name, p in found if _belongs(name, platform))
    digest = hashlib.sha256()
    for name, content in files:
        digest.update(name.encode() + b"\0" + content + b"\0")
    version = digest.hexdigest()[:12]
    files.append(("VERSION", version.encode() + b"\n"))
    return files, version


def payload(agent_dir, platform, sequence):
    files, version = contents(agent_dir, platform)
    return json.dumps({"format": 1, "platform": platform, "sequence": sequence,
                       "version": version, "files": {name: data.decode("utf-8") for name, data in files}},
                      sort_keys=True, separators=(",", ":")).encode()


def releases(root):
    path = root / "hub" / "agent-release.json"
    if not path.exists():
        return {}, None
    info = json.loads(path.read_text())
    pin = {"certificate": info["certificate"], "sequence": info["sequence"]}
    updates = {}
    for platform in PLATFORMS:
        data = payload(root / "agent", platform, pin["sequence"])
        meta = info[platform]
        if hashlib.sha256(data).hexdigest() != meta["sha256"]:
            raise ValueError("Agent source differs from signed release. Re-sign or remove agent-release.json.")
        updates["/updates/" + platform + ".json"] = json.dumps({
            "payload": base64.b64encode(data).decode(), "signature": meta["signature"]}).encode()
    return updates, pin


def build(agent_dir, platform="mac", pin=None):
    """The installer pins a public certificate and a minimum release number."""
    files, version = contents(agent_dir, platform)
    if pin:
        files.append(("update-pin.json", json.dumps(pin).encode()))
    out = io.BytesIO()
    with gzip.GzipFile(fileobj=out, mode="wb", mtime=0) as zipped, \
            tarfile.open(fileobj=zipped, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name, content in files:
            info = tarfile.TarInfo("agent/" + name)
            info.size, info.mode = len(content), 0o755 if name.endswith(".sh") else 0o644
            tar.addfile(info, io.BytesIO(content))
    return out.getvalue(), version
