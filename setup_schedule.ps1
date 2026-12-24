# Schedules scheduled.py every three hours for the signed-in user.
# Dry runs by default. -Live writes to Notion. -Remove deletes the schedule.
param([switch]$Live, [switch]$Remove)
$ErrorActionPreference = "Stop"
$name = "Society Tracker"

if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false
    Write-Host "Schedule removed."
    return
}

$python = Join-Path $PSScriptRoot ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $python)) { throw "Cannot find $python. Create the .venv first (see README)." }

$arguments = '"' + (Join-Path $PSScriptRoot "scheduled.py") + '"'
if ($Live) { $arguments += " --live" }
$action = New-ScheduledTaskAction -Execute $python -Argument $arguments -WorkingDirectory $PSScriptRoot

$triggers = foreach ($hour in 2, 5, 8, 11, 14, 17, 20, 23) {
    $start = (Get-Date).Date.AddHours($hour)
    $trigger = New-ScheduledTaskTrigger -Daily -At $start
    # No UTC offset, so run times stay the same when the clocks change.
    $trigger.StartBoundary = $start.ToString("yyyy-MM-ddTHH:mm:ss")
    $trigger
}

$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 45)
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $name -Action $action -Trigger $triggers -Settings $settings -Principal $principal -Force | Out-Null
$mode = if ($Live) { "LIVE (writes to Notion)" } else { "dry run (no Notion writes)" }
Write-Host "Scheduled every three hours. Mode: $mode"
Write-Host "Next run: $((Get-ScheduledTaskInfo -TaskName $name).NextRunTime)"
