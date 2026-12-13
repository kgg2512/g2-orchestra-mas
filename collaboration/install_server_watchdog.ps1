$ErrorActionPreference = 'Stop'
$workspaceRoot = Split-Path -Parent $PSScriptRoot
$watchdogPath = Join-Path $PSScriptRoot 'server_watchdog.py'
$pythonWindowless = 'C:\Python314\pythonw.exe'
if (!(Test-Path -LiteralPath $watchdogPath) -or !(Test-Path -LiteralPath $pythonWindowless)) {
    throw 'Required existing Python runtime or watchdog is missing'
}
$task = Get-ScheduledTask -TaskName 'Context Link'
$stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
$backupDir = Join-Path $PSScriptRoot "runs\server-watchdog-install-$stamp"
New-Item -ItemType Directory -Path $backupDir | Out-Null
Export-ScheduledTask -TaskName 'Context Link' | Set-Content -LiteralPath (Join-Path $backupDir 'original.xml') -Encoding utf8
$action = New-ScheduledTaskAction -Execute $pythonWindowless -Argument ('"' + $watchdogPath + '"') -WorkingDirectory $workspaceRoot
$logon = New-ScheduledTaskTrigger -AtLogOn -User $task.Principal.UserId
# Omitted Duration means unlimited repetition in the Task Scheduler schema.
$periodic = New-ScheduledTaskTrigger -Once -At (Get-Date).AddSeconds(10) -RepetitionInterval (New-TimeSpan -Minutes 1)
$settings = $task.Settings
$settings.ExecutionTimeLimit = 'PT2M'
$settings.StartWhenAvailable = $true
$updated = Set-ScheduledTask -TaskName 'Context Link' -Action $action -Trigger @($logon, $periodic) -Settings $settings
Export-ScheduledTask -TaskName 'Context Link' | Set-Content -LiteralPath (Join-Path $backupDir 'installed.xml') -Encoding utf8
[pscustomobject]@{task=$updated.TaskName;backup=$backupDir;interval=$periodic.Repetition.Interval;duration=$periodic.Repetition.Duration;user=$updated.Principal.UserId} | ConvertTo-Json -Compress
