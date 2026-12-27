"""Prepare a new installation locally. Use --web for the browser setup assistant."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import secrets
from urllib.parse import urlsplit


def settings(ask):
    """Both setup interfaces validate the same fields before generating credentials."""
    def field(name, prompt, pattern):
        value = ask(name, prompt)
        if not isinstance(value, str) or not re.fullmatch(pattern, value.strip()):
            raise ValueError("Check " + prompt.rstrip("? ").lower() + ".")
        return value.strip()

    mode = field("mode", "Connection (tailscale/private)? ", "tailscale|private")
    url = field("url", "Dashboard HTTPS URL? ", r"https://[a-zA-Z0-9.-]+(?::[1-9][0-9]{0,4})?/?").rstrip("/").lower()
    try:
        origin = urlsplit(url)
        port = origin.port
    except ValueError:
        raise ValueError("Use a valid HTTPS port.")
    if not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
               for label in origin.hostname.split(".")):
        raise ValueError("Check the server hostname.")
    if mode == "tailscale" and (port != 8443 or not origin.hostname.endswith(".ts.net")):
        raise ValueError("Use the server's Tailscale HTTPS name with port 8443.")
    values = {"MUSTER_URL": url}
    password = None
    if mode == "tailscale":
        values["MUSTER_OWNER"] = field("owner", "Tailscale login? ", r"[a-zA-Z0-9_.+@-]+")
        values["MUSTER_IMAGE"] = field("image", "Image including tag or muster:local for a source build? ", r"muster:local|ghcr\.io/[a-z0-9._-]+/(?:[a-z0-9._-]+/)?[a-z0-9._-]+:[A-Za-z0-9._-]+")
        values["MUSTER_PROXY_KEY"] = secrets.token_hex(32)
    else:
        password = secrets.token_hex(32)
        values["MUSTER_SETUP_HASH"] = hashlib.sha256(password.encode()).hexdigest()
    monitor = field("monitor", "Monitor this server (yes/no)? ", "yes|no")
    values["MUSTER_NAS"] = "1" if monitor == "yes" else "0"
    if monitor == "yes":
        values["MUSTER_NAS_NAME"] = field("name", "Server display name? ", r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,62}")
        values["MUSTER_SPEEDTEST_HOURS"] = field("hours", "Hours between internet speed tests (0 disables)? ", r"[0-9]{1,4}")
    return values, password


def save(folder, values):
    with os.fdopen(os.open(folder / ".env", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        for key, value in values.items():
            f.write(f"{key}={value}\n")


def configure(folder, browser=False):
    if os.path.lexists(folder / ".env"):
        raise SystemExit("Existing .env found. Keep it and follow the upgrade guide.")
    if browser:
        from tools.setup_web import run
        return run(folder, settings, save)
    try:
        values, password = settings(lambda name, prompt: input(prompt))
        save(folder, values)
    except (ValueError, FileExistsError) as error:
        raise SystemExit(str(error))
    if password:
        print("Save this one-time setup code. Enter it when you create your administrator account.")
        print(password)
        print("Next, run sudo docker compose -p muster-private -f compose.private.yaml up -d --build")
    else:
        print("Next, run sh install-server.sh --new from this computer as described in the README.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--web", action="store_true", help="open the local browser wizard")
    configure(Path(__file__).resolve().parent, parser.parse_args().web)
