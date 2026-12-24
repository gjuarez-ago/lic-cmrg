# Programa el autopiloto en Windows (lunes a viernes, 09:00, 13:00 y 16:30, hora de la PC).
# Quitarlo:  .\scripts\programar_autopiloto.ps1 -Quitar
param([switch]$Quitar, [string]$Python = 'C:\CMRG\venv-bases\Scripts\pythonw.exe')
$ErrorActionPreference = 'Stop'
$nombre = 'CMRG Bases Autopiloto'
if ($Quitar) {
    Unregister-ScheduledTask -TaskName $nombre -Confirm:$false
    Write-Output "Tarea eliminada: $nombre"
    return
}
if (-not (Test-Path $Python)) { throw "No existe $Python" }
$raiz = Split-Path $PSScriptRoot -Parent
$dias = 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday'
$accion = New-ScheduledTaskAction -Execute $Python -Argument '-m cmrg_bases.cli autopiloto' -WorkingDirectory $raiz
$horas = '09:00', '13:00', '16:30' | ForEach-Object { New-ScheduledTaskTrigger -Weekly -DaysOfWeek $dias -At $_ }
# StartWhenAvailable: si la PC estaba apagada, corre al encenderla. IgnoreNew: nunca dos a la vez.
$ajustes = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 4) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
# Interactive: Compras MX usa ventana visible, asi que necesita la sesion de Windows abierta.
$usuario = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $nombre -Action $accion -Trigger $horas -Settings $ajustes -Principal $usuario -Description 'Busca, descarga y organiza bases de licitacion de CMRG.' -Force | Out-Null
Write-Output "Tarea programada: $nombre"
