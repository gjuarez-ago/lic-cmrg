"""Autopiloto: una pasada completa sin nadie frente a la PC.

    buscar vigentes -> encolar por urgencia -> descargar -> organizar -> avisar

Respeta las protecciones de cada portal (guardia.py) y no resuelve CAPTCHA: Compras MX se
descarga con la sesión que la persona inició a mano. Si esa sesión falta o caducó, el portal
se omite (los demás siguen) y se avisa en Windows para que la persona vuelva a entrar.
"""
from __future__ import annotations

import asyncio
import ctypes
import json
import logging
import os
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import interes
from .busqueda import Hallazgo, buscar
from .clasificacion import normalizar
from .config import Portal, Settings
from .db import ahora
from .guardia import CDMX
from .motor import CandadoProceso, Motor
from .navegador import leer_estado_sesion

log = logging.getLogger("cmrg_bases.autopiloto")

CON_BUSQUEDA = ("comprasmx", "cfe")
COMPLETOS = ("COMPLETO", "VERIFICADO_SIN_CONTEO")
DESCANSO_FALLIDO = timedelta(hours=20)  # un expediente que falló no se vuelve a intentar el mismo día
PRIORIDAD_MANUAL = 100                  # la que usa `descargar`: el autopiloto nunca la toca
REVISION_CADA = timedelta(hours=40)     # cada cuánto se vuelve a mirar un expediente completo
PARTE_REVISIONES = 3                    # las revisiones usan a lo más 1/3 del límite diario del portal
# Windows corta la tarea a las 4 h (programar_autopiloto.ps1) y un trabajo dura 1 h como máximo:
# a las 3 h se deja de tomar trabajos, para que siempre alcance a organizar y avisar.
DURACION_MAX = timedelta(hours=3)
R2_HASTA = timedelta(hours=3, minutes=40)  # desde el inicio; deja margen antes del corte de Windows
DRIVE_HASTA = timedelta(hours=3, minutes=50)   # va al final: el respaldo en R2 es primero
DRIVE_MAX = timedelta(minutes=30)
REQUISITOS_MAX = timedelta(minutes=20)     # lo ya leído queda guardado; el resto sigue en la próxima pasada
CAMPO_APERTURA = "Fecha de presentación y apertura de proposiciones"


@dataclass
class Informe:
    nuevos: int = 0
    revisiones: int = 0
    vencidos: int = 0
    resultados: dict[str, int] = field(default_factory=dict)
    cambios: list[str] = field(default_factory=list)    # adendas y fechas movidas
    interesantes: list[str] = field(default_factory=list)  # nuevas en las búsquedas guardadas
    notas: list[str] = field(default_factory=list)
    atencion: list[str] = field(default_factory=list)   # necesita a una persona
    errores: list[str] = field(default_factory=list)

    @property
    def descargados(self) -> int:
        return sum(self.resultados.get(e, 0) for e in COMPLETOS)

    def texto(self) -> str:
        lineas = [f"Autopiloto CMRG - {datetime.now(CDMX):%d/%m/%Y %H:%M} (CDMX)",
                  f"Nuevos en cola: {self.nuevos}",
                  f"Expedientes descargados: {self.descargados}",
                  f"Completos puestos a revisión por adendas: {self.revisiones}"]
        if self.resultados:
            lineas.append("Resultados: " + ", ".join(f"{k}={v}" for k, v in sorted(self.resultados.items())))
        if self.vencidos:
            lineas.append(f"Retirados de la cola porque ya pasó su apertura: {self.vencidos}")
        for titulo, grupo in (("LICITACIONES QUE TE INTERESAN", self.interesantes), ("CAMBIOS EN LAS BASES", self.cambios), ("NECESITA ATENCIÓN", self.atencion), ("Errores", self.errores),
                              ("Notas", self.notas)):
            if grupo:
                lineas += ["", f"{titulo}:"] + [f"  - {x}" for x in grupo]
        return "\n".join(lineas) + "\n"


# ---------------------------------------------------------------------- urgencia
def fecha_apertura(texto: str | None) -> datetime | None:
    texto = (texto or "").strip().removesuffix("hrs").strip()  # CFE escribe "23/12/2026 10:00 hrs"
    for formato in ("%d/%m/%Y %H:%M", "%d/%m/%Y"):
        try:
            d = datetime.strptime(texto, formato)
        except ValueError:
            continue
        if formato == "%d/%m/%Y":
            d = d.replace(hour=23, minute=59)  # sin hora: vale todo el día
        return d.replace(tzinfo=CDMX)
    return None


