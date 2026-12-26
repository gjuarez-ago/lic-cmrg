# Programa el autopiloto en Windows (lunes a viernes, 09:00, 13:00 y 16:30, hora de la PC).
# Quitarlo:  .\scripts\programar_autopiloto.ps1 -Quitar
param([switch]$Quitar, [string]$Python = 'C:\CMRG\venv-bases\Scripts\pythonw.exe', [string]$Datos = 'C:\CMRG\bases')
$ErrorActionPreference = 'Stop'
$nombre = 'CMRG Bases Autopiloto'
$vigia = 'CMRG Bases Vigia'
if ($Quitar) {
    foreach ($n in $nombre, $vigia) {
        if (Get-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue) {
            Unregister-ScheduledTask -TaskName $n -Confirm:$false
            Write-Output "Tarea eliminada: $n"
        }
    }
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

# Vigia: a las 18:30 avisa si ninguna pasada termino. Copia fuera del repositorio para que
# siga funcionando aunque el codigo no arranque o se cambie de rama. Si la PC estaba apagada,
# corre al encenderla y revisa el dia habil que falto.
$copia = Join-Path $Datos 'vigia_autopiloto.ps1'
Copy-Item (Join-Path $PSScriptRoot 'vigia_autopiloto.ps1') $copia -Force
$accionV = New-ScheduledTaskAction -Execute "$PSHOME\powershell.exe" -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$copia`" -Datos `"$Datos`""
$horaV = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $dias -At '18:30'
$ajustesV = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 5) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $vigia -Action $accionV -Trigger $horaV -Settings $ajustesV -Principal $usuario -Description 'Avisa si el autopiloto de CMRG no termino hoy.' -Force | Out-Null
Write-Output "Tarea programada: $vigia"
