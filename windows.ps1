param([ValidateSet('install','uninstall')][string]$Action = 'install',
      [string]$Interpreter = (Get-Command python).Source)
$ErrorActionPreference = 'Stop'
$taskName = 'CodexEngineeringWorkbench'
if ($Action -eq 'uninstall') {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
    exit
}
$pythonWindowless = Join-Path (Split-Path $Interpreter) 'pythonw.exe'
if (!(Test-Path -LiteralPath $pythonWindowless)) { throw 'pythonw.exe is required' }
$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$entry = New-ScheduledTaskAction -Execute $pythonWindowless -Argument '-m workbench serve' -WorkingDirectory $PSScriptRoot
$onLogin = New-ScheduledTaskTrigger -AtLogOn -User $identity
$options = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 100 -RestartInterval (New-TimeSpan -Minutes 1)
$principal = New-ScheduledTaskPrincipal -UserId $identity -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $taskName -Action $entry -Trigger $onLogin -Settings $options -Principal $principal -Force | Out-Null
Start-ScheduledTask -TaskName $taskName
Get-ScheduledTask -TaskName $taskName | Select-Object TaskName,State
