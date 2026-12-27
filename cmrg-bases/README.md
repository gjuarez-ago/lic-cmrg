# cmrg-bases

Descarga, valida y organiza las **bases de licitación** de varios portales a la vez:
Compras MX, CFE y portales estatales (Colima, Jalisco, Yucatán, Campeche). Es el
componente `workers/` del documento *CMRG Comercial — arquitectura y plan de desarrollo*;
hoy funciona solo en una PC con SQLite y después se conecta al backend sin reescribirse.

**Lo que no hace, por diseño:** no presenta propuestas, no firma, no usa credenciales de
proveedor y no omite CAPTCHAs. Si un portal pide verificación, la resuelve una persona.

## Instalación (Windows)

```powershell
cd C:\CMRG\cmrg-visor\cmrg-bases
py -3.12 -m venv C:\CMRG\venv-bases
C:\CMRG\venv-bases\Scripts\python.exe -m pip install -e ".[dev]"
C:\CMRG\venv-bases\Scripts\python.exe -m playwright install chromium
```

El entorno y los datos van **fuera de OneDrive** (`C:\CMRG\...`) para no sincronizar
descargas ni topar con rutas largas. La carpeta de datos se cambia en
`config/settings.yaml` (`datos:`) o con la variable `CMRG_BASES_DATOS`.

En los ejemplos, `cmrg-bases` = `C:\CMRG\venv-bases\Scripts\cmrg-bases.exe`.

## Autopiloto

Busca, descarga, organiza y avisa solo, de lunes a viernes. Se activa con
`scripts\programar_autopiloto.ps1`; la guía está en [docs/autopiloto.md](docs/autopiloto.md).

## Uso diario

```powershell
# Un expediente, de inmediato
cmrg-bases descargar --portal cfe --numero CFE-0512-CSAAA-0037-2026 --organizar

# Muchos a la vez: llenar plantilla_importacion.csv (o un .xlsx con las mismas columnas)
cmrg-bases importar plantilla_importacion.csv
cmrg-bases correr --organizar          # todos los portales en paralelo

# Seguimiento
cmrg-bases estado --detalle
cmrg-bases reintentar --espera         # los que esperaban CAPTCHA
cmrg-bases reintentar --fallidos       # fallidos y parciales (solo baja lo que falta)
cmrg-bases reclasificar                # reaplica cobertura (unidades activas) a lo ya descargado
cmrg-bases buscar --portal comprasmx [--entidad COL ...] [--encolar]
                                       # vigentes por entidad federativa, SIN cuenta (por defecto: cobertura activa)
cmrg-bases frenos [--liberar PORTAL]   # protecciones: uso de hoy, horario, freno vigente
cmrg-bases iniciar-sesion --portal comprasmx --url "https://comprasmx.buengobierno.gob.mx/contrataciones/#/licitante/lista-procedimientos"
                                       # entras tú (reCAPTCHA incluido) y cierras la ventana; se guarda la sesión, no la contraseña
cmrg-bases autopiloto                  # pasada completa ahora mismo
cmrg-bases organizar                   # regenera carpetas e índice Excel
cmrg-bases verificar                   # integridad SHA-256 de todo el almacén
```

Portales estatales: requieren `--url` con la página de la licitación.
Compras MX: se abre una ventana; resuelve la validación y pulsa *Verificar*. Si no se
alcanza, el trabajo queda en `ESPERANDO_OPERADOR` sin gastar intentos.

## Resultado

```
C:\CMRG\bases\
  indice_expedientes.xlsx     hoja Expedientes (estado, conteos, cambios, enlaces) y hoja Documentos
  vistas\                     MANZANILLO\COL\ELECTRICO\cfe\<número>\CONVOCATORIA\...
  blobs\                      originales, una sola copia por contenido (SHA-256)
  manifiestos\                un JSON por ejecución (auditoría)
  logs\cmrg_bases.jsonl       bitácora estructurada
  cmrg_bases.db               expedientes, documentos, versiones, eventos y cola
```

La organización de `vistas` se define en `settings.yaml` (`vistas.plantilla`, por
ejemplo `{unidad}/{estado}/{especialidad}/{portal}/{numero}`) y se puede regenerar en
cualquier momento. Con `modo: enlaces` usa hardlinks: no ocupa espacio extra.

## Cómo funciona

| Pieza | Archivo | Qué hace |
|---|---|---|
| Configuración | `config/*.yaml`, `config.py` | Portales, límites, clasificación; todo validado al cargar |
| Cola persistente | `cola.py` | Estados, prioridad, backoff exponencial con jitter, reanudación tras cortes |
| Motor | `motor.py` | Paralelo entre portales, cupo por portal, límite global, candado de proceso |
| Navegador | `navegador.py` | Un Chromium por modo, contexto aislado por expediente, pausa mínima por portal; `sigilo: true` en el YAML del portal activa playwright-stealth (no resuelve CAPTCHA) |
| Conectores | `conectores/` | `comprasmx`, `cfe`, `generico` (configurable); interfaz común |
| Sesión | `sesion.py` | Único camino a disco/BD: valida, guarda por hash, versiona, extrae ZIP |
| Validación | `validacion.py` | Tipo por contenido, PDF truncado, HTML de error, ZIP inseguro o bomba, nombres CP850 |
| Clasificación | `clasificacion.py` | Estado, unidad, especialidad y tipo de documento por reglas |
| Requisitos | `textos.py`, `requisitos.py` | Qué piden las bases, con cita y página (OCR local si son escaneadas) |
| Búsquedas | `interes.py`, `servidor_mcp.py` | Qué licitaciones interesan y se pueden cumplir; Claude las maneja por MCP |
| Autopiloto | `autopiloto.py` | Pasada sin supervisión: urgencia, adendas, sesión caducada, resumen y aviso |
| Organización | `organizar.py` | Vistas por carpetas e índice Excel |

