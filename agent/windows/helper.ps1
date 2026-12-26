# Readings for the Muster agent, printed as JSON in UTF-8. Read-only.
#   -ParentId <n>    one line of GPU and network readings every 5 s, until process n ends
#   -Once hardware   fixed facts about this PC. Serial numbers and hardware IDs are not read.
param([int]$ParentId, [string]$Once)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try { [Console]::OutputEncoding = New-Object Text.UTF8Encoding $false } catch {}

function Write-Json($Value) {
    [Console]::Out.WriteLine((ConvertTo-Json -InputObject $Value -Depth 5 -Compress))
    [Console]::Out.Flush()
}

# A query that fails leaves its value out; the others still arrive.
function Read-Part([scriptblock]$Block) {
    try { & $Block } catch { $null }
}

function Get-Gpu {
    $engines = @(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine |
            Where-Object { $_.UtilizationPercentage -gt 0 -or $_.Name -like '*_eng_0_*' } |
            Select-Object Name, UtilizationPercentage)
    $memory = @(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUAdapterMemory |
            Select-Object Name, DedicatedUsage, SharedUsage)
    @{ engines = $engines; memory = $memory }
}

function Get-Adapters {
    foreach ($adapter in [Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces()) {
        if ($adapter.OperationalStatus -ne 'Up' -or $adapter.NetworkInterfaceType -eq 'Loopback') { continue }
        $address = $adapter.GetIPProperties().UnicastAddresses |
            Where-Object { $_.Address.AddressFamily -eq 'InterNetwork' } | Select-Object -First 1
        if (-not $address) { continue }
        $bytes = $adapter.GetIPStatistics()
        @{ name = $adapter.Name; ip = $address.Address.ToString()
            received = $bytes.BytesReceived; sent = $bytes.BytesSent }
    }
}

function Get-Hardware {
    $system = Read-Part { Get-CimInstance Win32_ComputerSystem }
    $processors = @(Read-Part { Get-CimInstance Win32_Processor })
    $windows = Read-Part { Get-CimInstance Win32_OperatingSystem }
    $release = Read-Part { Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion' }
    $graphics = @(Read-Part { Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name } })
    $drives = @(Read-Part {
            Get-CimInstance -Namespace root/Microsoft/Windows/Storage -ClassName MSFT_PhysicalDisk |
                ForEach-Object { @{ name = $_.FriendlyName; size = $_.Size; health = $_.HealthStatus } }
        })
    $build = $null
    if ($windows) {
        $build = "$($windows.BuildNumber)"
        if ($null -ne $release.UBR) { $build = "$build.$($release.UBR)" }
    }
    @{
        maker = $system.Manufacturer; model = $system.Model; memory = $system.TotalPhysicalMemory
        chip = $(if ($processors.Count) { $processors[0].Name })
        cores = ($processors | Measure-Object NumberOfCores -Sum).Sum
        threads = ($processors | Measure-Object NumberOfLogicalProcessors -Sum).Sum
        os = $windows.Caption; version = $release.DisplayVersion; build = $build
        arch = [Environment]::GetEnvironmentVariable('PROCESSOR_ARCHITECTURE', 'Machine')
        graphics = @($graphics | Where-Object { $_ }); drives = @($drives | Where-Object { $_ })
    }
}

if ($Once -eq 'hardware') {
    Write-Json (Get-Hardware)
    exit 0
}

while (Get-Process -Id $ParentId -ErrorAction SilentlyContinue) {
    $watch = [Diagnostics.Stopwatch]::StartNew()
    $line = @{ at = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000 }
    $gpu = Read-Part { Get-Gpu }
    if ($gpu) { $line.gpu = $gpu }
    $network = Read-Part { , @(Get-Adapters) }
    if ($null -ne $network) { $line.network = $network }
    Write-Json $line
    Start-Sleep -Milliseconds ([Math]::Max(1000, 5000 - $watch.ElapsedMilliseconds))
}
exit 0
