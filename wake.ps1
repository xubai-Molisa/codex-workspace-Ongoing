param(
    [Parameter(Mandatory)][ValidateSet('arm','clear')][string]$Action,
    [long]$At = 0,
    [string]$Interpreter = (Get-Command python).Source,
    [switch]$Test
)
$ErrorActionPreference = 'Stop'
$name = if ($Test) { 'CodexEngineeringWorkbenchWakeTest' } else { 'CodexEngineeringWorkbenchWake' }
if ($Action -eq 'clear') {
    if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $name -Confirm:$false
    }
    exit
}
$when = [DateTimeOffset]::FromUnixTimeSeconds($At).LocalDateTime
if ($when -le [datetime]::Now) { throw 'Reset deadline has already passed' }
$pythonw = Join-Path (Split-Path $Interpreter) 'pythonw.exe'
if (!(Test-Path -LiteralPath $pythonw)) { throw 'Missing pythonw.exe' }
$arguments = if ($Test) { '-m workbench wake-test' } else { '-m workbench wake-check' }
$entry = New-ScheduledTaskAction -Execute $pythonw -Argument $arguments -WorkingDirectory $PSScriptRoot
$trigger = New-ScheduledTaskTrigger -Once -At $when
$settings = New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 3) -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $name -Action $entry -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
