# Prove that the limited LOCAL SERVICE account can do the Windows agent's job. Temporary tool.
#   As administrator:  -Install -Url <dashboard>   then restart, wait 3 minutes at the sign-in screen,
#   sign in, and as administrator:  -Report        Finally:  -Remove
# It changes: Tailscale unattended mode (left on), one scheduled task and one folder (removed by -Remove).
param(
    [switch]$Install, [switch]$Collect, [switch]$Report, [switch]$Remove, [switch]$AddCounterGroup,
    [string]$Url, [string]$OutFile
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$TaskName = 'Muster probe'
$Folder = Join-Path $env:ProgramData 'MusterProbe'
$Results = Join-Path $Folder 'results'

function Assert-Administrator {
    $me = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    if (-not $me.IsInRole('Administrators')) { throw 'Open PowerShell as administrator and run this again.' }
}

function Read-One([scriptblock]$Block) {
    try {
        $value = & $Block
        if ($null -eq $value -or "$value" -eq '') { return @{ ok = $false; value = 'nothing returned' } }
        return @{ ok = $true; value = "$value" }
    } catch {
        return @{ ok = $false; value = "$($_.Exception.Message)" }
    }
}

function Get-Readings($Dashboard) {
    $readings = [ordered]@{
        cpu = Read-One { 'busy ' + (Get-CimInstance Win32_PerfFormattedData_PerfOS_Processor -Filter "Name='_Total'").PercentProcessorTime + '%' }
        memory = Read-One { 'free KB ' + (Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory }
        gpuEngines = Read-One { $n = @(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine).Count; if ($n) { "rows $n" } }
        gpuMemory = Read-One { $n = @(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUAdapterMemory).Count; if ($n) { "rows $n" } }
        network = Read-One {
            $up = @([Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces() | Where-Object {
                    $_.OperationalStatus -eq 'Up' -and $_.NetworkInterfaceType -ne 'Loopback' })
            if ($up.Count) { "adapters $($up.Count), received $($up[0].GetIPStatistics().BytesReceived)" }
        }
        disk = Read-One { 'free ' + (New-Object IO.DriveInfo $env:SystemDrive).AvailableFreeSpace }
        battery = Read-One { Add-Type -AssemblyName System.Windows.Forms; $p = [Windows.Forms.SystemInformation]::PowerStatus; "$($p.PowerLineStatus), $($p.BatteryChargeStatus), $($p.BatteryLifePercent)" }
        uptime = Read-One { 'booted ' + (Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToString('s') }
        drives = Read-One { (@(Get-CimInstance -Namespace root/Microsoft/Windows/Storage -ClassName MSFT_PhysicalDisk) | ForEach-Object { $_.FriendlyName }) -join ', ' }
        serial = Read-One { if ((Get-CimInstance Win32_BIOS).SerialNumber) { 'present' } }
    }
    if ($Dashboard) {
        $readings.dashboard = Read-One {
            $status = (Invoke-WebRequest -UseBasicParsing -Uri ($Dashboard.TrimEnd('/') + '/install.sh') -TimeoutSec 15).StatusCode
            if ($status -eq 200) { 'HTTP 200' }
        }
    }
    return $readings
}

function Write-Line($Path, $Dashboard) {
    $line = [ordered]@{
        time = (Get-Date).ToString('s')
        account = [Security.Principal.WindowsIdentity]::GetCurrent().Name
        signedIn = [bool](Get-Process -Name explorer -ErrorAction SilentlyContinue)
        readings = Get-Readings $Dashboard
    }
    Add-Content -Path $Path -Value ($line | ConvertTo-Json -Depth 4 -Compress) -Encoding UTF8
}

function Install-Probe {
    Assert-Administrator
    if (-not $Url) { throw 'Give the dashboard address with -Url.' }
    if (Test-Path $Folder) { throw "$Folder already exists. Run -Remove first." }
    New-Item -ItemType Directory -Path $Results | Out-Null
    # Only administrators may change the script that the task runs; LOCAL SERVICE writes results only.
    & icacls $Folder /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-19:(OI)(CI)RX' | Out-Null
    if ($LASTEXITCODE) { throw 'Could not set permissions.' }
    & icacls $Results /grant '*S-1-5-19:(OI)(CI)M' | Out-Null
    if ($LASTEXITCODE) { throw 'Could not set permissions.' }
    Copy-Item -LiteralPath $PSCommandPath -Destination (Join-Path $Folder 'probe.ps1')
    Set-Content -Path (Join-Path $Folder 'url.txt') -Value $Url -Encoding UTF8

    & tailscale set --unattended
    if ($LASTEXITCODE) { throw 'Could not turn on Tailscale unattended mode.' }
    Write-Host 'Tailscale unattended mode is now on.'

    $script = Join-Path $Folder 'probe.ps1'
    $action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" `
        -Argument "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$script`" -Collect"
    $startup = New-ScheduledTaskTrigger -AtStartup
    $startup.Repetition = (New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 1) `
            -RepetitionDuration (New-TimeSpan -Minutes 30)).Repetition
    $safety = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(5) -RepetitionInterval (New-TimeSpan -Minutes 5)
    $principal = New-ScheduledTaskPrincipal -UserId 'NT AUTHORITY\LOCAL SERVICE' -LogonType ServiceAccount
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 2)
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $startup, $safety -Principal $principal -Settings $settings | Out-Null
    Start-ScheduledTask -TaskName $TaskName
    Write-Host 'Installed. Restart, wait 3 minutes at the sign-in screen, sign in, then run this with -Report.'
}

function Show-Report {
    Assert-Administrator
    $path = Join-Path $Results 'results.jsonl'
    if (-not (Test-Path $path)) { throw 'No results yet. The task has not run.' }
    $lines = @(Get-Content -Path $path -Encoding UTF8 | ForEach-Object { $_ | ConvertFrom-Json })
    Write-Host "$($lines.Count) runs, as $(($lines.account | Sort-Object -Unique) -join ', ')"
    $before = @($lines | Where-Object { -not $_.signedIn })
    if (-not $before.Count) {
        Write-Host 'FAIL: no run happened before sign-in.'
    } else {
        Write-Host "Runs before sign-in: $($before.Count), from $($before[0].time) to $($before[-1].time)"
        Write-Host "Latest boot seen: $($before[-1].readings.uptime.value)"
    }
    $set = if ($before.Count) { $before } else { $lines }
    foreach ($name in $set[0].readings.PSObject.Properties.Name) {
        $all = @($set | ForEach-Object { $_.readings.$name })
        $good = @($all | Where-Object { $_.ok })
        $bad = @($all | Where-Object { -not $_.ok })
        $detail = if ($good.Count) { $good[-1].value } else { $bad[-1].value }
        Write-Host ('{0,-11} {1}/{2} ok  {3}' -f $name, $good.Count, $all.Count, $detail)
    }
}

function Add-Group {
    Assert-Administrator
    # Performance Monitor Users. Only needed if the GPU readings were refused.
    Add-LocalGroupMember -SID 'S-1-5-32-558' -Member 'NT AUTHORITY\LOCAL SERVICE'
    Set-Content -Path (Join-Path $Folder 'group-added.txt') -Value 'yes'
    Write-Host 'Added. Restart and repeat the test.'
}

function Remove-Probe {
    Assert-Administrator
    Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue | Unregister-ScheduledTask -Confirm:$false
    if (Test-Path (Join-Path $Folder 'group-added.txt')) {
        Remove-LocalGroupMember -SID 'S-1-5-32-558' -Member 'NT AUTHORITY\LOCAL SERVICE'
    }
    if (Test-Path $Folder) { Remove-Item -LiteralPath $Folder -Recurse -Force }
    Write-Host 'Removed. Tailscale unattended mode is still on; to turn it off: tailscale set --unattended=false'
}

if ($Install) { Install-Probe }
elseif ($Report) { Show-Report }
elseif ($Remove) { Remove-Probe }
elseif ($AddCounterGroup) { Add-Group }
elseif ($Collect) {
    if (-not $OutFile) {
        $OutFile = Join-Path $Results 'results.jsonl'
        $saved = Join-Path $Folder 'url.txt'
        if (-not $Url -and (Test-Path $saved)) { $Url = (Get-Content $saved -TotalCount 1).Trim() }
    }
    Write-Line $OutFile $Url
} else { Write-Host 'Use -Install -Url <dashboard>, -Report, -AddCounterGroup or -Remove.' }
