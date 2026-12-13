[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$Python, [switch]$Once)
$ErrorActionPreference='Stop'
$scriptPath=Join-Path $PSScriptRoot 'independent_discord_bots.py'
$state=Join-Path $PSScriptRoot 'state'
$logPath=Join-Path $state 'independent-watchdog.log'
$scriptRx=[Regex]::Escape($scriptPath)
$mx=[Threading.Mutex]::new($false,'Local\GraperDiscordIndependentWatchdog-20261211')
$owned=$false
$backoff=@{Charlie=0; Delta=0; Alpha=0}
$next=@{Charlie=[DateTime]::MinValue; Delta=[DateTime]::MinValue; Alpha=[DateTime]::MinValue}
$alerted=@{Charlie=[DateTime]::MinValue; Delta=[DateTime]::MinValue; Alpha=[DateTime]::MinValue}
function Write-Alert([string]$bot,[string]$reason) {
    $utc=[DateTime]::UtcNow
    if(($utc-$alerted[$bot]).TotalSeconds -lt 300){return}
    $alerted[$bot]=$utc
    Write-Result "ALERT $bot $reason"
    @{worker=$bot; reason=$reason; utc=$utc.ToString('o')} | ConvertTo-Json -Compress |
        Set-Content -LiteralPath (Join-Path $state "independent-alert-$bot.json") -Encoding UTF8
    try {
        $source='GraperDiscordWatchdog'
        if([Diagnostics.EventLog]::SourceExists($source)){
            Write-EventLog -LogName Application -Source $source -EventId 430 -EntryType Error -Message "$bot Discord worker recovery failed: $reason"
        } else {
            $message="Graper Labs: Discord $bot worker recovery failed ($reason)."
            Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\msg.exe') -ArgumentList @([string](Get-Process -Id $PID).SessionId,'/TIME:15',$message) -WindowStyle Hidden
        }
    } catch { Write-Result "alert_ui_unavailable $bot" }
}
function Write-Result([string]$message) {
    Add-Content -LiteralPath $logPath -Encoding UTF8 -Value ('{0:o} {1}' -f [DateTime]::UtcNow,$message)
}
try {
    try {$owned=$mx.WaitOne(0)} catch [Threading.AbandonedMutexException] {$owned=$true}
    if(!$owned){return}
    # Discover exact matching processes once; after that WMI cannot delay crash detection.
    $tracked=@{}
    $boot=@{Charlie=[DateTime]::MinValue; Delta=[DateTime]::MinValue; Alpha=[DateTime]::MinValue}
    $initial=@(Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" -ErrorAction Stop)
    foreach($bot in @('Charlie','Delta','Alpha')){
        $prior=$initial | Where-Object {$_.CommandLine -match "$scriptRx\W+\s*run\s+$bot(?:\s|$)"} | Select-Object -First 1
        if($prior){$p=Get-Process -Id $prior.ProcessId -ErrorAction SilentlyContinue; if($p){$tracked[$bot]=$p.Id;$boot[$bot]=$p.StartTime}}
    }
    do {
        try {
            if(!(Test-Path -LiteralPath (Join-Path $state 'operator-stop'))){
                foreach($bot in @('Charlie','Delta','Alpha')){
                    if(Test-Path -LiteralPath (Join-Path $state "independent-$bot.stop")){continue}
                    $proc=$null
                    if($tracked.ContainsKey($bot)){
                        $candidate=Get-Process -Id $tracked[$bot] -ErrorAction SilentlyContinue
                        if($candidate -and $candidate.StartTime -eq $boot[$bot]){$proc=$candidate}
                    }
                    if($proc){
                        $age=([DateTime]::Now-$proc.StartTime).TotalSeconds
                        $beat=$null
                        try {$beat=Get-Content -LiteralPath (Join-Path $state "receiver-heartbeat-$bot-loop.json") -Raw -ErrorAction Stop | ConvertFrom-Json} catch {}
                        $limit=24
                        if($beat -and $beat.pid -eq $proc.Id){
                            $age=([DateTimeOffset]::UtcNow-[DateTimeOffset]::Parse($beat.last_poll_at_utc)).TotalSeconds
                            # Bounded official quota mutex wait plus signed provider probe; ordinary polling remains 24s.
                            if($beat.state -eq 'busy'){$limit=180}
                            if($beat.state -eq 'model'){$limit=125}
                        }
                        if($age -le $limit){
                            if($beat -and $beat.pid -eq $proc.Id){$backoff[$bot]=0;$next[$bot]=[DateTime]::MinValue}
                            continue
                        }
                        Write-Result "stale_restart $bot PID=$($proc.Id) age=$([int]$age)"
                        try {$proc.Kill(); if(!$proc.WaitForExit(2500)){throw 'termination_timeout'}} catch {Write-Alert $bot 'stale_process_stop_failed'; continue}
                    }
                    $now=[DateTime]::UtcNow
                    if($now -lt $next[$bot]){continue}
                    $backoff[$bot]=[Math]::Min(5,$backoff[$bot]+1)
                    $delay=[int][Math]::Min(20,[Math]::Pow(2,$backoff[$bot]+1))
                    $next[$bot]=$now.AddSeconds($delay)
                    if($backoff[$bot] -ge 3){Write-Alert $bot 'repeated_start_or_liveness_failure'}
                    try {
                        Push-Location -LiteralPath $PSScriptRoot
                        try {$result=& $Python -B $scriptPath start $bot 2>&1 | Out-String; $code=$LASTEXITCODE} finally {Pop-Location}
                        if($code -eq 0 -and $result -match 'not yet confirmed ([0-9]+)') {
                            $workerPid=[int]$Matches[1]
                            $spawned=Get-Process -Id $workerPid -ErrorAction SilentlyContinue
                            if($spawned){$tracked[$bot]=$workerPid;$boot[$bot]=$spawned.StartTime}
                            Write-Result "started $bot PID=$workerPid"
                        } else {Write-Result "start_unconfirmed $bot exit=$code"}
                    } catch {Write-Result "start_exception $bot type=$($_.Exception.GetType().Name)"}
                }
            }
        } catch {Write-Result "watchdog_check_failed type=$($_.Exception.GetType().Name)"}
        if(!$Once){Start-Sleep -Seconds 3}
    } while(!$Once)
} finally {
    if($owned){$mx.ReleaseMutex()}
    $mx.Dispose()
}
