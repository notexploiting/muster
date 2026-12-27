# Muster

One page, hosted on your own server, showing the status of the server and of every Mac, Windows 11 PC and Linux device
added to it. Agents send readings to one HTTPS address. They need no inbound ports.
Choose **Tailscale** for sign-in through your own tailnet, or **a private HTTPS reverse proxy**
for a local network or another VPN. Keep both setups off the public internet.
Only Synology with Tailscale has been tested on a real server.

**Already running Muster?** Follow [Upgrade an existing hub](#upgrade-an-existing-hub)
before changing anything on your devices. The setup assistant is for new installations.

## Quick start for a new server

Start from a Git checkout of the project on your computer. You need Python 3.9
or newer, Git, SSH and a Unix shell. The server needs x86-64 or ARM64 Linux, Docker Compose with BuildKit,
and an SSH account with sudo access. Use a new folder whose parent already exists.
Choose your connection before starting.

- **Tailscale** requires Tailscale on the server and devices and HTTPS enabled for your
  tailnet. Use the server’s full HTTPS name with port 8443. See [Tailscale setup](#tailscale-setup).
- **Private reverse proxy** requires your own private HTTPS address and a trusted
  certificate. Follow the [proxy instructions](#private-https-reverse-proxy) below.

Run this on your computer in the Muster folder.

```bash
python3 configure.py --web
```

Open the private link from the terminal if the browser does not open. The wizard
listens on this computer only. The link expires in 15 minutes or when setup finishes.
Choose how devices connect and whether to monitor the server. For a private proxy,
save the one-time setup code before continuing. Review the settings and save
the local `.env`. If you prefer terminal prompts, use `python3 configure.py` instead.

For automatic agent updates with a source build, check out the release tag and
download its matching `agent-release.json` from GitHub Releases into `hub/` before
installing. The installer verifies the signatures and includes the manifest.
Without it, the server installs agents that require manual updates.

Run the command shown at the end of setup, replacing the SSH destination and folder.

```bash
sh install-server.sh --new you@your-server /opt/muster
```

The default build sends the committed application files and your local configuration
over SSH. It needs no GitHub account. Uncommitted source edits are excluded. The
installer refuses an existing directory, Compose project or Muster data volume for
the selected mode. If installation stops partway through, inspect the server folder
and Docker logs before retrying. Keep your local `.env` private.

For Tailscale, open the dashboard after installation. For a private proxy, configure
the HTTPS forwarding below first. Then [add a device](#add-a-device).

## Private HTTPS reverse proxy

Run the reverse proxy on the server host. Give the server a private DNS name and a certificate trusted by every device, including
the accounts running the agents. This setup builds from source and uses one administrator.
The hub allows 20 failed passwords and 20 enrollment attempts per minute across the
installation. If locked out, wait one minute. Device reports continue during a lockout.
Choose **Sign out** on the dashboard
or in Settings to end that browser session. Sessions expire after 12 hours or when the
hub restarts. HTTP Basic authentication is no longer accepted. Agents keep using
their existing device tokens.

If you used Quick start, skip to **Forward HTTPS** below. To set up manually with
Python 3.9 or newer on the server, copy the committed build files to a **new** server directory. Use a separate
Compose project for a trial alongside an existing installation and choose a free host port
in `compose.private.yaml` if 8787 is taken.

```bash
ssh -t you@your-server 'sudo mkdir /opt/muster && sudo chown "$(id -u):$(id -g)" /opt/muster'
git archive HEAD configure.py LICENSE Dockerfile .dockerignore compose.private.yaml VERSION hub agent web | ssh you@your-server 'cd /opt/muster && tar -xf -'
ssh you@your-server
```

On the server over SSH, run the setup assistant and choose `private`. Enter your
HTTPS address, such as `https://muster.example.com`. Save the one-time setup code in
a password manager. Setup creates an owner-only `.env` file and refuses to overwrite it.

```bash
cd /opt/muster
python3 configure.py
sudo docker compose -p muster-private -f compose.private.yaml up -d --build
```

**Forward HTTPS** from the entire site to the loopback port, preserving Authorization and Origin.
For example, with Caddy and a certificate already configured for the site, use this directive
inside the site block:

```caddyfile
reverse_proxy 127.0.0.1:8787
```

Open the HTTPS address. Enter your setup code, choose a username and enter your new
password twice. Use 15 to 256 characters. Select **Create account**, then sign in.
Once you have created the account, the code cannot be reused on this database.
The installer and agent downloads are
available to anyone on this network. Enrollment requires a single-use code and reports
require a device token. Skip to [Add a device](#add-a-device).
See [Update](#update) for source builds.

## Change or recover your password

Open **Settings ? Change password**. Enter the current password and your new password
twice. You can also change the username. Saving signs out every browser. Agents keep
their existing tokens and continue reporting.

On an existing password installation, sign in as `admin` with your original generated
password first. Keep the original configuration and data volume. After changing the
password, the database holds the username and Argon2id hash. Protect backups and
remember that restoring an older database also restores its login state.

If you lose the password or setup code, sign in to the server over SSH and run the
recovery command inside the running hub. For the private Compose installation, use

```bash
ssh -t you@your-server
cd /opt/muster
sudo docker compose -p muster-private -f compose.private.yaml exec muster python -m hub.account
```

For the standard Compose installation with password sign-in enabled, use
`sudo docker compose -p muster exec muster python -m hub.account` from the server
directory instead. The command shows the existing username and prompts privately
for a new password. If setup was never completed, it creates the account as `admin`.
No restart is needed.

## Optional dashboard password with Tailscale

Tailscale installations keep their existing owner check. To also require a dashboard
password, use a hub build and Compose file with sign-in support. Over SSH, run
`openssl rand -hex 32` and save the result in a password manager. Run the following
in Bash to calculate its hash without recording the password in shell history.

```bash
read -rsp 'Generated password: ' password
echo
printf '%s' "$password" | sha256sum
unset password
```

In the server's `.env`, set `MUSTER_ADMIN_HASH` to the first 64 characters of the
hash output. Keep the owner, proxy key and URL unchanged. Recreate the hub with
the same Compose project and volume. Verify that opening the dashboard in a private
window requires signing in as `admin`. An empty hash leaves Tailscale as the only
sign-in check. Agents still need Tailscale access.

## Tailscale setup

## What you need

- **A server** that stays on: Linux on an x86-64 or ARM64 processor, with Docker (including
  `docker compose`) and Tailscale. A Synology NAS with Container Manager and the Tailscale
  package works, and is the only server Muster has been run on. The ARM64 build has not been tested
  on physical hardware.
- **Tailscale** on every device that will use the dashboard, with HTTPS certificates turned on
  for your tailnet.
- **SSH** to the server, with an account that can use `sudo`.
- **A Git checkout or a published image.** Choose the default source build or supply an
  image you can pull. Existing installations can keep their current Compose file.
  Before replacing it, copy the old image address into `MUSTER_IMAGE` and keep the same
  project name and data volume.

## Turn on SSH

All server steps below are commands you run **on your own computer**, from the Muster folder.
They reach the server over Tailscale.

- **Synology:** turn on **Control Panel > Terminal & SNMP > Enable SSH service**, and sign in
  with an administrator account. Tailscale's own SSH feature does not run on Synology.
- **Other Linux servers:** use the SSH server you already have, or Tailscale SSH
  (`sudo tailscale set --ssh` on the server; your tailnet's access rules must allow it).

In every command, replace:

| Placeholder | With |
|---|---|
| `you@your-server` | Your account and the server's Tailscale name |
| `/opt/muster` | The folder for Muster on the server. On Synology, `/volume1/docker/muster` |
| `your-github-name` | The GitHub account that owns the image |

`ssh -t` lets `sudo` ask for your password.

### Keep SSH inside your tailnet

An ordinary SSH server also listens on your local network, and a forwarded port would put it on
the internet. Do not forward it from your router, use a strong password or SSH keys, and block
it in the server's firewall for everything but Tailscale.

On **Synology**, in **Control Panel > Security > Firewall**, turn the firewall on and put these
two rules at the top of the list, in this order:

| Port | Source | Action |
|---|---|---|
| TCP 22 | Subnet `100.64.0.0/10` (mask `255.192.0.0`), Tailscale's range | Allow |
| TCP 22 | All | Deny |

Set the rules **before** turning SSH on. If DSM then offers to unblock port 22, choose
**Cancel**: accepting opens it again. On other Linux servers, make the same two rules in your
firewall, or use Tailscale SSH and no ordinary SSH server.

Check from a device outside your network that port 22 does not answer on your public address,
and that `ssh you@your-server` still works over Tailscale.

## Set up the server (once)

Use [Quick start](#quick-start-for-a-new-server) above, or use terminal prompts.

1. On your computer run `python3 configure.py` and choose `tailscale`. Enter the
   HTTPS address with port 8443 and the owner's Tailscale login. Enter `muster:local`
   to build on the server or use a published image such as
   `ghcr.io/your-github-name/muster/hub:latest`. Setup generates the proxy key.
   Alternatively, copy `.env.example` to `.env` and follow its comments.
2. **Synology only** — to display the DSM version, add
   `- /etc.defaults/VERSION:/host/VERSION:ro` under the service's `volumes` in
   `compose.yaml`. Other Linux servers need no extra mount.
3. Run `sh install-server.sh --new you@your-server /opt/muster`. For a private registry
   image only, append your GitHub username and enter a classic token with
   `read:packages` at Docker's password prompt. Docker keeps the token on the server,
   readable by root. If Tailscale asks you to enable HTTPS, follow its link and run
   `ssh -t you@your-server 'sudo -H sh /opt/muster/serve.sh'`.

   Tailscale remembers the address across restarts, so no startup task is needed. Tailscale can
   pass connections from your other devices to port 8787, past the `127.0.0.1` limit, as seen on
   Synology; the hub refuses any request without the secret key from `.env`.
4. Open `https://your-server.example.ts.net:8443`, with your server's own Tailscale name, on any
   of your devices. On a phone use **Share > Add to Home Screen**; in Safari on a Mac use
   **File > Add to Dock**.

## Add a device

For Tailscale installations, sign in to Tailscale as the dashboard owner first.

1. On the dashboard, choose **Add a device** and select **Mac**, **Windows PC** or **Linux**.
   Copy the command and run it on the computer you want to monitor. The command contains
   your server address and can be reused on other computers running the same operating system.
2. Leave the terminal open. The installer prints an eight-character code and tries to open
   the server's **/setup** page. If the computer has no browser, open the printed address
   on another trusted device. Sign in if prompted. An existing session works too.
3. Enter the code within 10 minutes. Check the computer name and platform before choosing
   **Connect device**. Only approve an installer you started. Choosing **Decline** stops it.
   If the request expires or the hub restarts, run the same command again.
4. Wait for **Device connected** and check the update mode. Signed releases enable
   automatic updates by default. If the page shows **Manual**, see
   [Automatic agent updates](#automatic-agent-updates).

The agent stores its own device token. On shared computers, approve from a trusted
device or choose **Sign out** after setup. For an upgrade, use the original account and hub address and
install over the existing agent to keep its history.

### A Mac

Paste the command into Terminal on that Mac. It needs Apple's command line
tools (`xcode-select --install`).

Muster recognises a Mac by its serial number, so a Mac you add again, even after a factory
reset, keeps its history. If you move to a new Mac with Migration Assistant, run Add a device on
the new one: until then it reports under the old Mac's entry.

Open **All sensors** in the Temperature card to see the individual temperature readings.
Macs need the updated Muster agent to show this button. The server lists only the sensors
its system exposes.

### A Windows PC

It needs Windows 11 (x64 or ARM64) and access to the server. Open
**PowerShell as administrator** on the PC and paste the command. The installer:

- downloads Python from python.org, checks it is the expected file, and keeps it in
  `C:\Program Files\Muster` (nothing else on the PC uses it);
- keeps the configuration and log in `C:\ProgramData\Muster`;
- on Tailscale installations, turns on Tailscale's unattended mode, so the PC is reachable before anyone signs in;
- adds the scheduled task `Muster agent`, which runs as the limited `LOCAL SERVICE` account.

The PC shows online from power-on. A sleeping or hibernating PC shows offline. Temperatures,
internet speed tests, battery health, displays and process lists are not collected on PCs. A PC
without a usable serial number is recognised by its configuration alone. So far this has been
tried on one x64 laptop; ARM64 is untested.

### A Linux computer or server

Choose **Linux** under **Add a device**. Paste the command in a terminal or SSH session
as a regular user, without sudo. You need a systemd user session, curl, tar, trusted HTTPS
certificates, Python 3.9 or newer at `/usr/bin/python3` and OpenSSL at `/usr/bin/openssl`.
If the hub already monitors this server, installing a separate agent will show it twice.

The agent runs as that user. By default the user service starts at login. To keep it
running after logout and start it at boot, enable lingering for that account over SSH
if your server allows it. This affects all of the account's user services.

```bash
loginctl enable-linger "$(id -un)"
systemctl --user status muster-agent.service
journalctl --user -u muster-agent.service -n 30
```

The agent reports the hostname, CPU usage and load, memory, swap, uptime, network
traffic, root filesystem space, kernel and OS details, and readable hardware temperature
sensors. Linux GPU, battery, process lists and internet speed tests are not included.
The agent uses its local enrollment token for identity. It does not send a hardware serial
or machine ID. Use the same account and hub address to update or bring it back. Removing
the configuration loses that link to history. Linux installation has not been verified
on a physical Linux device yet.

## Device history and battery health

Select a device and scroll to **Device history** for its 100 most recent events. Muster records
when you add, retire or bring back a device. It also compares hardware reports for changes to
the operating system, memory, drives, connected displays and battery condition where available.
The time shown is when the server noticed the change. Computers normally report hardware
at startup and once an hour, so brief changes between reports can go unnoticed.

On Macs that report battery health, **Battery health** shows maximum capacity relative to a
new battery and the charge cycle count. The server keeps the latest available value for each
UTC day. After two days with capacity readings, the chart shows the change in percentage
points since the first reading. Open **Daily readings** for the individual values. Capacity
estimates can rise as well as fall. The chart includes any battery replacements.

Both cards cover the whole recorded history regardless of the selected chart range. After
an upgrade, Muster uses the last known hardware as a starting point. It cannot reconstruct
earlier changes or battery readings. **Clear history** erases both histories and keeps the
current device details. Retiring a device preserves its history until you bring it back or
delete it.

## Internet speed tests

The server and every Mac test their internet speed every 6 hours. Each device's Network card
shows the latest download and upload in Mbps and a chart of earlier results. The first test runs
a few minutes after Muster starts or the device wakes. A failed test is tried again after an
hour. There is no button to run one.

| Device | Tool | Tests against |
|---|---|---|
| Mac (macOS 12 or later) | `networkQuality`, built into macOS | Apple's servers |
| Server | [`librespeed-cli`](https://github.com/librespeed/speedtest-cli), included in the image | A public server from [LibreSpeed](https://librespeed.org)'s list |

The two tools measure differently, so compare each device with its own earlier results rather
than one device with another.

**Data use.** A test fills the connection for a short while, so faster connections use more.
Measured once each:

| Device | Speed at the time (down / up) | One test | Four tests a day |
|---|---|---|---|
| Server | about 65 / 20 Mbps | about 110 MB | about 0.45 GB |
| Mac | about 70 / 65 Mbps | about 230 MB | about 0.9 GB |

Expect several times as much on a connection several times faster. A Mac skips its test while it
uses an iPhone's Personal Hotspot. Other hotspots and capped connections are not detected, and
Macs have no setting to turn tests off.

**Privacy.** Muster keeps only the speeds, the delay and the test server's name. It never turns
on LibreSpeed's result sharing or telemetry, and drops the public address from the tool's report.
The company running a test server still sees your connection's public address, as any website
does. Public LibreSpeed servers are run by volunteers and sponsors, and may be busy, far away or
gone; no usage limits were found on librespeed.org when this was written.

**Settings for the server**, both optional, in `.env`:

- `MUSTER_SPEEDTEST_HOURS`: hours between tests (6 if empty; `0` turns the server's test off).
- `MUSTER_SPEEDTEST_SERVER`: the number of a LibreSpeed server to use. If empty, Muster picks
  one, keeps using it, and picks another only if it fails. To list them:

  ```bash
  ssh -t you@your-server "sudo -H env PATH=/usr/local/bin:/usr/bin:/bin docker exec muster librespeed-cli --list --secure"
  ```

The server copies the old database before upgrading it for device history and battery health.
Going back to an older version then needs that copy restored (see **Update** and **Go back to an
earlier version**).

To use either setting on a server installed before speed tests were added, copy the new
`compose.yaml` over too (see **Update**). Without it, the defaults apply.

## Upgrade an existing hub

Keep the current HTTPS address, authentication method, Compose project, database volume
and server configuration. Agents use the HTTPS address and their device tokens. Changing
the source repository alone does not require any agent changes. Never run two hubs against
the same database.

1. Record the current image, version, devices and last report times in Settings. Keep a
   private copy of the existing Compose file, `.env` and the previous image. Verify you
   can restore them before switching. For an existing Tailscale installation, run these
   commands on the server over SSH to save a consistent database backup outside the volume.
   The backup contains device data. Keep it private.

   ```bash
   ssh you@your-server
   cd /opt/muster
   umask 077
   backup=$(mktemp -d) || exit 1
   sudo docker compose -p muster exec -T muster python3 -c '
   import sqlite3, sys, tempfile
   with tempfile.TemporaryDirectory() as folder:
       source = sqlite3.connect("file:/data/muster.db?mode=ro", uri=True)
       dest = sqlite3.connect(folder + "/backup.db")
       source.backup(dest)
       if dest.execute("PRAGMA integrity_check").fetchone() != ("ok",):
           raise SystemExit("Backup check failed")
       dest.close()
       with open(folder + "/backup.db", "rb") as f:
           import shutil
           shutil.copyfileobj(f, sys.stdout.buffer)
   ' > "$backup/muster.db" && test -s "$backup/muster.db" && echo "Backup saved in $backup"
   ```

2. Proceed only after the backup succeeds. Keep the installed Compose file and change
   just the image to a verified version tag. Older installations specify `image:` directly.
   New ones use `MUSTER_IMAGE` in `.env`. Run `sudo -H sh /opt/muster/update.sh`.
   Do not run the new installation wizard, remove the volume or retire devices.
3. Confirm that the server and online agents resume reporting and old charts are present.
   Check offline devices when they reconnect. If the hub fails, restore the previous image
   and follow [rollback instructions](#go-back-to-an-earlier-version) for schema changes.
4. Update one accessible device first. Use **Add a device** on the same hub and run the
   installer over the existing installation. Verify its next report and history before
   continuing. Re-enrollment can rotate a token, so keep access until verification succeeds.
   On macOS use the account with the existing graphical login. Windows requires an
   administrator. Remote support requires an existing authorized remote session.
   The dashboard cannot run installers or uninstallers. Retiring a device stops reporting
   when it next contacts the hub and leaves its files installed.

## Update

For a **source build**, back up the database first. From the new checkout on
your computer copy the committed build files over SSH. Keep your server's existing
`.env`. Use the same folder and Compose project as the original installation.

```bash
git archive HEAD LICENSE Dockerfile .dockerignore compose.private.yaml VERSION hub agent web | ssh you@your-server 'cd /opt/muster && tar -xf -'
```

If you use signed agents, replace the previous manifest before rebuilding. From
the same clean release checkout with its matching download in `hub/`, run

```bash
python3 -m tools.verify_release && scp hub/agent-release.json you@your-server:/opt/muster/hub/
```

For a private reverse proxy, rebuild and restart over SSH.

```bash
ssh -t you@your-server 'cd /opt/muster && sudo docker compose -p muster-private -f compose.private.yaml up -d --build'
```

- **The server using Tailscale:**

  ```bash
  ssh -t you@your-server 'sudo -H sh /opt/muster/update.sh'
  ```

  It builds the copied source for `muster:local` or downloads the published image, then restarts Muster. Enrolled devices and history are
  kept. If a release changed `compose.yaml`, a script or the settings in `.env.example`, copy
  those files over first, or run the install command from setup again.
- **A Mac, Windows PC or Linux device:** check its update mode in **Settings**. Automatic agents follow signed releases. For manual agents press **Add a device** and run the new
  command there. It keeps its history. A newer Python for PCs arrives the same way.

If the download says `denied`, the token has expired or is the wrong kind. Make a new classic
token and sign in again:

```bash
ssh -t you@your-server 'sudo -H env PATH=/usr/local/bin:/usr/bin:/bin docker login ghcr.io -u your-github-name'
```

A new version that changes the database layout upgrades it when it starts, after copying the
old database to `muster.db.v<number>.bak` beside it. Using **Clear history** or **Delete**
removes those copies, so that nothing erased is left behind.

## Release a new version

These steps are for release maintainers. If you run a server, use [Update](#update).

Configure [release signing](#release-signing-in-github-actions) once. Raise the version
in `VERSION` and merge the reviewed changes to `main`. Push a new matching tag such as
`v1.2.3` from the reviewed commit. Use increasing three-part versions with each component
below 100000. Never move or reuse a release tag.

GitHub Actions runs macOS, Windows and Linux tests and checks both server images.
Only a matching version tag proceeds to the protected signing job. It signs all three
agents using the existing key. A separate job verifies the signatures and publishes
the image with the version tag and `latest`. The image path for a repository named
`muster` is `ghcr.io/your-github-name/muster/hub`. Check the package visibility before
announcing it. Branch pushes only run tests.

## Go back to an earlier version

For Tailscale installations using the current Compose file, each released version is tagged (`git tag` lists them). Choose it on the server, with its number
in place of `v1.2.3`, then update:

```bash
ssh you@your-server "sed -i 's|^MUSTER_IMAGE=.*|MUSTER_IMAGE=ghcr.io/your-github-name/muster/hub:v1.2.3|' /opt/muster/.env"
```

```bash
ssh -t you@your-server 'sudo -H sh /opt/muster/update.sh'
```

Then update any device marked "update available". To follow new releases again, run the first
command with `latest` in place of the version, then update.

A version from before Windows support lists PCs without **Retire** or **Delete** and never
marks them "update available". Delete PCs before going back to one.

If the newer version had upgraded the database, the older one will not start, and its log says
"last used by a newer version of Muster". Restoring the copy loses everything recorded since
the upgrade. If you upgraded from a release with speed tests to one with device history,
the copy is `muster.db.v2.bak`. Upgrading from 0.8.0 to the administrator account
schema creates `muster.db.v3.bak`. Use the version in your backup's name below.

```bash
ssh -t you@your-server "sudo -H env PATH=/usr/local/bin:/usr/bin:/bin sh -c 'cd /opt/muster && docker compose -p muster stop && docker run --rm -v muster_muster-data:/data python:3.12-slim cp /data/muster.db.v2.bak /data/muster.db && docker run --rm -v muster_muster-data:/data python:3.12-slim rm -f /data/muster.db-wal /data/muster.db-shm && docker compose -p muster up -d'"
```

If you have used Clear history or Delete since the upgrade, the copy is gone. Stay on the newer
version.

## Settings: retire, bring back, delete

Open **Settings** on the dashboard.

- **Retire** stops a device's agent and keeps its history. It is listed under Retired.
- **Bring back** gives a command to run on that device. It rejoins with its history.
- **Clear history** erases one device's charts and keeps the device.
- **Delete** erases everything about a device, including its serial number, and stops its agent.

Choose **Uninstall instructions** next to a computer to copy its removal command.
Run it on that computer. This works even if the server is offline once you have the
command. Removing local files leaves the history on the server. Use **Retire** to
remove the computer from the active list.

On Linux, remove the service and its local data from the same account over SSH.
The uninstaller leaves login lingering unchanged. To preserve identity when updating,
run the new enrollment command over the existing installation instead.

```bash
sh "$HOME/.local/share/muster-agent/agent/linux/uninstall.sh"
```

To delete the agent's files from a Mac, run this on it:

```bash
sh ~/Library/Application\ Support/Muster/uninstall.sh
```

On a PC, run this in PowerShell opened as administrator:

```powershell
powershell -ExecutionPolicy Bypass -File "C:\Program Files\Muster\uninstall.ps1"
```

On Tailscale installations it leaves Tailscale's unattended mode on. To turn that off: `tailscale set --unattended=false`.

The settings page also shows each device's serial number, how much space its data takes, and
the versions in use.

## Automatic agent updates

Use a published Muster image for automatic updates. A plain Git checkout, including
a tag, does not include the signed manifest. Source installations use manual updates
unless the matching verified manifest is included in the Docker build. The installer
includes the verification certificate. Server operators and device owners do not
need to generate or store signing keys. Update the hub to offer newer signed agents.

**Settings** shows the signed release offered by this hub and the update mode last
reported by each device. A hub without a signed release installs manual agents.
For automatic updates, use a hub built with a signed release and run **Add a device**
once on each computer, over the existing installation. Keep the same hub address
and database. An older agent cannot install this first upgrade by itself.

The initial installer trusts your HTTPS server. Use a trusted network and verify the server
before installation. The installer pins the release certificate. The agent then checks
that same HTTPS origin after a successful report and about once an hour while connected.
It sends no device token to the download endpoint. The public update contains agent
source code only. Tailscale installations still require the configured owner.

- **Automatic** means the agent can receive newer releases signed by the pinned key.
  A device that was offline can skip intermediate releases.
- **Restarting** and **Testing** indicate a staged release and its first run. The agent
  keeps its identity, configuration and backlog. The login item, user service or scheduled task restarts
  it. Allow several minutes on Windows.
- **Rolled back** means the trial did not confirm. It must send a successful report at
  least 30 seconds after starting and within three minutes. A crash, timeout or reboot
  before confirmation gives the release one more try on the next start. If that also ends
  early, the agent returns to the previous working code. Publish a higher release number
  to retry. A later failure after confirmation does not trigger rollback. Agents installed
  from version 0.9.0 or earlier roll back after the first try. Reinstall them to get the
  second one.
- **Check failed** means the download or verification failed. The current agent keeps
  running and retries later. **Manual** means the device has not reported an active updater.

Only the agent's runtime code changes automatically. Reinstall manually to update the
bootstrap, signing certificate, Python runtime, Mac temperature binary or startup task.
To force the original installed code for recovery, create an empty file named
`pause-updates` beside `config.json` and restart the agent. Remove the file and restart
to resume. Test on one accessible computer before upgrading devices you cannot reach.

### Release signing in GitHub Actions

This setup is for maintainers distributing their own agents. The signing key authorizes
code execution as the agent user. Keep an encrypted backup outside the repository.
Existing agents trust the same certificate for future releases. Replacing it requires
a manual reinstall.

1. Create a GitHub Actions environment named `release`. Restrict it to tags matching
   `v*` and restrict creation, modification and deletion of those tags to trusted
   release administrators. Review the workflow and signing code before tagging.
2. For an independent distribution, create your own encrypted RSA key and certificate
   outside the repository. Replace `tools/release-cert.crt` with the public certificate
   and `tools/release-cert.sha256` with the lowercase SHA-256 digest of its DER bytes.
   Commit only those public files. Keep the same pair across all releases.
3. Set the environment secrets once using GitHub CLI in the repository folder.
   Paste the passphrase at the hidden prompt.

   ```bash
   gh secret set MUSTER_SIGNING_KEY --env release < ../muster-signing/key.pem
   gh secret set MUSTER_SIGNING_PASSPHRASE --env release
   ```

The signing job uses temporary files outside the checkout and passes only the public
`agent-release.json` manifest to the publishing job. Anyone able to run arbitrary code
in the release environment could access both secrets. Keep release tag permissions limited.

## Update checking (optional)

This separate check concerns the hub. **Check for updates** in Settings compares the server's version with the `VERSION` file on
GitHub. It never downloads or installs anything. It needs a read-only key that you make on
GitHub:

1. On GitHub open **Settings > Developer settings > Personal access tokens > Fine-grained
   tokens > Generate new token**.
2. Choose an expiry. Under **Repository access** pick **Only select repositories** and choose
   your Muster repository. Under **Repository permissions** set **Contents** to **Read-only**.
   Nothing else.
3. In `.env` on your computer, set `MUSTER_GITHUB_TOKEN=` followed by the token, and
   `MUSTER_GITHUB_REPO=your-github-name/muster`. Never paste the token anywhere else.
4. Copy `.env` to the server and restart Muster. When the token expires, make a new one the
   same way.

   ```bash
   ssh you@your-server 'umask 077; cat > /opt/muster/.env' < .env
   ```

   ```bash
   ssh -t you@your-server 'sudo -H sh /opt/muster/update.sh'
   ```

## Remove Muster from the server

For a **private reverse proxy**, remove the site from your proxy, then stop the service
over SSH. This keeps your history. Add `--volumes` after `down` only if you also want to
erase the stored data.

```bash
ssh -t you@your-server 'cd /opt/muster && sudo docker compose -p muster-private -f compose.private.yaml down'
```

For **Tailscale**, this erases the container, image and all recorded history, and closes the HTTPS address:

```bash
ssh -t you@your-server "sudo -H env PATH=/usr/local/bin:/usr/bin:/bin:/var/packages/Tailscale/target/bin sh -c 'cd /opt/muster && docker compose -p muster down --volumes --rmi all && tailscale serve --https=8443 off'"
```

Then delete the folder:

```bash
ssh -t you@your-server 'sudo rm -rf /opt/muster'
```

## Data

Enrolled devices, 7 days of detailed history and hourly summaries for as long as each device is
listed or retired live in the Docker volume `muster_muster-data` for Tailscale or
`muster-private_muster-data` for the private reverse proxy. If it is lost, add the devices
again.

The server's own cards come from what its container can read: the disk card shows the volume
that holds Docker, and a card whose reading is not available is hidden. Set `MUSTER_NAS_NAME`
in `.env` to name the server.

## If something is wrong

For a private reverse proxy, check the server log over SSH:

```bash
ssh -t you@your-server 'cd /opt/muster && sudo docker compose -p muster-private -f compose.private.yaml logs --tail 50'
```

For Tailscale, use:

```bash
ssh -t you@your-server "sudo -H env PATH=/usr/local/bin:/usr/bin:/bin sh -c 'cd /opt/muster && docker compose -p muster logs --tail 50'"
```

- **The page says "not allowed":** `MUSTER_OWNER` in `.env` must match your Tailscale login.
  If you changed `MUSTER_PROXY_KEY`, run the install command from setup again.
- **A Mac stays offline:** check the HTTPS address is reachable and read
  `~/Library/Application Support/Muster/agent.log`.
- **A PC stays offline:** check it is awake and can reach the server. For Tailscale, enable
  **Run unattended**. Read `C:\ProgramData\Muster\agent.log` as administrator, and check the task
  `Muster agent` in Task Scheduler.
- **A PC refuses the install:** policies that block scripts or downloads can stop it.
- **Muster will not start because of a mount:** remove the `/proc/1/net/dev` line from
  `compose.yaml`; only the server's network card is lost.

## Working on Muster

```bash
/usr/bin/python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install argon2-cffi==25.1.0
python3 -m unittest discover -s tests -t .
```

On Windows, run the agent's tests (the server's tests expect a Linux or Mac system):

```powershell
python -m unittest tests.test_agent tests.test_windows_host tests.test_windows_readers tests.test_windows_helper tests.test_windows_scripts
```

`/usr/bin/python3 -m tests.demo` shows the page with made-up devices on port 8788.
`/usr/bin/python3 -m hub.server --dev` runs a real hub on this computer only, on port 8787;
put `MUSTER_PORT=8790` before the command for another port.

### Test a dashboard and agent beside the real ones

Run these in the Muster folder.

Use a separate folder for the test agent. Keep the installed agent on its original server.

1. In one Terminal window, start the test dashboard:

   ```bash
   MUSTER_PORT=8790 /usr/bin/python3 -m hub.server --dev
   ```

2. In a second window, start setup for the test agent.

   ```bash
   /usr/bin/python3 -m agent.enrol http://127.0.0.1:8790 setup --home ~/muster-test-agent
   ```

3. Enter the printed code at `http://127.0.0.1:8790/setup` and approve the device.
4. Start the test agent to send its first report.

   ```bash
   /usr/bin/python3 -m agent.main --home ~/muster-test-agent
   ```

| | Real | Test |
|---|---|---|
| Dashboard | On the server | On this Mac, port 8790 |
| Database | On the server | `data` folder in the project |
| Agent files | `~/Library/Application Support/Muster` | `~/muster-test-agent` |
| Starts | At login | Only while its window is open |

Press Control-C to stop either one. Temperatures stay blank for the test agent, because only
the installer builds the temperature reader. If the test dashboard retired or deleted the test
agent, remove the `removed` file in `~/muster-test-agent` and enrol it again.

When the database layout changes, follow the note above `UPGRADES` in `hub/storage.py`, and
try the upgrade on a copy of real data.

## License

Muster is available under the [MIT License](LICENSE). Third-party software retains its own licenses.
