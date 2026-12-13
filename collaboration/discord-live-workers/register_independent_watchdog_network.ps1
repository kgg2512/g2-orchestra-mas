[Console]::OutputEncoding=[Text.Encoding]::UTF8
$ErrorActionPreference='Stop'
$name='Graper-Discord-Independent-Worker-Watchdog'
$task=Get-ScheduledTask -TaskName $name
$orig=Export-ScheduledTask -TaskName $name -TaskPath $task.TaskPath
$backup=Join-Path $env:TEMP ('Graper-Watchdog-before-'+(Get-Date -Format yyyyMMdd-HHmmss)+'.xml')
Set-Content -LiteralPath $backup -Value $orig -Encoding Unicode
[xml]$doc=$orig
$uri=$doc.DocumentElement.NamespaceURI
$ns=[Xml.XmlNamespaceManager]::new($doc.NameTable);$ns.AddNamespace('t',$uri)
$triggers=$doc.SelectSingleNode('/t:Task/t:Triggers',$ns)
$sub='<QueryList><Query Id="0" Path="Microsoft-Windows-NetworkProfile/Operational"><Select Path="Microsoft-Windows-NetworkProfile/Operational">*[System[Provider[@Name="Microsoft-Windows-NetworkProfile"] and (EventID=10000)]]</Select></Query></QueryList>'
if(-not @($triggers.ChildNodes | Where-Object {$_.LocalName -eq 'EventTrigger' -and $_.InnerText -match 'EventID=10000'}).Count){
  $tr=$doc.CreateElement('EventTrigger',$uri)
  $enabled=$doc.CreateElement('Enabled',$uri);$enabled.InnerText='true';[void]$tr.AppendChild($enabled)
  $subscription=$doc.CreateElement('Subscription',$uri);$subscription.InnerText=$sub;[void]$tr.AppendChild($subscription)
  [void]$triggers.AppendChild($tr)
}
$settings=$doc.SelectSingleNode('/t:Task/t:Settings',$ns)
$policy=$settings.SelectSingleNode('t:MultipleInstancesPolicy',$ns)
if($policy){$policy.InnerText='IgnoreNew'}
$settings.SelectSingleNode('t:ExecutionTimeLimit',$ns).InnerText='PT0S'
Register-ScheduledTask -TaskName $name -TaskPath $task.TaskPath -Xml $doc.OuterXml -Force | Out-Null
$t=Get-ScheduledTask -TaskName $name -TaskPath $task.TaskPath
$t.Triggers | Select-Object @{n='Type';e={$_.CimClass.CimClassName}},Enabled | ft
"MultipleInstances=$($t.Settings.MultipleInstances) ExecutionTimeLimit=$($t.Settings.ExecutionTimeLimit)"

