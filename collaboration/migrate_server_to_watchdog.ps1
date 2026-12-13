$ErrorActionPreference = 'Stop'
$receiptDir = Join-Path $PSScriptRoot 'runs\server-watchdog-install-20261001T122734Z'
if (!(Test-Path -LiteralPath (Join-Path $receiptDir 'context-link.pre-migration.db'))) {
    throw 'Database backup required before migration'
}
$before = Invoke-RestMethod 'http://127.0.0.1:8765/health' -TimeoutSec 10
if (!$before.ok -or !$before.chain.ok) { throw 'Existing server is not healthy' }
$listener = @(Get-NetTCPConnection -LocalPort 8765 -State Listen)
if ($listener.Count -ne 1 -or $listener[0].LocalAddress -ne '127.0.0.1') { throw 'Unexpected listener' }
$serverId = $listener[0].OwningProcess
$serverProcess = Get-CimInstance Win32_Process -Filter "ProcessId=$serverId"
if ($serverProcess.ExecutablePath -ne 'C:\Python314\python.exe' -or $serverProcess.CommandLine -notmatch '\s-m\s+context_link\s+serve\s*$') {
    throw 'Refusing to stop an unexpected process'
}
# This is a controlled migration after isolated recovery tests, not a production
# failure-path test. Stop only the verified existing Context Link server.
Stop-Process -Id $serverId -ErrorAction Stop
Start-ScheduledTask -TaskName 'Context Link'
$deadline = (Get-Date).AddSeconds(45)
$after = $null
while ((Get-Date) -lt $deadline) {
    try {
        $after = Invoke-RestMethod 'http://127.0.0.1:8765/health' -TimeoutSec 5
        if ($after.ok -and $after.chain.ok) { break }
    } catch { }
    Start-Sleep -Milliseconds 250
}
if (!$after -or !$after.ok -or !$after.chain.ok) { throw 'Migration did not reach healthy state; inspect watchdog logs' }
if ($after.chain.record_count -lt $before.chain.record_count) { throw 'Record count decreased' }
$newId = (Get-NetTCPConnection -LocalPort 8765 -State Listen).OwningProcess
$receipt = [pscustomobject]@{before_pid=$serverId;after_pid=$newId;before_records=$before.chain.record_count;after_records=$after.chain.record_count;chain_valid=$after.chain.ok;relay_enabled=$after.relay_enabled;finished_at=(Get-Date).ToUniversalTime().ToString('o')}
$receipt | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $receiptDir 'migration-receipt.json') -Encoding utf8
$receipt | ConvertTo-Json -Compress
