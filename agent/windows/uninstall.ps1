# Remove the Muster agent from this PC and check that nothing is left. Run as administrator.
$TaskName = 'Muster agent'
if ($env:ProgramFiles -and $env:ProgramData) {
    $AppDir = Join-Path $env:ProgramFiles 'Muster'
    $StageDir = Join-Path $env:ProgramFiles 'Muster.staging'
    $DataDir = Join-Path $env:ProgramData 'Muster'
}

function Test-Administrator {
    $me = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    return $me.IsInRole([Security.Principal.SecurityIdentifier]'S-1-5-32-544')
}

# The agent's own processes: its Python, and the helper, which is Windows' PowerShell running our script.
function Select-MusterProcess($Processes) {
    $Processes | Where-Object {
        ($_.ExecutablePath -and $_.ExecutablePath.StartsWith("$AppDir\", [StringComparison]::OrdinalIgnoreCase)) -or
        ($_.CommandLine -and $_.CommandLine.IndexOf("$AppDir\agent\windows\helper.ps1", [StringComparison]::OrdinalIgnoreCase) -ge 0)
    }
}

function Remove-MusterTask {
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($task) {
        $task | Stop-ScheduledTask
        $task | Unregister-ScheduledTask -Confirm:$false
    }
    Select-MusterProcess (Get-CimInstance Win32_Process) |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 1
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) { throw "The task '$TaskName' is still there." }
}

function Uninstall-Muster {
    $ErrorActionPreference = 'Stop'
    if (-not (Test-Administrator)) { throw 'Open PowerShell as administrator and run this again.' }
    Set-Location $env:SystemRoot  # not inside a folder that is about to be removed
    Remove-MusterTask
    $left = @()
    foreach ($folder in $AppDir, $DataDir, $StageDir) {
        if (Test-Path -LiteralPath $folder) {
            # rd removes a link inside the folder without following it.
            & "$env:SystemRoot\System32\cmd.exe" /d /c rd /s /q "$folder"
            if (Test-Path -LiteralPath $folder) { $left += $folder }
        }
    }
    if ($left) { throw "Still there: $($left -join ', ')" }
    Write-Host 'Muster has been removed from this PC. If it still shows on the dashboard, retire or delete it in the dashboard''s Settings.'
    Write-Host 'If you enabled Tailscale unattended mode, it was left unchanged. To turn it off: tailscale set --unattended=false'
}

if (-not $env:MUSTER_NO_RUN) { Uninstall-Muster }
