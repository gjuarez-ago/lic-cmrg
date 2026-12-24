# Autopiloto

Corre solo de lunes a viernes a las 09:00, 13:00 y 16:30: busca licitaciones vigentes en
Compras MX y CFE para las unidades activas, las descarga empezando por las que abren antes,
organiza las carpetas y el índice de Excel, y avisa en Windows.

La PC debe estar encendida y con la sesión de Windows abierta. Si estaba apagada a esa hora,
corre al encenderla. Mientras trabaja, el autopiloto evita que la PC se duerma y deja la
pantalla encendida; cerrar la tapa o suspenderla a mano sí lo interrumpe. Compras MX abre una ventana de navegador: no la cierres.

## Lo único que hace una persona

Cuando el aviso diga que falta la sesión o que caducó, doble clic en
`scripts\iniciar_sesion_comprasmx.cmd`: entra con la cuenta y cierra la ventana. Los
expedientes pendientes se reanudan solos.

## Dónde ver qué pasó

- `C:\CMRG\bases\autopiloto_ultimo.txt`: resumen de la última pasada.
- `C:\CMRG\bases\indice_expedientes.xlsx`: todos los expedientes.
- `cmrg-bases estado --detalle`: cola y errores.

## Reglas

- Compras MX: máximo 15 expedientes al día, de lunes a viernes de 08:00 a 19:00
  (`config/portales/comprasmx.yaml`).
- Un expediente que falló se vuelve a intentar al día siguiente.
- Se retira de la cola lo que encontró la búsqueda y cuya apertura ya pasó. Lo capturado con
  `descargar` o con URL no se toca.
- Lo que ya está completo no se vuelve a revisar: las adendas posteriores se piden con
  `cmrg-bases descargar --portal PORTAL --numero NUMERO`.
- No resuelve CAPTCHA.

## Activar, correr ahora o quitar

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\programar_autopiloto.ps1
Start-ScheduledTask 'CMRG Bases Autopiloto'
powershell -ExecutionPolicy Bypass -File .\scripts\programar_autopiloto.ps1 -Quitar
```
