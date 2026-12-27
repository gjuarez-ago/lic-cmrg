# lic-cmrg

Licitaciones de CMRG: descarga de bases y su análisis.

| Carpeta | Qué es |
|---|---|
| [`cmrg-bases/`](cmrg-bases/) | Descargador multi-portal (Python + Playwright): busca procedimientos, descarga y verifica las bases y las clasifica. Ver su README. |
| `backend/`, `frontend/` | **cmrg-visor** (Spring Boot + Angular): lo que se describe abajo. |

Los datos (`C:\CMRG\bases`: base SQLite, archivos y sesión guardada de Compras MX) **no van en el repositorio**.

---

**cmrg-visor**: tablero, ficha, visor de documentos y go / no-go de los expedientes que descarga **cmrg-bases**.

- **Backend:** Spring Boot 3.5.16, Java 17. Lee `C:\CMRG\bases\cmrg_bases.db` y `C:\CMRG\bases\blobs` en **solo lectura**: no cambia nada de cmrg-bases. Las decisiones del equipo van en una base propia, `C:\CMRG\bases\visor_decisiones.db`, que se crea sola.
- **Frontend:** Angular 21 (standalone, signals). Angular 22 pide Node 24.15 o más; esta PC tiene 24.14.1.
- **Acceso:** escucha solo en `127.0.0.1:8086`. **No tiene inicio de sesión**, así que no hay que abrirlo a la red tal cual.

## Usar

Doble clic en `iniciar.cmd`, o:

```
cd backend
"C:\Program Files\Java\jdk-17\bin\java.exe" -jar target\cmrg-visor-0.1.0.jar
```

Abre http://127.0.0.1:8086. Los datos se leen en cada consulta: lo que descargue cmrg-bases aparece al recargar.

## Desarrollar

```
# backend (pruebas + jar)
cd backend
set JAVA_HOME=C:\Program Files\Java\jdk-17
mvn package

# frontend con recarga en vivo: http://localhost:4200 (redirige /api al 8086)
cd frontend
npm start

# frontend para servirlo desde Spring Boot (dist/frontend/browser)
npx ng build
```

## API

| Ruta | Qué da |
|---|---|
| `GET /api/v1/resumen` | Conteos del tablero y los valores de cada filtro |
| `GET /api/v1/expedientes?q&portal&estado&unidad&especialidad&expediente&dictamen&decision&vigentes&venceEnDias&tocaSeguimiento` | Lista ordenada: vigentes por fecha de presentación más próxima |
| `GET /api/v1/expedientes/{id}` | Ficha: datos, go / no-go, cronograma, documentos, datos del portal, historial |
| `GET /api/v1/documentos/{id}/archivo[?descargar=true]` | El archivo verificado. Solo un PDF se abre en el navegador; lo demás se descarga. Solo sirve rutas dentro de la carpeta de blobs |
| `GET /api/v1/conexion` | Estado de la cuenta de Compras MX y resumen de la última pasada; nunca credenciales |
| `POST /api/v1/conexion` | Abre en esta PC la ventana oficial para entrar (botón Conectar) |
| `GET /api/v1/reglas` | Reglas go / no-go vigentes |
| `GET /api/v1/expedientes/{id}/seguimiento` | Decisión, notas e historial de cambios |
| `PUT /api/v1/expedientes/{id}/decision` | Guarda la decisión (JSON: estado, responsable, motivo, proximaAccion, fechaSeguimiento aaaa-mm-dd, autor) |
| `POST /api/v1/expedientes/{id}/notas` | Agrega una nota (JSON: texto, autor) |

Las escrituras solo aceptan JSON, desde esta PC (`127.0.0.1`/`localhost`) y sin `Origin` de otro sitio.

## Decisiones

El go / no-go es automático; la **decisión** la registra una persona en la ficha de cada procedimiento:

| Estado | Significa |
|---|---|
| Sin revisar | Nadie lo ha visto |
| En análisis | Alguien revisa las bases |
| Participamos | Se prepara la propuesta |
| No participamos | Descartado; **el motivo es obligatorio** |
| Presentada | Propuesta entregada |
| Ganada / Perdida | Resultado del fallo |

Cada decisión lleva responsable, próxima acción con fecha de seguimiento y notas. Cada cambio queda en el historial con quién y cuándo. Sin inicio de sesión, el nombre se pide una vez y se guarda en el navegador: sirve para el historial, no es una identificación segura.

La decisión se liga al procedimiento por **portal + número**, así sobrevive aunque cmrg-bases vuelva a crear su base. El tablero cuenta las vigentes por decisión, avisa de los seguimientos que tocan hoy y ya no marca como urgente lo que tiene decisión firme.

## Búsquedas

En **Búsquedas** se guardan criterios (palabras, estado, plazo, capital, experiencia, REPSE…) y se ve qué licitaciones vigentes los cumplen o qué falta confirmar. La pasada diaria avisa de las nuevas.

- Las reglas están solo en `cmrg-bases/src/cmrg_bases/interes.py`; el visor se las pregunta (`cmrg-bases busquedas-json`) con el programa de `visor.conexion`. Son las mismas búsquedas que maneja Claude por MCP.

## Perfil: conectar Compras MX

En **Perfil**, el botón **Conectar** abre la ventana oficial de Compras MX en esta PC. La persona entra (reCAPTCHA incluido), cierra la ventana y cmrg-bases busca, descarga y organiza solo.

- La contraseña se escribe en el portal: no pasa por Angular ni por Spring Boot, y no se guarda.
- La sesión queda en `C:\CMRG\bases\sesiones`, cifrada con Windows. La API solo dice si está activa.
- El visor debe correr en la sesión de Windows de quien va a entrar (`iniciar.cmd`), no como servicio.
- El programa que se abre se configura en `visor.conexion` de `application.yml`.

## Go / no-go

Es un **pre-filtro** para ordenar el trabajo, no una aprobación. Cinco reglas, cada una PASA, REVISAR o FALLA:

| Regla | Pasa | Revisar | Falla |
|---|---|---|---|
| Cobertura | unidad activa | cobertura por confirmar u otra unidad | fuera de cobertura |
| Especialidad | aceptada | sin especialidad o no listada | rechazada |
| Plazo | ≥ `dias-minimos` antes de la presentación | menos días o sin fecha | ya pasó |
| Estatus en el portal | otro | — | cancelado, desierto, etc. (si no hay dato, no cuenta) |
| Expediente | bases completas | incompletas o sin descargar | — |

Si alguna regla falla: **No conviene**. Si todas pasan: **Conviene**. Si no: **Revisar**. Se configuran en `visor.reglas` de `backend/src/main/resources/application.yml`. Hay que recompilar y reiniciar; más adelante las reglas vivirán en la base.

La especialidad viene de palabras clave de cmrg-bases (`config/clasificacion.yaml`): es una señal, no una certeza.

## Hacia la arquitectura objetivo

El plan (`licitaciones/CMRG_Comercial_Arquitectura_y_Plan_de_Desarrollo.md`) pide PostgreSQL, Cloudflare R2, Java 21 e inicio de sesión. Para pasar a eso:

- Cambiar `BaseDatosConfig` y las consultas de `ExpedienteService` a PostgreSQL con Flyway.
- Pasar `DocumentosController` a URLs firmadas de R2.
- Agregar Spring Security antes de exponer el visor fuera de esta PC.

Las pantallas y la API no cambian.