Reglas clave:
- **Desconocido no es cero:** sin conteo fiable el estado es `VERIFICADO_SIN_CONTEO`, no `COMPLETO`.
- **Sin descargas repetidas:** si el inventario no cambió desde una descarga completa, no se baja
  nada (y no se pide CAPTCHA). Archivo por archivo, solo se baja lo que falta o cambió.
- **Cambios detectados:** adendas y aclaraciones nuevas cambian la huella del inventario →
  evento `CAMBIO_INVENTARIO`; un documento con contenido distinto crea una versión nueva.
- **Errores tipificados:** transitorio (reintenta), estructura (el portal cambió: revisar
  conector), bloqueo (no insiste), operador (espera a una persona).

## Agregar un portal

1. Si es una página con enlaces a documentos: copiar `config/portales/colima.yaml`, ajustar
   `hosts_permitidos`, `estado`, `enlaces.extensiones` y `enlaces.patrones_href`. Sin código.
2. Si requiere navegación propia: crear `src/cmrg_bases/conectores/<portal>.py` con una
   subclase de `Conector` decorada con `@registrar`, añadirlo a `_INCLUIDOS` y crear su YAML.

## Pruebas

```powershell
C:\CMRG\venv-bases\Scripts\python.exe -m pytest -q
```

Incluyen pruebas con Chromium real contra un servidor local (no tocan portales oficiales).

## Estado verificado (23/12/2026)

| Portal | Resultado |
|---|---|
| CFE | Prueba real: CFE-0512-CSAAA-0037-2026, **9/9 archivos** + 7 extraídos del ZIP, metadatos y clasificación. (En la POC estas descargas fallaban.) |
| Compras MX | **Modo licitante** (con sesión guardada, sin CAPTCHA): LO-63-009-904032998-N-16-2026, 13/13 verificados el 23/12/2026. Sin sesión: sitio público con CAPTCHA humano (7/7 el mismo día). |
| Colima, Jalisco, Yucatán, Campeche | Conector genérico probado con servidor local. **Faltan URL vigentes y prueba real por portal.** |

## Pendientes

- Piloto de 20 expedientes por portal.
- Confirmar portales estatales vigentes y ajustar sus YAML.
- Catálogo oficial de especialidades y municipios autorizados de Jalisco (`clasificacion.yaml`).
- Descubrimiento automático en los portales estatales (Compras MX y CFE ya lo tienen).
- Integración con el backend Spring Boot (API interna de jobs) y R2.

## Compras MX: modo licitante

Con `sesion_guardada: true` y una sesión guardada en `datos/sesiones/comprasmx.json`, el conector
entra al área de licitante (`/contrataciones/`), busca el número entre los procedimientos vigentes,
lee los datos del detalle y descarga fila por fila de ANEXOS (un archivo directo, o un ZIP si la
fila trae varios). Con sesión el portal no pide la validación matemática.

- El archivo de sesión guarda cookies y tokens del navegador, nunca la contraseña. Va cifrado con
  Windows (DPAPI): solo lo abre el usuario que lo creó, en esta PC.
- Si la sesión caducó, el trabajo queda esperando operador: vuelve a correr `iniciar-sesion` y
  luego `cmrg-bases reintentar --espera`.
- Si el procedimiento ya no está vigente pero tiene URL pública, se usa el sitio público (con CAPTCHA).
- El conector nunca presiona "Agregar a mis procedimientos" ni nada de "Mi proposición" o
  "Solicitudes de aclaración": esas acciones quedan a nombre de CMRG.
- Si algo falla, deja una captura de pantalla en `datos/diagnostico/`.

## Protecciones de uso (cuenta e IP)

Cada portal puede declarar `proteccion` en su YAML (ver `guardia.py`):

| Portal | Límite diario | Horario (CDMX) | Freno |
|---|---|---|---|
| Compras MX | 15 | lun–vie 08:00–19:00 | tras 2 fallos seguidos |
| CFE | 40 | sin restricción | tras 3 fallos seguidos |

- Un portal en pausa (fuera de horario, al límite o frenado) no toma trabajos; quedan en cola.
- **Freno inmediato** ante BLOQUEO (401/403/429 o acceso negado), CANDADO o SESION (sesión
  caducada). Queda en la base de datos hasta el siguiente horario; se libera con
  `cmrg-bases frenos --liberar PORTAL` o, si fue por sesión, al volver a iniciar sesión.
- **Candado de botones** (Compras MX licitante): solo se presionan controles de una lista blanca
  (buscar, pestañas, secciones, listar/descargar, paginación, cerrar, el número del procedimiento).
  Cualquier texto que suene a Agregar, Participar, Enviar, Firmar, Registrar, Guardar, Aceptar, etc.
  se bloquea siempre y frena el portal.
- **La sesión queda amarrada al equipo** donde se inició: en otra computadora (p. ej. el VPS) no
  se usa y hay que iniciar sesión ahí.
- **Buscar no usa la cuenta**: `buscar` trabaja en el sitio público; la cuenta solo descarga.