def limite_de(op) -> datetime | None:
    """Fecha límite de un expediente: la capturada a mano, la del portal o la de la búsqueda."""
    busqueda = json.loads(op["metadatos"] or "{}").get("busqueda") or {}
    return (fecha_apertura(json.loads(op["manual"] or "{}").get("fecha_limite")) or fecha_apertura(op["fecha_limite"])
            or fecha_apertura(busqueda.get(CAMPO_APERTURA)))


def prioridad(apertura: datetime | None, con_unidad: bool, momento: datetime) -> int:
    """1 a 62: lo que abre antes va primero; a igual día, primero lo que tiene unidad."""
    dias = 30 if apertura is None else min(30, max(0, (apertura - momento).days))
    return 2 * (30 - dias) + 1 + int(con_unidad)


# ---------------------------------------------------------------------- sesión
def marca_sesion(settings: Settings, codigo: str) -> Path:
    """Cuándo entró la persona por última vez. El archivo de sesión no sirve para saberlo:
    se reescribe al terminar cada trabajo, incluso si la sesión ya no valía."""
    return settings.ruta_sesion(codigo).with_suffix(".iniciada")


def registrar_inicio_sesion(settings: Settings, codigo: str) -> None:
    marca_sesion(settings, codigo).write_text(ahora(), encoding="utf-8")


def _iniciada(settings: Settings, codigo: str) -> str:
    try:
        return marca_sesion(settings, codigo).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def problema_sesion(motor: Motor, portal: Portal) -> str | None:
    if not portal.sesion_guardada:
        return None
    if leer_estado_sesion(motor.settings.ruta_sesion(portal.codigo)) is None:
        return "no hay sesión guardada en este equipo"
    fila = motor.db.cx.execute(
        """SELECT MAX(e.inicio) AS t FROM ejecucion e JOIN trabajo t ON t.id = e.trabajo_id
           WHERE t.portal = ? AND e.error_codigo = 'SESION'""", (portal.codigo,)).fetchone()
    if fila["t"] and fila["t"] > _iniciada(motor.settings, portal.codigo):
        return "la sesión caducó"
    return None


def reactivar_tras_sesion(motor: Motor, portal: Portal) -> int:
    """Los que esperaban a la persona vuelven a la cola una vez por cada inicio de sesión."""
    iniciada = _iniciada(motor.settings, portal.codigo)
    ids = [t["id"] for t in motor.cola.listar(["ESPERANDO_OPERADOR"], portal.codigo, 1000)
           if t["actualizado"] < iniciada]
    return motor.cola.reactivar(ids=ids) if ids else 0


# ---------------------------------------------------------------------- cola
def registrar_hallazgo(motor: Motor, portal: Portal, h: Hallazgo, valor_prioridad: int | None = None,
                       momento: datetime | None = None) -> bool:
    """Guarda los datos del hallazgo y lo encola. Sin valor_prioridad, se calcula por urgencia."""
    op_id = motor.db.asegurar_oportunidad(portal.codigo, h.numero, None)
    previo = motor.db.oportunidad(op_id)
    meta = json.loads(previo["metadatos"] or "{}")
    meta.update({"estado": h.entidad, "busqueda": h.crudo})
    cambios = {"metadatos": meta}
    if h.titulo and not previo["titulo"]:
        cambios["titulo"] = h.titulo
    motor.db.actualizar_oportunidad(op_id, **cambios)
    motor.clasificar(op_id)
    if valor_prioridad is None:
        unidad = motor.db.oportunidad(op_id)["unidad"]
        valor_prioridad = prioridad(fecha_apertura(h.apertura), bool(unidad) and unidad != "REVISAR_COBERTURA",
                                    momento or datetime.now(timezone.utc))
    return motor.cola.encolar(portal.codigo, h.numero, None, valor_prioridad, False)[1]


def es_invitacion(portal: Portal, h: Hallazgo) -> bool:
    """"Invitación a cuando menos tres personas": el sitio público la lista, pero el área de
    licitante no la muestra a quien no fue invitado. Intentarla sería un fallo seguro."""
    return portal.conector == "comprasmx" and normalizar(h.crudo.get("Tipo de publicación", "")).startswith("invitacion")


