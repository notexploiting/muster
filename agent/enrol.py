"""Connect through browser approval or a legacy one-time enrollment code."""
import argparse, json, os, re, socket, subprocess, sys, time
from pathlib import Path

from agent import transport


def computer_name():
    try:
        return subprocess.run(["/usr/sbin/scutil", "--get", "ComputerName"], capture_output=True,
                              text=True, check=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return socket.gethostname()


def serial_number(run=subprocess.run):
    """This Mac's serial number, so that the dashboard recognises it if it comes back.
    Only that one line is kept; ioreg's other identifiers are never sent."""
    try:
        out = run(["/usr/sbin/ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], capture_output=True,
                  text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    found = re.search(r'"IOPlatformSerialNumber" = "([^"]+)"', out or "")
    return found.group(1) if found else None


def open_setup(address):
    # Headless installs can use the printed address from another browser.
    try:
        if sys.platform == "win32":
            os.startfile(address)
        elif sys.platform == "darwin":
            subprocess.Popen(["/usr/bin/open", address])
        elif os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
            subprocess.Popen(["/usr/bin/xdg-open", address], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


def pair(url, device, post):
    status, request = post(url + "/api/setup/start", {"device": device})
    if status != 200:
        return status, request
    address = url + "/setup"
    code = request["code"]
    deadline = time.monotonic() + min(600, request["expires_in"])
    print("Open %s and sign in. Enter this code within 10 minutes: %s-%s" %
          (address, code[:4], code[4:]), flush=True)
    open_setup(address)
    poll = {"code": code, "secret": request["secret"], "device": device}
    while time.monotonic() < deadline:
        time.sleep(3)
        status, reply = post(url + "/api/setup/poll", poll)
        if status != 202:
            return status, reply
    raise SystemExit("Setup expired. Run the same command again.")


def enrol(url, code, home, name, serial=None, post=transport.post, platform=None):
    url, home = url.rstrip("/"), Path(home)
    path = home / "config.json"
    body = {"code": code, "name": name}
    if platform:
        body["platform"] = platform
    if serial:
        body["serial"] = serial  # sent once, never written to this Mac's files
    try:
        existing = json.loads(path.read_text())
        if existing["url"] != url:
            raise SystemExit("This agent belongs to another server. Check the address before reinstalling.")
        body["token"] = existing["token"]
    except FileNotFoundError:
        pass
    except (OSError, ValueError, KeyError, TypeError):
        raise SystemExit("Could not read the existing installation. Check its configuration first.")
    try:
        if code == "setup":
            del body["code"]
            status, reply = pair(url, body, post)
        else:
            status, reply = post(url + "/api/enrol", body)
    except OSError as e:
        raise SystemExit("Could not reach the dashboard at %s (%s). Check the server address and network connection." % (url, e))
    if status == 429:
        raise SystemExit("Too many enrollment attempts. Wait one minute and try again.")
    if status != 200 and code == "setup":
        raise SystemExit("Setup was refused or expired. Check the server and run the command again.")
    if status != 200:
        raise SystemExit("The dashboard refused that code (%d). Codes work once and last 10 minutes: "
                         "run the command from Add a device again." % status)
    config = {"url": url, "device_id": reply["device_id"], "token": reply["token"]}
    home.mkdir(parents=True, exist_ok=True)
    temp = home / "config.json.new"
    if temp.exists():
        temp.unlink()
    with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        json.dump(config, f)
    os.replace(temp, path)
    return config


def main(argv=None):
    parser = argparse.ArgumentParser(prog="agent.enrol")
    parser.add_argument("url")
    parser.add_argument("code")
    parser.add_argument("--home", required=True)
    args = parser.parse_args(argv)
    if sys.platform == "win32":
        from agent.windows import host
        platform, serial = "windows", host.serial_number()
    elif sys.platform == "linux":
        platform, serial = "linux", None
    else:
        platform, serial = "mac", serial_number()
    name = socket.gethostname() if platform == "linux" else computer_name()
    enrol(args.url, args.code, args.home, name, serial, platform=platform)
    return 0


if __name__ == "__main__":
    sys.exit(main())
