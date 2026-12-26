"""The Windows install and uninstall scripts. Nothing here installs anything: the steps that
change a PC are replaced, or the script refuses before reaching them."""
import hashlib, os, re, shutil, subprocess, sys, tempfile, unittest, zipfile
from pathlib import Path

WINDOWS = Path(__file__).resolve().parent.parent / "agent" / "windows"
INSTALL, UNINSTALL = WINDOWS / "install.ps1", WINDOWS / "uninstall.ps1"
SHELL = shutil.which("powershell") or shutil.which("pwsh")
REFUSAL = "This installer is for Windows 11."


def quote(value):
    return "'%s'" % str(value).replace("'", "''")


def said(done):
    """The error text as one line: PowerShell colours and wraps it differently by version."""
    plain = re.sub(r"\x1b\[[0-9;]*m", "", done.stderr)
    return " ".join(re.sub(r"(?m)^\s*\|", " ", plain).split())


class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        if sys.platform == "win32":
            # Python's temporary folders let in only their owner by a special rule. Name this user too,
            # as any ordinary folder would, so that permissions can be changed inside them.
            subprocess.run(["icacls", str(self.root), "/grant", "%s:(OI)(CI)F" % os.environ["USERNAME"]],
                           check=True, capture_output=True, timeout=30)

    def powershell(self, arguments, env=None):
        env = dict(os.environ if env is None else env)
        if sys.platform == "win32":  # as the agent does: not PowerShell 7's module folders
            env = {name: value for name, value in env.items() if name.upper() != "PSMODULEPATH"}
        return subprocess.run([SHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass"] + arguments,
                              env=env, capture_output=True, text=True, errors="replace", timeout=90)

    def run_functions(self, commands, script=INSTALL):
        """Load the script's functions without running it, then run `commands`."""
        path = self.root / "case.ps1"
        path.write_text("$env:MUSTER_NO_RUN = '1'\n. %s\n$ErrorActionPreference = 'Stop'\n%s\n"
                        % (quote(script), commands), encoding="utf-8-sig")
        return self.powershell(["-File", str(path)])

    def output(self, commands, script=INSTALL):
        done = self.run_functions(commands, script)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout.split()


class TextTest(unittest.TestCase):
    def test_scripts_are_ascii(self):
        for path in WINDOWS.glob("*.ps1"):
            path.read_bytes().decode("ascii")

    def test_python_is_pinned(self):
        text = INSTALL.read_text()
        version = re.search(r"\$PythonVersion = '([\d.]+)'", text).group(1)
        for arch, name in (("AMD64", "amd64"), ("ARM64", "arm64")):
            found = re.search(r"%s = @\{\s*Url = \"([^\"]+)\"\s*Sha256 = '([0-9a-f]{64})'" % arch, text)
            self.assertIsNotNone(found, arch)
            self.assertEqual(found.group(1).replace("$PythonVersion", version),
                             "https://www.python.org/ftp/python/%s/python-%s-embed-%s.zip" % (version, version, name))


@unittest.skipUnless(SHELL, "needs PowerShell")
class SystemCheckTest(Base):
    def test_only_windows_11(self):
        got = self.run_functions("\n".join(
            'Write-Output ("[" + (Get-SystemProblem %s) + "]")' % case for case in (
                "'Win32NT' 22000 1", "'Win32NT' 26200 1", "'Win32NT' 19045 1", "'Win32NT' 26100 3",
                "'Win32NT' 26100 2", "'Unix' 25000 1")))
        self.assertEqual(got.stdout.splitlines(), ["[]", "[]"] + ["[%s]" % REFUSAL] * 4, got.stderr)

    def test_wrong_system_stops_before_anything(self):
        done = self.run_functions('''
function Get-SystemFacts { @{ Platform = 'Win32NT'; Build = 20348; ProductType = 3 } }
function New-Staging { Write-Output 'staged' }
function Invoke-Enrol { Write-Output 'enrolled' }
Install-Muster 'CODE'
''')
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(REFUSAL, said(done))
        self.assertNotRegex(done.stdout, "staged|enrolled")

    def test_whole_script_refuses(self):
        facts = self.run_functions("$f = Get-SystemFacts; if (Get-SystemProblem $f.Platform $f.Build $f.ProductType) "
                                   "{ 'wrong' } elseif (Test-Administrator) { 'admin' } else { 'user' }").stdout.strip()
        if facts == "admin":
            self.skipTest("this account could really install")
        env = {k: v for k, v in os.environ.items() if k != "MUSTER_NO_RUN"}
        done = self.powershell(["-File", str(INSTALL), "CODE"], env=env)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(REFUSAL if facts == "wrong" else "as administrator", said(done))

    def test_needs_a_code(self):
        done = self.run_functions("function Get-SystemFacts { @{ Platform = 'Win32NT'; Build = 26100; ProductType = 1 } }\n"
                                  "Install-Muster ''")
        self.assertIn("No code given", said(done))


@unittest.skipUnless(SHELL and sys.platform == "win32", "needs Windows")
class InstallStepsTest(Base):
    def fake_install(self, enrol):
        return self.run_functions('''
$StageDir = %s
$AppDir = %s
$DataDir = %s
function Assert-Ready {}
function New-Staging {}
function Get-Payload {}
function Copy-ExistingConfig {}
function Invoke-Enrol { %s }
function Remove-Folder {}
function Stop-MusterTask { Write-Output 'stopped' }
function Install-Files { Write-Output 'installed' }
function Enable-Unattended { Write-Output 'unattended' }
function Register-MusterTask { Write-Output 'registered' }
Install-Muster 'CODE'
''' % (quote(self.root / "stage"), quote(self.root / "app"), quote(self.root / "data"), enrol))

    def test_order(self):
        done = self.fake_install("Write-Output 'enrolled'")
        self.assertEqual(done.returncode, 0, done.stderr)
        # Unattended mode comes before the installed agent is touched: if it fails, nothing has changed.
        self.assertEqual(done.stdout.split()[:5], ["enrolled", "unattended", "stopped", "installed", "registered"])

    def test_failed_enrolment_leaves_the_running_agent_alone(self):
        done = self.fake_install("throw 'refused'")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("refused", said(done))
        self.assertNotRegex(done.stdout, "stopped|installed|registered")

    # Only an administrator may hand a folder to Administrators, so in these tests the current
    # user stands in for that group.
    AS_ME = "$Administrators = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value\n"

    def test_staging_is_closed_to_other_users(self):
        got = self.output(self.AS_ME + '''
$StageDir = %s
New-Staging
foreach ($path in $StageDir, "$StageDir\\home") {
    $rules = (Get-Acl -LiteralPath $path).GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])
    ($rules | ForEach-Object { $_.IdentityReference.Value } | Sort-Object -Unique) -join ','
}
$Administrators
''' % quote(self.root / "stage"))
        mine = got[-1]
        for allowed in got[:2]:
            self.assertEqual(sorted(allowed.split(",")), sorted(["S-1-5-18", mine]))

    def old_and_new(self):
        stage, app, data, outside = (self.root / n for n in ("stage", "app", "data", "outside"))
        for folder in (stage / "app", stage / "home", data, outside):
            folder.mkdir(parents=True)
        (stage / "app" / "new.txt").write_text("new")
        (stage / "home" / "config.json").write_text("new config")
        for name in ("config.json", "spool.json", "agent.log", "removed", "stray"):
            (data / name).write_text("old " + name)
        (outside / "theirs.txt").write_text("theirs")
        return stage, app, data, outside

    def install_files(self, stage, app, data, outside, before=""):
        return self.output(before + '''
$StageDir = %s
$AppDir = %s
$DataDir = %s
$outside = %s
# As the installer left it: owned by the stand-in for Administrators. (What an administrator
# creates belongs to the real group, so a build machine would otherwise differ from a PC.)
$me = [Security.Principal.WindowsIdentity]::GetCurrent().User
$acl = Get-Acl -LiteralPath $DataDir; $acl.SetOwner($me); Set-Acl -LiteralPath $DataDir -AclObject $acl
cmd /c mklink /J "$DataDir\\link" $outside | Out-Null
$was = (Get-Acl -LiteralPath "$outside\\theirs.txt").Sddl
Install-Files
(Get-Acl -LiteralPath "$outside\\theirs.txt").Sddl -eq $was
''' % tuple(map(quote, (stage, app, data, outside))))

    def test_data_folder_is_made_anew_without_following_links(self):
        stage, app, data, outside = self.old_and_new()
        got = self.install_files(stage, app, data, outside, self.AS_ME)
        self.assertEqual(got, ["True"])  # permissions outside are untouched
        self.assertEqual(sorted(p.name for p in data.iterdir()), ["agent.log", "config.json", "spool.json"])
        self.assertEqual((data / "config.json").read_text(), "new config")
        self.assertEqual((data / "spool.json").read_text(), "old spool.json")  # the backlog is kept
        self.assertTrue((app / "new.txt").exists())
        self.assertTrue((outside / "theirs.txt").exists())

    def test_nothing_is_carried_over_from_an_untrusted_folder(self):
        stage, app, data, outside = self.old_and_new()
        # The old folder stays owned by this user while "Administrators" stands for someone else.
        self.output('''
$DataDir = %s
$to = %s
New-Item -ItemType Directory -Path $to | Out-Null
$me = [Security.Principal.WindowsIdentity]::GetCurrent().User
$acl = Get-Acl -LiteralPath $DataDir; $acl.SetOwner($me); Set-Acl -LiteralPath $DataDir -AclObject $acl
Copy-KeptFiles $DataDir $to
''' % (quote(data), quote(self.root / "to")))
        self.assertEqual(list((self.root / "to").iterdir()), [])

    def test_helper_processes_are_found(self):
        for script in (INSTALL, UNINSTALL):
            got = self.output('''
$AppDir = 'C:\\Program Files\\Muster'
$all = @(
    [pscustomobject]@{ ProcessId = 1; ExecutablePath = "$AppDir\\python\\pythonw.exe"; CommandLine = 'x' }
    [pscustomobject]@{ ProcessId = 2; ExecutablePath = 'C:\\Windows\\powershell.exe'
        CommandLine = "powershell -File `"$AppDir\\agent\\windows\\helper.ps1`" -ParentId 1" }
    [pscustomobject]@{ ProcessId = 3; ExecutablePath = 'C:\\Windows\\powershell.exe'
        CommandLine = "powershell -File `"$AppDir\\uninstall.ps1`"" }
    [pscustomobject]@{ ProcessId = 4; ExecutablePath = $null; CommandLine = $null })
(Select-MusterProcess $all).ProcessId
''', script)
            self.assertEqual(got, ["1", "2"], script.name)

    def test_the_task_account_is_not_named_in_english(self):
        # Windows translates account names, so the name is looked up from the account's number.
        self.assertNotIn("NT AUTHORITY", INSTALL.read_text())

    def test_trusted_folder(self):
        plain, link, target = self.root / "plain", self.root / "link", self.root / "target"
        plain.mkdir()
        target.mkdir()
        got = self.output('''
$me = [Security.Principal.WindowsIdentity]::GetCurrent().User
$acl = Get-Acl -LiteralPath %(plain)s; $acl.SetOwner($me); Set-Acl -LiteralPath %(plain)s -AclObject $acl
cmd /c mklink /J %(link)s %(target)s | Out-Null
Test-TrustedFolder %(plain)s
Test-TrustedFolder %(link)s
Test-TrustedFolder %(missing)s
Test-TrustedFolder $env:ProgramData
Test-Link %(link)s
Test-Link %(plain)s
''' % {"plain": quote(plain), "link": quote(link), "target": quote(target),
       "missing": quote(self.root / "missing")})
        self.assertEqual(got, ["False", "False", "False", "True", "True", "False"])

    def test_linked_folder_is_refused(self):
        target = self.root / "target"
        target.mkdir()
        done = self.run_functions('''
cmd /c mklink /J %s %s | Out-Null
$DataDir = %s
$AppDir = %s
function Get-SystemFacts { @{ Platform = 'Win32NT'; Build = 26100; ProductType = 1 } }
function Test-Administrator { $true }
function Test-TailscaleReady { $true }
Assert-Ready 'CODE'
''' % (quote(self.root / "data"), quote(target), quote(self.root / "data"), quote(self.root / "app")))
        self.assertIn("is a link", said(done))

    def test_removing_a_folder_leaves_what_a_link_points_to(self):
        folder, outside = self.root / "folder", self.root / "outside"
        folder.mkdir()
        outside.mkdir()
        (outside / "keep.txt").write_text("keep")
        self.output("cmd /c mklink /J %s %s | Out-Null\nRemove-Folder %s"
                    % (quote(folder / "inside"), quote(outside), quote(folder)))
        self.assertFalse(folder.exists())
        self.assertTrue((outside / "keep.txt").exists())

    def test_package_is_checked_before_it_is_opened(self):
        package, target = self.root / "p.zip", self.root / "out"
        with zipfile.ZipFile(package, "w") as z:
            z.writestr("python.exe", "x")
        wrong = self.run_functions("Expand-Package %s %s %s" % (quote(package), quote("0" * 64), quote(target)))
        self.assertIn("does not match", said(wrong))
        self.assertFalse(target.exists())
        right = hashlib.sha256(package.read_bytes()).hexdigest()
        self.output("Expand-Package %s %s %s" % (quote(package), quote(right), quote(target)))
        self.assertTrue((target / "python.exe").exists())

    def test_python_finds_the_agent(self):
        python = self.root / "python"
        python.mkdir()
        (python / "python314._pth").write_text("python314.zip\n.\n")
        self.output("Add-AgentPath %s\nAdd-AgentPath %s" % (quote(python), quote(python)))
        self.assertEqual((python / "python314._pth").read_text().split(), ["python314.zip", ".", ".."])

    def test_task(self):
        got = self.output('''
$AppDir = 'C:\\Muster app'
$DataDir = 'C:\\Muster data'
$t = New-MusterTask
$t.Principal.UserId
$t.Actions[0].Execute.EndsWith('python\\pythonw.exe')
$t.Actions[0].Arguments.Contains('-m agent.main --home "C:\\Muster data"')
$t.Settings.ExecutionTimeLimit
$t.Settings.MultipleInstances
$t.Settings.DisallowStartIfOnBatteries
$t.Settings.StopIfGoingOnBatteries
$t.Settings.RestartInterval
$t.Triggers.Count
''')
        self.assertEqual(got[-8:], ["True", "True", "PT0S", "IgnoreNew", "False", "False", "PT1M", "2"])
        self.assertIn("SERVICE", " ".join(got[:-8]).upper())

    def test_uninstall_needs_administrator(self):
        done = self.run_functions("function Test-Administrator { $false }\nUninstall-Muster", UNINSTALL)
        self.assertIn("as administrator", said(done))

    def test_uninstall_removes_the_folders(self):
        app, data = self.root / "app", self.root / "data"
        app.mkdir()
        data.mkdir()
        got = self.output('''
$AppDir = %s
$DataDir = %s
$StageDir = %s
function Test-Administrator { $true }
function Remove-MusterTask { 'task' }
Uninstall-Muster
''' % (quote(app), quote(data), quote(self.root / "stage")), UNINSTALL)
        self.assertEqual(got[0], "task")
        self.assertFalse(app.exists() or data.exists())


if __name__ == "__main__":
    unittest.main()
