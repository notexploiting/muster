# Install or update the Muster agent on this PC, from PowerShell opened as administrator:
#   & ([scriptblock]::Create((irm '<dashboard>/install.ps1'))) CODE
# Everything is inside functions, run by the last line, so that a cut-off download runs nothing.
param([string]$Code)

$MusterUrl = '__MUSTER_URL__'
$TaskName = 'Muster agent'
$PythonVersion = '3.14.10'
# The embeddable package from python.org. Both fingerprints are checked before anything is opened.
$PythonPins = @{
    AMD64 = @{
        Url = "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip"
        Sha256 = '90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159'
    }
    ARM64 = @{
        Url = "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-embed-arm64.zip"
        Sha256 = 'bbe116bb1248820359cbf25127ac5c7794ea161869d83686cfbc9a45203ff836'
    }
}
if ($env:ProgramFiles -and $env:ProgramData) {
    $AppDir = Join-Path $env:ProgramFiles 'Muster'           # code and Python
    $StageDir = Join-Path $env:ProgramFiles 'Muster.staging'
    $DataDir = Join-Path $env:ProgramData 'Muster'           # configuration, backlog and log
}
# Accounts by number, so that the script works in any language.
$System = 'S-1-5-18'
$Administrators = 'S-1-5-32-544'
$LocalService = 'S-1-5-19'

function Get-SystemFacts {
    $facts = @{ Platform = [Environment]::OSVersion.Platform.ToString(); Build = 0; ProductType = 0 }
    if ($facts.Platform -eq 'Win32NT') {
        $facts.Build = [Environment]::OSVersion.Version.Build
        $facts.ProductType = (Get-CimInstance Win32_OperatingSystem).ProductType
    }
    return $facts
}

# The reason this system cannot be installed on, or nothing. Product type 1 is a desktop Windows.
function Get-SystemProblem($Platform, $Build, $ProductType) {
    if ($Platform -ne 'Win32NT' -or $Build -lt 22000 -or $ProductType -ne 1) {
        return 'This installer is for Windows 11.'
    }
}

function Test-Administrator {
    $me = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    return $me.IsInRole([Security.Principal.SecurityIdentifier]$Administrators)
}

function Get-Tailscale {
    $found = Get-Command tailscale.exe -ErrorAction SilentlyContinue
    if ($found) { return $found.Source }
    $usual = Join-Path $env:ProgramFiles 'Tailscale\tailscale.exe'
    if (Test-Path -LiteralPath $usual) { return $usual }
}

function Test-TailscaleReady {
    $tailscale = Get-Tailscale
    if (-not $tailscale) { return $false }
    try { return ((& $tailscale status --json | Out-String | ConvertFrom-Json).BackendState -eq 'Running') }
    catch { return $false }
}

function Test-Link($Path) {
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
    return [bool]($item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint))
}

# Whether a folder is a real folder that only an administrator or Windows could have made.
function Test-TrustedFolder($Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Container) -or (Test-Link $Path)) { return $false }
    $owner = (Get-Acl -LiteralPath $Path).GetOwner([Security.Principal.SecurityIdentifier]).Value
    return ($owner -eq $System -or $owner -eq $Administrators)
}

# rd removes a link inside the folder without following it; Remove-Item in PowerShell 5.1 may follow it.
function Remove-Folder($Path) {
    if (Test-Path -LiteralPath $Path) {
        & "$env:SystemRoot\System32\cmd.exe" /d /c rd /s /q "$Path"
        if (Test-Path -LiteralPath $Path) { throw "Could not remove $Path. Close anything using it and run this again." }
    }
}

function Invoke-Icacls {
    $said = & "$env:SystemRoot\System32\icacls.exe" @args
    if ($LASTEXITCODE) { throw "Could not set permissions: $said" }
}

# Administrators and Windows get full control, the agent's account gets $ServiceRights if given,
# nobody else anything. Only for folders that others cannot write to: icacls follows links.
function Set-FolderAccess($Path, $ServiceRights) {
    Invoke-Icacls $Path /setowner "*$Administrators" /T /L /Q
    $grants = "*${System}:(OI)(CI)F", "*${Administrators}:(OI)(CI)F"
    if ($ServiceRights) { $grants += "*${LocalService}:(OI)(CI)$ServiceRights" }
    Invoke-Icacls $Path /inheritance:r /grant:r @grants /Q
    if (Get-ChildItem -LiteralPath $Path -Force) { Invoke-Icacls "$Path\*" /reset /T /L /Q }
}

