# Autopiloto

Corre solo de lunes a viernes a las 09:00: busca licitaciones vigentes en
Compras MX y CFE para las unidades activas, las descarga empezando por las que abren antes,
organiza las carpetas y el índice de Excel, y avisa en Windows.

La PC debe estar encendida y con la sesión de Windows abierta. Si estaba apagada a esa hora,
corre al encenderla. Mientras trabaja, el autopiloto evita que la PC se duerma y deja la
pantalla encendida; cerrar la tapa o suspenderla a mano sí lo interrumpe. Compras MX abre una ventana de navegador: no la cierres.

## Lo único que hace una persona

La sesión de Compras MX suele amanecer caducada. En el visor (http://127.0.0.1:8086), abre
**Perfil**, pulsa **Conectar**, entra con la cuenta en la ventana del portal y ciérrala. Al
terminar, el autopiloto corre solo; si ya había una pasada en marcha, espera a que acabe. Sin el
visor: doble clic en `scripts\iniciar_sesion_comprasmx.cmd`, que hace lo mismo.

La contraseña no se guarda en ningún lado. La sesión queda en la PC, cifrada con Windows: solo la
abre el usuario que entró. Si se cierra la ventana sin haber entrado, no se cambia nada.

## Dónde ver qué pasó

- `C:\CMRG\bases\autopiloto_ultimo.txt`: resumen de la última pasada.
- `C:\CMRG\bases\indice_expedientes.xlsx`: todos los expedientes.
- `cmrg-bases estado --detalle`: cola y errores.

## Requisitos de las bases

Después de descargar, la pasada lee las bases nuevas o que cambiaron y guarda qué piden: capital,
experiencia, contratos, REPSE, permisos, garantía, anticipo, precio máximo, plazo, visita y forma de
evaluar. El visor lo muestra en la ficha con su cita y su página.

- Las hojas escaneadas se leen con el OCR de Windows, en esta PC; no se manda nada a internet.
- Los montos escaneados solo se dan si la cantidad con letra se lee bien. Si no, se muestra la cita.
- CFE publica en su portal la hora de apertura, y las ofertas suelen cerrar antes. Si las bases dan la
  hora límite para ofertar y es del mismo día, se usa esa; si no, se muestra la del portal con un aviso.
- Son reglas de texto: "No lo encontré" no significa que no lo pidan. Las aclaraciones se señalan,
  pero hay que leerlas: pueden cambiar un requisito.
- `cmrg-bases requisitos` lo corre a mano; `--numero X` lee uno aunque haya vencido y `--forzar`
  repite todo. Lo ya leído queda en `C:\CMRG\bases\textos` y se puede borrar.

## Copia en Cloudflare R2

1. En Cloudflare crea un bucket **privado** y un token de R2 con permiso *Object Read & Write*
   limitado a ese bucket.
2. Doble clic en `scripts\configurar_r2.cmd`: pide los datos, los prueba, los guarda cifrados con
   Windows y hace la primera subida. Si se corta, vuelve a correr `cmrg-bases r2-subir`.

Después, cada pasada sube lo nuevo y el resumen dice cuántos archivos están en R2. Cada archivo se
comprueba antes de subir, al recibirlo R2 y en la lista final. Nunca se borra nada en R2.

- `blobs/`: los originales, con la misma ruta que en `C:\CMRG\bases\blobs`.
- `respaldos/AAAA-MM-DD/`: copia diaria de las bases de cmrg-bases y de decisiones del visor.
- No se suben la sesión de Compras MX ni las llaves.

## Licitaciones que te interesan (Claude por MCP)

Claude guarda búsquedas con criterios (palabras, estado, días para preparar, capital, experiencia, contratos,
precio, REPSE, anticipo) y cada pasada avisa de las nuevas que cumplen o que falta confirmar.

1. Abre Claude Code en `C:\CMRG\cmrg-visor` y acepta el servidor `cmrg-licitaciones` (viene en `.mcp.json`).
2. Pídelo con tus palabras: "guarda una búsqueda de pintura y mantenimiento en Colima, con 7 días de margen".

- Lo que las bases no dejan claro sale "por confirmar", nunca como que cumple.
- Avisa una vez de cada licitación, y otra si pasa de tener dudas a cumplir.
- Solo busca en los estados de las unidades activas. Las descartadas en el visor no salen.
- El servidor corre en esta PC sin abrir puertos. No presenta propuestas ni cambia decisiones.
- Sin Claude: `cmrg-bases interesantes`.

## Copia en Google Drive (opcional)

Sube a la carpeta "Licitaciones CMRG - sincronizadas" las licitaciones **vigentes** que en el visor
estén "En análisis" o "Participamos": una carpeta por licitación con ficha, originales y el texto de
cada documento en partes que Claude alcanza a leer.

1. En Google Cloud, con la cuenta de CMRG: crea un proyecto, activa **Google Drive API**, configura la
   pantalla de consentimiento como **Interna** y crea un cliente OAuth de tipo **App de escritorio**.
   Descarga su archivo JSON. (Con una pantalla externa "en prueba", Google cancela el permiso a los 7 días.)
2. Doble clic en `scripts\configurar_drive.cmd`: pide ese archivo, abre el navegador para autorizar,
   guarda el permiso cifrado y hace la primera copia. Después puedes borrar el JSON de Descargas.

Va en un solo sentido y nunca borra. Un documento nuevo reemplaza a su versión anterior (Drive guarda
el historial un tiempo) y lo que la dependencia retira se marca `[RETIRADO]`. Lo que borres en Drive se vuelve a subir
mientras la licitación siga marcada. El permiso solo alcanza a los archivos que crea este programa.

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
