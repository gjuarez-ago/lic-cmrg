# Avisa si el día revisado ninguna pasada del autopiloto terminó o si la última se cortó.
# No depende de Python ni de la rama de git: programar_autopiloto.ps1 lo copia a la carpeta de datos.
param([string]$Datos = 'C:\CMRG\bases', [switch]$SinAviso, [datetime]$Ahora = (Get-Date))
$tarea = 'CMRG Bases Autopiloto'
if ((Get-ScheduledTask -TaskName $tarea -ErrorAction SilentlyContinue).State -eq 'Running') { 'EN_CURSO'; return }
# Día que toca revisar: hoy desde las 18:30; si corre tarde (la PC estaba apagada), el hábil anterior.
$dia = $Ahora.Date
if ($Ahora.TimeOfDay -lt [timespan]'18:30') { $dia = $dia.AddDays(-1) }
while ($dia.DayOfWeek -in 'Saturday', 'Sunday') { $dia = $dia.AddDays(-1) }
$cuando = if ($dia -eq $Ahora.Date) { 'Hoy' } else { 'El ' + $dia.ToString('dd/MM/yyyy', [cultureinfo]::InvariantCulture) }
$resumen = Join-Path $Datos 'autopiloto_ultimo.txt'
$texto = $null
if (Test-Path (Join-Path $Datos 'autopiloto_en_curso.txt')) {
    $texto = 'La última pasada se cortó antes de terminar. La siguiente retoma lo pendiente.'
} elseif (-not (Test-Path $resumen) -or (Get-Item $resumen).LastWriteTime.Date -lt $dia) {
    $codigo = (Get-ScheduledTaskInfo -TaskName $tarea -ErrorAction SilentlyContinue).LastTaskResult
    $texto = "$cuando no terminó ninguna pasada (código $codigo). Puede que el programa no esté arrancando."
}
if (-not $texto) { 'BIEN'; return }
$texto
if ($SinAviso) { return }
[void][Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$x = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$t = $x.GetElementsByTagName('text')
[void]$t.Item(0).AppendChild($x.CreateTextNode('CMRG Bases: el autopiloto falló'))
[void]$t.Item(1).AppendChild($x.CreateTextNode($texto))
$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($x))