function Assert-Ready($Code) {
    $facts = Get-SystemFacts
    $problem = Get-SystemProblem $facts.Platform $facts.Build $facts.ProductType
    if ($problem) { throw $problem }
    if (-not $Code) { throw 'No code given. Press Add a device on the dashboard and paste the whole command.' }
    if (-not (Test-Administrator)) { throw 'Open PowerShell as administrator and run the command again.' }
    if ('__MUSTER_AUTH__' -ne 'password' -and -not (Test-TailscaleReady)) { throw 'Install Tailscale, sign in to it, and run the command again.' }
    foreach ($folder in $AppDir, $DataDir, $StageDir) {
        if (Test-Link $folder) { throw "$folder is a link. Remove it and run the command again." }
    }
}

function New-Staging {
    Remove-Folder $StageDir
    New-Item -ItemType Directory -Path $StageDir | Out-Null
    Set-FolderAccess $StageDir  # it will hold this PC's token
    New-Item -ItemType Directory -Path "$StageDir\app\python", "$StageDir\home", "$StageDir\download" | Out-Null
}

function Expand-Package($Zip, $Sha256, $Target) {
    if ((Get-FileHash -LiteralPath $Zip -Algorithm SHA256).Hash -ne $Sha256) {
        throw 'The Python download does not match the expected file. Nothing was installed.'
    }
    Expand-Archive -LiteralPath $Zip -DestinationPath $Target -Force
}

# The embeddable Python looks only where its ._pth file says. ".." is the folder that holds "agent".
function Add-AgentPath($PythonDir) {
    $file = @(Get-ChildItem -LiteralPath $PythonDir -Filter 'python*._pth')
    if ($file.Count -ne 1) { throw 'The Python package is not laid out as expected.' }
    if (@(Get-Content -LiteralPath $file[0].FullName) -notcontains '..') {
        Add-Content -LiteralPath $file[0].FullName -Value '..' -Encoding ASCII
    }
}

function Get-Payload {
    $processor = [Environment]::GetEnvironmentVariable('PROCESSOR_ARCHITECTURE', 'Machine')
    $pin = $PythonPins[$processor]
    if (-not $pin) { throw "Muster supports x64 and ARM64 PCs, not $processor." }
    Write-Host "Downloading Python $PythonVersion from python.org..."
    $zip = "$StageDir\download\python.zip"
    Invoke-WebRequest -UseBasicParsing -Uri $pin.Url -OutFile $zip -TimeoutSec 300
    Expand-Package $zip $pin.Sha256 "$StageDir\app\python"
    Add-AgentPath "$StageDir\app\python"
    $archive = "$StageDir\download\agent.tar.gz"
    Invoke-WebRequest -UseBasicParsing -Uri "$MusterUrl/agent-windows.tar.gz" -OutFile $archive -TimeoutSec 60
    & "$env:SystemRoot\System32\tar.exe" -xzf $archive -C "$StageDir\app"
    if ($LASTEXITCODE) { throw 'Could not unpack the agent.' }
    Copy-Item -LiteralPath "$StageDir\app\agent\windows\uninstall.ps1" -Destination "$StageDir\app\uninstall.ps1"
}

# An existing configuration goes along, so that this PC keeps its history. Only one that this
# installer wrote is trusted.
function Copy-ExistingConfig {
    if ((Test-TrustedFolder $DataDir) -and (Test-Path -LiteralPath "$DataDir\config.json" -PathType Leaf)) {
        Copy-Item -LiteralPath "$DataDir\config.json" -Destination "$StageDir\home\config.json"
    }
}

function Invoke-Enrol($Code) {
    & "$StageDir\app\python\python.exe" -B -m agent.enrol $MusterUrl $Code --home "$StageDir\home"
    if ($LASTEXITCODE) { throw 'Muster could not enrol this PC (see above). Nothing was changed.' }
}