def _fallo_reciente(motor: Motor, codigo: str, numero: str, momento: datetime) -> bool:
    fila = motor.db.cx.execute(
        "SELECT estado, actualizado FROM trabajo WHERE portal = ? AND numero = ? ORDER BY id DESC LIMIT 1",
        (codigo, numero)).fetchone()
    if not fila or fila["estado"] not in ("FALLIDO", "PARCIAL", "SIN_DOCUMENTOS"):
        return False
    return momento - datetime.fromisoformat(fila["actualizado"]) < DESCANSO_FALLIDO


def encolar_hallazgos(motor: Motor, portal: Portal, hallazgos: list[Hallazgo],
                      momento: datetime | None = None) -> int:
    momento = momento or datetime.now(timezone.utc)
    nuevos = 0
    for h in hallazgos:
        op = motor.db.buscar_oportunidad(portal.codigo, h.numero)
        if op and op["estado_expediente"] in COMPLETOS:
            continue
        apertura = fecha_apertura(h.apertura)
        if (apertura and apertura <= momento) or _fallo_reciente(motor, portal.codigo, h.numero, momento):
            continue
        nuevos += registrar_hallazgo(motor, portal, h, momento=momento)
    return nuevos


def _revisiones_hoy(motor: Motor, codigo: str, momento: datetime) -> int:
    """Trabajos creados hoy (CDMX) para expedientes que ya se habían completado antes."""
    dia = momento.astimezone(CDMX).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    return int(motor.db.cx.execute(
        """SELECT COUNT(*) AS n FROM trabajo t WHERE t.portal = ? AND t.creado >= ? AND EXISTS (
             SELECT 1 FROM trabajo p WHERE p.portal = t.portal AND p.numero = t.numero
                AND p.id < t.id AND p.estado = 'COMPLETO')""",
        (codigo, dia.isoformat(timespec="milliseconds"))).fetchone()["n"])


def _sin_numeracion(fila: dict) -> dict:
    return {k: v for k, v in fila.items() if k != "Núm."}  # la posición en la lista cambia sola


