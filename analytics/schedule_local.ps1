# Explicit local-only Windows Task Scheduler setup. Run after manual validation.
param(
    [switch]$Fetch,
    [string]$At = "08:00",
    [string]$TaskName = "UniTreeSnapshotCollection",
    [switch]$Install
)
$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$python = (& python -c "import sys; print(sys.executable)").Trim()
if ($LASTEXITCODE -ne 0 -or !(Test-Path $python)) { throw "Cannot resolve Python executable" }
$arguments = "-m analytics.collect"
if ($Fetch) { $arguments += " --fetch" }
$triggerTime = [DateTime]::ParseExact($At, "HH:mm", [Globalization.CultureInfo]::InvariantCulture)
$action = New-ScheduledTaskAction -Execute $python -Argument $arguments -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Daily -At $triggerTime
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable
$principal = New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
if (!$Install) {
    Write-Host "Preview: $TaskName will run $python $arguments at $At daily when logged in. Add -Install to register."
    exit 0
}
if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) { throw "Task already exists; inspect it before replacing." }
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Description "Local UniTree audited capture and Parquet export" | Out-Null
Write-Host "Registered $TaskName. No cloud resources created."