# The agent's own processes: its Python, and the helper, which is Windows' PowerShell running our script.
function Select-MusterProcess($Processes) {
    $Processes | Where-Object {
        ($_.ExecutablePath -and $_.ExecutablePath.StartsWith("$AppDir\", [StringComparison]::OrdinalIgnoreCase)) -or
        ($_.CommandLine -and $_.CommandLine.IndexOf("$AppDir\agent\windows\helper.ps1", [StringComparison]::OrdinalIgnoreCase) -ge 0)
    }
}

# Stop the installed agent and keep its task from starting it again while files are replaced.
function Stop-MusterTask {
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($task) {
        $task | Disable-ScheduledTask | Out-Null
        $task | Stop-ScheduledTask
    }
    for ($try = 0; $try -lt 20; $try++) {
        $running = @(Select-MusterProcess (Get-CimInstance Win32_Process))
        if (-not $running.Count) { return }
        $running | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
        Start-Sleep -Milliseconds 500
    }
    throw 'The running agent did not stop. Restart the PC and run the command again.'
}

function Install-Files {
    Remove-Folder $AppDir
    Move-Item -LiteralPath "$StageDir\app" -Destination $AppDir
    Set-FolderAccess $AppDir 'RX'
    Install-DataFolder
}

# The backlog and log of an existing install. Links are left behind.
function Copy-KeptFiles($From, $To) {
    if (-not (Test-TrustedFolder $From)) { return }
    foreach ($name in 'spool.json', 'agent.log', 'agent.log.old') {
        if ((Test-Path -LiteralPath "$From\$name" -PathType Leaf) -and -not (Test-Link "$From\$name")) {
            Copy-Item -LiteralPath "$From\$name" -Destination "$To\$name"
        }
    }
}

# The data folder is made anew where only administrators can write, then moved into place. Setting
# permissions inside ProgramData would let another user, or the agent's account, lead the installer
# elsewhere with a link.
function Install-DataFolder {
    $new = "$StageDir\data"
    New-Item -ItemType Directory -Path $new | Out-Null
    Copy-KeptFiles $DataDir $new
    Copy-Item -LiteralPath "$StageDir\home\config.json" -Destination "$new\config.json"
    Set-FolderAccess $new 'M'
    Remove-Folder $DataDir
    [IO.Directory]::Move($new, $DataDir)  # fails if anything has appeared there meanwhile
    if (-not (Test-TrustedFolder $DataDir)) { throw "$DataDir was changed during the install. Run the command again." }
}

function Enable-Unattended {
    & (Get-Tailscale) set --unattended
    if ($LASTEXITCODE) { throw 'Could not turn on Tailscale unattended mode.' }
    Write-Host 'Tailscale unattended mode is on, so that this PC is reachable before anyone signs in.'
}

function New-MusterTask {
    $action = New-ScheduledTaskAction -Execute "$AppDir\python\pythonw.exe" `
        -Argument "-B -m agent.main --home `"$DataDir`"" -WorkingDirectory $AppDir
    $startup = New-ScheduledTaskTrigger -AtStartup
    # A safety net, for a start that was missed. A second copy is never started.
    $repeat = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5)
    $account = ([Security.Principal.SecurityIdentifier]$LocalService).Translate([Security.Principal.NTAccount]).Value
    $principal = New-ScheduledTaskPrincipal -UserId $account -LogonType ServiceAccount
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
        -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
    return New-ScheduledTask -Action $action -Trigger $startup, $repeat -Principal $principal -Settings $settings
}

function Register-MusterTask {
    Register-ScheduledTask -TaskName $TaskName -InputObject (New-MusterTask) -Force | Out-Null
    Start-ScheduledTask -TaskName $TaskName
}

function Install-Muster($Code) {
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'
    Assert-Ready $Code
    try {
        New-Staging
        Get-Payload
        Copy-ExistingConfig
        Invoke-Enrol $Code  # before the installed agent is touched, so a bad code changes nothing
        if ('__MUSTER_AUTH__' -ne 'password') { Enable-Unattended }
        Stop-MusterTask
        Install-Files
        Register-MusterTask
    } finally {
        Remove-Folder $StageDir
    }
    Write-Host 'Muster is installed. This PC will appear on the dashboard in a few seconds.'
    Write-Host "To remove it later, as administrator: powershell -ExecutionPolicy Bypass -File `"$AppDir\uninstall.ps1`""
}

if (-not $env:MUSTER_NO_RUN) { Install-Muster $Code }