def encolar_revisiones(motor: Motor, portal: Portal, hallazgos: list[Hallazgo],
                       momento: datetime | None = None) -> tuple[int, list[str]]:
    """Vuelve a mirar los expedientes completos que siguen vigentes, por si hay adendas. Si el
    inventario no cambió, el conector no baja nada. Van primero los que cambiaron en la lista
    del portal (estatus o fechas) y luego los que llevan más tiempo sin revisarse."""
    momento = momento or datetime.now(timezone.utc)
    limite = portal.proteccion.limite_diario if portal.proteccion else None
    cupo = max(1, (limite or 60) // PARTE_REVISIONES) - _revisiones_hoy(motor, portal.codigo, momento)
    candidatos, avisos = [], []
    for h in hallazgos:
        op = motor.db.buscar_oportunidad(portal.codigo, h.numero)
        apertura = fecha_apertura(h.apertura)
        if not op or op["estado_expediente"] not in COMPLETOS or (apertura and apertura <= momento):
            continue
        if _fallo_reciente(motor, portal.codigo, h.numero, momento):
            continue
        antes = json.loads(op["metadatos"] or "{}").get("busqueda") or {}
        cambio = bool(antes) and _sin_numeracion(antes) != _sin_numeracion(h.crudo)
        revisado = op["ultima_revision"] or ""
        if cambio or not revisado or momento - datetime.fromisoformat(revisado) >= REVISION_CADA:
            candidatos.append((not cambio, revisado, h, antes.get(CAMPO_APERTURA)))
    candidatos.sort(key=lambda c: c[:2])
    nuevas = 0
    # Lo que no cabe hoy no se registra: así su cambio se sigue notando en la próxima búsqueda.
    for _, _, h, apertura_antes in candidatos[:max(0, cupo)]:
        if registrar_hallazgo(motor, portal, h, momento=momento):
            nuevas += 1
            if apertura_antes and h.apertura and apertura_antes != h.apertura:
                avisos.append(f"{h.numero}: la apertura pasó de {apertura_antes} a {h.apertura}")
    return nuevas, avisos


def cambios_desde(motor: Motor, inicio: str) -> list[str]:
    return [f"{f['numero']} ({f['portal']}): cambió la lista de documentos" for f in motor.db.cx.execute(
        "SELECT portal, numero FROM oportunidad WHERE cambio_detectado >= ? ORDER BY portal, numero", (inicio,))]


def retirar_vencidos(motor: Motor, momento: datetime | None = None) -> int:
    """Cancela lo que la búsqueda encoló y cuya apertura ya pasó: el portal ya no lo lista, y
    cada intento sería un fallo que acerca el freno. No toca lo capturado a mano ni con URL."""
    momento = momento or datetime.now(timezone.utc)
    ids = []
    for t in motor.cola.listar(["PENDIENTE", "REINTENTO"], limite=100000):
        if t["url"] or t["prioridad"] >= PRIORIDAD_MANUAL:
            continue
        op = motor.db.buscar_oportunidad(t["portal"], t["numero"])
        busqueda = json.loads((op["metadatos"] if op else None) or "{}").get("busqueda") or {}
        apertura = fecha_apertura(busqueda.get(CAMPO_APERTURA))
        if apertura and apertura <= momento:
            ids.append(t["id"])
    for i in range(0, len(ids), 500):
        motor.cola.cancelar(ids[i:i + 500])
    if ids:
        log.info("Retirados de la cola por apertura vencida: %s", ids)
    return len(ids)


def estados_cobertura(clasificador) -> list[str]:
    return [str(e).upper() for u in clasificador.unidades_activas()
            for e in (clasificador.unidades[u] or {}).get("estados", [])]


# ---------------------------------------------------------------------- pasada completa
async def _pasada(motor: Motor, inf: Informe, hasta: datetime) -> None:
    descargables = []
    for portal in motor.settings.portales.values():
        if not portal.habilitado:
            continue
        # Primero la sesión: si caducó, el portal también está frenado, pero lo útil es decir qué hacer.
        problema = problema_sesion(motor, portal)
        if problema:
            inf.atencion.append(f"{portal.nombre}: {problema}. En el visor abre Perfil > Conectar, entra "
                                "con la cuenta y cierra la ventana.")
        pausa = motor.guardia.motivo_espera(portal.codigo)
        if pausa:
            freno = motor.guardia.freno_vigente(portal.codigo)
            if not problema:
                (inf.atencion if freno else inf.notas).append(f"{portal.nombre} en pausa: {pausa}")
            continue
        # Antes de buscar: la búsqueda actualiza la fecha de los trabajos que ya estaban en cola.
        if portal.sesion_guardada and not problema:
            reactivar_tras_sesion(motor, portal)
        if portal.conector in CON_BUSQUEDA:
            fallas: list[str] = []
            try:
                hallazgos = await buscar(portal, estados_cobertura(motor.clasificador), motor.clasificador,
                                         fallas, motor.settings.datos / "diagnostico")
                inf.errores += [f"Búsqueda en {portal.nombre}, {f}" for f in fallas]
                invitaciones = [h.numero for h in hallazgos if es_invitacion(portal, h)]
                if invitaciones:
                    inf.notas.append(f"{portal.nombre}: {len(invitaciones)} por invitación, no se descargan. Si CMRG está "
                                     f"invitada, pídela con `cmrg-bases descargar`: {', '.join(invitaciones)}")
                    hallazgos = [h for h in hallazgos if h.numero not in invitaciones]
                inf.nuevos += encolar_hallazgos(motor, portal, hallazgos)
                revisiones, avisos = encolar_revisiones(motor, portal, hallazgos)
                inf.revisiones += revisiones
                inf.cambios += avisos
                inf.notas.append(f"{portal.nombre}: {len(hallazgos)} vigentes para descargar en la cobertura")
            except Exception as e:  # noqa: BLE001 - un portal caído no detiene a los demás ni a la cola
                log.exception("Falló la búsqueda en %s", portal.codigo)
                inf.errores.append(f"Búsqueda en {portal.nombre}: {str(e).splitlines()[0] if str(e) else type(e).__name__}")
        if not problema:
            descargables.append(portal)
    inf.vencidos = retirar_vencidos(motor)
    if not descargables:
        return
    inf.resultados = await motor.correr([p.codigo for p in descargables], continuo=True, hasta=hasta)
    if datetime.now(timezone.utc) >= hasta:
        inf.notas.append("Se llegó al tiempo máximo; lo pendiente sigue en la próxima pasada.")
    for portal in descargables:
        problema = problema_sesion(motor, portal)
        freno = motor.guardia.freno_vigente(portal.codigo)
        if problema:
            inf.atencion.append(f"{portal.nombre}: {problema}. En el visor abre Perfil > Conectar, entra "
                                "con la cuenta y cierra la ventana.")
        elif freno:
            inf.atencion.append(f"{portal.nombre} se frenó: {freno['motivo']}")
    # Si la persona entró a media pasada, los que esperaban se reanudan solos en la siguiente.
    esperan = [t for p in descargables for t in motor.cola.listar(["ESPERANDO_OPERADOR"], p.codigo, 1000)
               if not (p.sesion_guardada and t["actualizado"] < _iniciada(motor.settings, p.codigo))]
    if esperan and not inf.atencion:
        inf.atencion.append(f"{len(esperan)} expediente(s) esperan a una persona. Revisa: cmrg-bases estado --detalle")


ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x80000000, 0x1, 0x2


def _estado_energia(banderas: int) -> int:
    """Devuelve las banderas anteriores de este hilo; 0 si Windows lo rechazó."""
    f = ctypes.WinDLL("kernel32").SetThreadExecutionState
    f.argtypes, f.restype = [ctypes.c_uint32], ctypes.c_uint32
    return f(banderas)


@contextmanager
def pc_despierta():
    """Evita que la PC se duerma por inactividad mientras dura el bloque. También mantiene la
    pantalla encendida: con el modo de espera moderno, apagarla es lo que suspende la red.
    No impide cerrar la tapa ni suspender a mano. Si el proceso muere, Windows lo libera."""
    if sys.platform != "win32":
        yield
        return
    if not _estado_energia(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED):
        log.warning("Windows no aceptó mantener la PC despierta; podría dormirse a media pasada.")
    try:
        yield
    finally:
        _estado_energia(ES_CONTINUOUS)


def ejecutar(settings: Settings, notificar: bool = True) -> Informe:
    with CandadoProceso(settings.datos / ".autopiloto.lock"), pc_despierta():
        # Existe solo mientras hay una pasada en marcha: si aparece sin ella, es que se cortó.
        # También lo lee scripts/vigia_autopiloto.ps1.
        marca = settings.datos / "autopiloto_en_curso.txt"
        cortada = marca.read_text(encoding="utf-8").strip() if marca.exists() else None
        marca.write_text(f"{datetime.now(CDMX):%d/%m/%Y %H:%M}", encoding="utf-8")
        inf = _ejecutar(settings, notificar, cortada)
        marca.unlink(missing_ok=True)
        return inf


def _ejecutar(settings: Settings, notificar: bool, cortada: str | None = None) -> Informe:
    from .organizar import construir_vistas, generar_indice

    motor = Motor(settings)
    inf = Informe()
    inicio = ahora()
    if cortada:
        inf.notas.append(f"La pasada del {cortada} se cortó antes de terminar; esta retoma lo pendiente.")
    try:
        asyncio.run(_pasada(motor, inf, datetime.now(timezone.utc) + DURACION_MAX))
    except Exception as e:  # noqa: BLE001 - corre sin nadie mirando: todo fallo debe llegar al aviso
        log.exception("El autopiloto se interrumpió")
        inf.errores.append(str(e) or type(e).__name__)
    inf.cambios += cambios_desde(motor, inicio)
    try:
        construir_vistas(settings, motor.db)
        generar_indice(settings, motor.db)
    except Exception as e:  # noqa: BLE001 - p. ej. el Excel está abierto
        log.exception("No se pudieron organizar los archivos")
        inf.errores.append(f"No se actualizaron las carpetas o el índice (¿está abierto el Excel?): {e}")
    _leer_requisitos(settings, inf)
    try:
        inf.interesantes = interes.revisar(settings, motor.db)
    except Exception as e:  # noqa: BLE001
        log.exception("Fallaron las búsquedas guardadas")
        inf.errores.append(f"Búsquedas guardadas: {str(e) or type(e).__name__}")
    _copiar_a_r2(settings, inf, datetime.fromisoformat(inicio) + R2_HASTA)
    _copiar_a_drive(settings, inf, datetime.fromisoformat(inicio) + DRIVE_HASTA)
    texto = inf.texto()
    (settings.datos / "autopiloto_ultimo.txt").write_text(texto, encoding="utf-8")
    log.info("%s", texto)
    if notificar and (inf.atencion or inf.errores or inf.descargados or inf.cambios
                      or inf.interesantes):
        titulo = "CMRG Bases: necesita atención" if inf.atencion or inf.errores else "CMRG Bases"
        partes = [f"{inf.descargados} expediente(s) descargados."]
        if inf.interesantes:
            partes.insert(0, f"{len(inf.interesantes)} licitación(es) nuevas que te interesan.")
        if inf.cambios:
            partes.append(f"{len(inf.cambios)} cambio(s) en bases que ya tenías.")
        avisar(titulo, " ".join(partes + (inf.atencion + inf.errores)[:1]))
    return inf


def _aparte(settings: Settings, limite: timedelta, *comando: str) -> subprocess.CompletedProcess:
    """En otro proceso: un PDF dañado puede tumbar al lector, y no debe llevarse el informe ni la copia."""
    return subprocess.run(
        [sys.executable, "-m", "cmrg_bases", "--config", str(settings.base / "settings.yaml"), *comando],
        capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
        timeout=limite.total_seconds(), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _leer_requisitos(settings: Settings, inf: Informe) -> None:
    try:
        p = _aparte(settings, REQUISITOS_MAX, "requisitos")
    except subprocess.TimeoutExpired:
        inf.notas.append("La lectura de requisitos no terminó a tiempo; sigue en la próxima pasada.")
        return
    except OSError as e:
        inf.errores.append(f"No se leyeron los requisitos: {e}")
        return
    ultima = (p.stdout.strip().splitlines() or [""])[-1]
    if p.returncode == 0:
        inf.notas.append(ultima)
    else:
        log.error("Requisitos (código %s): %s", p.returncode, p.stderr[-2000:])
        inf.errores.append(f"Lectura de requisitos incompleta (código {p.returncode}). {ultima}".strip())


def _copiar_a_r2(settings: Settings, inf: Informe, hasta: datetime) -> None:
    from . import r2

    if not r2.ruta_llaves(settings).exists():
        inf.notas.append("Copia en R2 sin configurar: los archivos solo están en esta PC. Abre scripts\\configurar_r2.cmd.")
        return
    try:
        res = r2.subir(settings, hasta)
    except Exception as e:  # noqa: BLE001 - la copia no debe tirar el resto del informe
        log.exception("Falló la copia a R2")
        inf.errores.append(f"Copia en R2: {str(e) or type(e).__name__}")
        return
    inf.notas.append(res.texto())
    if res.errores:
        inf.errores.append(f"Copia en R2: {len(res.errores)} error(es). {res.errores[0]}")


def _copiar_a_drive(settings: Settings, inf: Informe, hasta: datetime) -> None:
    from .drive import ruta_llaves

    if not ruta_llaves(settings).exists():
        return  # es opcional
    queda = min(DRIVE_MAX, hasta - datetime.now(timezone.utc))
    if queda < timedelta(minutes=2):
        inf.notas.append("Copia en Drive: ya no hubo tiempo; sigue en la próxima pasada.")
        return
    minutos = int(queda.total_seconds() // 60)
    try:
        # El margen es para el archivo que esté subiendo cuando se acabe su tiempo.
        p = _aparte(settings, queda + timedelta(minutes=5), "drive-subir", "--minutos", str(minutos))
    except subprocess.TimeoutExpired:
        inf.notas.append("La copia en Drive no terminó a tiempo; sigue en la próxima pasada.")
        return
    except OSError as e:
        inf.errores.append(f"Copia en Drive: {e}")
        return
    lineas = p.stdout.strip().splitlines()
    if p.returncode == 0:
        inf.notas.append((lineas or [""])[-1])
        return
    log.error("Drive (código %s): %s", p.returncode, p.stderr[-2000:])
    fallo = next((x.strip().removeprefix("ERROR ") for x in lineas if x.strip().startswith("ERROR ")), "") or \
        (p.stderr.strip().splitlines() or [f"código {p.returncode}"])[-1].removeprefix("Error: ")
    inf.errores.append(f"Copia en Drive: {fallo}")


# ---------------------------------------------------------------------- aviso de Windows
_PS_AVISO = r"""
[void][Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime]
$x=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$t=$x.GetElementsByTagName('text')
[void]$t.Item(0).AppendChild($x.CreateTextNode($env:CMRG_AVISO_TITULO))
[void]$t.Item(1).AppendChild($x.CreateTextNode($env:CMRG_AVISO_TEXTO))
$app='{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($x))
"""


def avisar(titulo: str, texto: str) -> bool:
    if sys.platform != "win32":
        return False
    try:
        r = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _PS_AVISO],
            env={**os.environ, "CMRG_AVISO_TITULO": titulo, "CMRG_AVISO_TEXTO": texto[:300]},
            capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("No se pudo mostrar el aviso: %s", e)
        return False
    if r.returncode or r.stderr:
        log.warning("No se pudo mostrar el aviso: %s", r.stderr.decode(errors="replace")[:300])
        return False
    return True
