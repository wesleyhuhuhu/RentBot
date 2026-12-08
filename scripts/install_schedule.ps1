# Registers two Windows scheduled tasks for the current user:
#   "RentBot Search"    - every 6 hours starting 12:00 AM (12am, 6am, 12pm, 6pm), wakes the PC if asleep
#   "RentBot Dashboard" - starts the dashboard (http://localhost:8765) when you log in
# Run from the RentBot folder:  powershell -ExecutionPolicy Bypass -File scripts\install_schedule.ps1
# Remove later with:            powershell -ExecutionPolicy Bypass -File scripts\install_schedule.ps1 -Remove

param([switch]$Remove)

$Root = Split-Path -Parent $PSScriptRoot
$Py   = Join-Path $Root ".venv\Scripts\python.exe"
$PyW  = Join-Path $Root ".venv\Scripts\pythonw.exe"

if ($Remove) {
    Unregister-ScheduledTask -TaskName "RentBot Search" -Confirm:$false -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName "RentBot Dashboard" -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Removed RentBot scheduled tasks."
    exit 0
}

if (-not (Test-Path $Py)) { Write-Error "No .venv found - run setup.bat first."; exit 1 }

# Every 6 hours from midnight: a daily trigger at 00:00 that repeats every 6h for 1 day.
$trigger = New-ScheduledTaskTrigger -Daily -At "00:00"
$rep = (New-ScheduledTaskTrigger -Once -At "00:00" -RepetitionInterval (New-TimeSpan -Hours 6) -RepetitionDuration (New-TimeSpan -Days 1)).Repetition
$trigger.Repetition = $rep

$settings = New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 2) -MultipleInstances IgnoreNew

# Runs only while you're logged in, so the browser can use your saved sign-ins.
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

$search = New-ScheduledTaskAction -Execute $PyW -Argument "-m rentbot.run" -WorkingDirectory $Root
Register-ScheduledTask -TaskName "RentBot Search" -Trigger $trigger -Action $search -Settings $settings `
    -Principal $principal -Description "Searches SB rentals every 6 hours" -Force | Out-Null

$dash = New-ScheduledTaskAction -Execute $PyW -Argument "-m rentbot.server" -WorkingDirectory $Root
$logon = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$dashSettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName "RentBot Dashboard" -Trigger $logon -Action $dash -Settings $dashSettings `
    -Principal $principal -Description "RentBot dashboard at http://localhost:8765" -Force | Out-Null
Start-ScheduledTask -TaskName "RentBot Dashboard"

$next = (Get-ScheduledTaskInfo -TaskName "RentBot Search").NextRunTime
Write-Host "Installed. Next search: $next. Dashboard: http://localhost:8765"
