$ErrorActionPreference = 'Stop'
$taskName = 'TradingMaster-8788'
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$scriptPath = Join-Path $PSScriptRoot 'run_service.py'
$python = (Get-Command python.exe -CommandType Application | Select-Object -First 1).Source
$pythonw = Join-Path (Split-Path $python) 'pythonw.exe'
if (!(Test-Path -LiteralPath $pythonw -PathType Leaf) -or !(Test-Path -LiteralPath $scriptPath -PathType Leaf)) {
    throw 'Missing pythonw.exe or run_service.py'
}
$action = New-ScheduledTaskAction -Execute $pythonw -WorkingDirectory $PSScriptRoot -Argument ('-X utf8 "{0}"' -f $scriptPath)
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 10 -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$settings.Priority = 5
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
Register-ScheduledTask -TaskName $taskName -Action $action -Settings $settings -Trigger $trigger `
    -Principal $principal -Description 'Local simulation only. Trading Master dashboard on 127.0.0.1:8788.'
Write-Output "Registered $taskName. Start with Start-ScheduledTask -TaskName $taskName"
