$ErrorActionPreference = 'Stop'
$taskName = 'TradingMaster-8788-CurveArchive'
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$scriptPath = Join-Path $PSScriptRoot 'archive_curves.py'
$python = (Get-Command python.exe -CommandType Application | Select-Object -First 1).Source
$pythonw = Join-Path (Split-Path $python) 'pythonw.exe'
if (!(Test-Path -LiteralPath $pythonw -PathType Leaf) -or !(Test-Path -LiteralPath $scriptPath -PathType Leaf)) {
    throw 'Missing pythonw.exe or archive_curves.py'
}
$action = New-ScheduledTaskAction -Execute $pythonw -WorkingDirectory $PSScriptRoot -Argument ('-X utf8 "{0}"' -f $scriptPath)
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 40) `
    -RestartCount 2 -RestartInterval (New-TimeSpan -Minutes 10) -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$settings.Priority = 7
$triggers = @('15:10', '16:10') | ForEach-Object {
    New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At $_
}
Register-ScheduledTask -TaskName $taskName -Action $action -Settings $settings -Trigger $triggers `
    -Principal $principal -Description 'Trading Master: archive 09:00-15:00 equity curves and videos locally for seven working days.'
Write-Output "Registered $taskName."
