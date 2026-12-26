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
- Las invitaciones a cuando menos tres personas no se descargan: con la cuenta solo se ven si
  CMRG está invitada. Salen en el resumen para pedirlas a mano.
- Adendas: lo completo que sigue vigente se vuelve a mirar cada dos días o antes si cambia su
  estatus o su fecha, con a lo más un tercio del límite diario. Si hay muchos, tarda más.
  Compras MX no publica la fecha de cada archivo: si reemplazan uno con el mismo nombre, no se
  nota. Para bajar todo de nuevo: `cmrg-bases descargar --portal PORTAL --numero NUMERO --forzar`.
- A las 3 horas deja de tomar expedientes nuevos, organiza y avisa.
- A las 18:30 otra tarea, "CMRG Bases Vigia", avisa si ese día ninguna pasada terminó o si la
  última se cortó. Si la PC estaba apagada, avisa al encenderla sobre el día hábil que faltó.
- No resuelve CAPTCHA.

## Activar, correr ahora o quitar

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\programar_autopiloto.ps1
Start-ScheduledTask 'CMRG Bases Autopiloto'
powershell -ExecutionPolicy Bypass -File .\scripts\programar_autopiloto.ps1 -Quitar
```
