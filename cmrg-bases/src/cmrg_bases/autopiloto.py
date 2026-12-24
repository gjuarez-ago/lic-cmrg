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

from .busqueda import Hallazgo, buscar
from .config import Portal, Settings
from .db import ahora
from .guardia import CDMX
from .motor import Motor
from .navegador import leer_estado_sesion

log = logging.getLogger("cmrg_bases.autopiloto")

CON_BUSQUEDA = ("comprasmx", "cfe")
COMPLETOS = ("COMPLETO", "VERIFICADO_SIN_CONTEO")
DESCANSO_FALLIDO = timedelta(hours=20)  # un expediente que falló no se vuelve a intentar el mismo día
PRIORIDAD_MANUAL = 100                  # la que usa `descargar`: el autopiloto nunca la toca
CAMPO_APERTURA = "Fecha de presentación y apertura de proposiciones"


@dataclass
class Informe:
    nuevos: int = 0
    vencidos: int = 0
    resultados: dict[str, int] = field(default_factory=dict)
    notas: list[str] = field(default_factory=list)
    atencion: list[str] = field(default_factory=list)   # necesita a una persona
    errores: list[str] = field(default_factory=list)

    @property
    def descargados(self) -> int:
        return sum(self.resultados.get(e, 0) for e in COMPLETOS)

    def texto(self) -> str:
        lineas = [f"Autopiloto CMRG - {datetime.now(CDMX):%d/%m/%Y %H:%M} (CDMX)",
                  f"Nuevos en cola: {self.nuevos}",
                  f"Expedientes descargados: {self.descargados}"]
        if self.resultados:
            lineas.append("Resultados: " + ", ".join(f"{k}={v}" for k, v in sorted(self.resultados.items())))
        if self.vencidos:
            lineas.append(f"Retirados de la cola porque ya pasó su apertura: {self.vencidos}")
        for titulo, grupo in (("NECESITA ATENCIÓN", self.atencion), ("Errores", self.errores), ("Notas", self.notas)):
            if grupo:
                lineas += ["", f"{titulo}:"] + [f"  - {x}" for x in grupo]
        return "\n".join(lineas) + "\n"


# ---------------------------------------------------------------------- urgencia
def fecha_apertura(texto: str | None) -> datetime | None:
    for formato in ("%d/%m/%Y %H:%M", "%d/%m/%Y"):
        try:
            d = datetime.strptime((texto or "").strip(), formato)
        except ValueError:
            continue
        if formato == "%d/%m/%Y":
            d = d.replace(hour=23, minute=59)  # sin hora: vale todo el día
        return d.replace(tzinfo=CDMX)
    return None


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
async def _pasada(motor: Motor, inf: Informe) -> None:
    descargables = []
    for portal in motor.settings.portales.values():
        if not portal.habilitado:
            continue
        # Primero la sesión: si caducó, el portal también está frenado, pero lo útil es decir qué hacer.
        problema = problema_sesion(motor, portal)
        if problema:
            inf.atencion.append(f"{portal.nombre}: {problema}. Abre scripts\\iniciar_sesion_comprasmx.cmd, entra "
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
            try:
                hallazgos = await buscar(portal, estados_cobertura(motor.clasificador), motor.clasificador)
                inf.nuevos += encolar_hallazgos(motor, portal, hallazgos)
                inf.notas.append(f"{portal.nombre}: {len(hallazgos)} vigentes en la cobertura")
            except Exception as e:  # noqa: BLE001 - un portal caído no detiene a los demás ni a la cola
                log.exception("Falló la búsqueda en %s", portal.codigo)
                inf.errores.append(f"Búsqueda en {portal.nombre}: {str(e).splitlines()[0] if str(e) else type(e).__name__}")
        if not problema:
            descargables.append(portal)
    inf.vencidos = retirar_vencidos(motor)
    if not descargables:
        return
    inf.resultados = await motor.correr([p.codigo for p in descargables], continuo=True)
    for portal in descargables:
        problema = problema_sesion(motor, portal)
        freno = motor.guardia.freno_vigente(portal.codigo)
        if problema:
            inf.atencion.append(f"{portal.nombre}: {problema}. Abre scripts\\iniciar_sesion_comprasmx.cmd, entra "
                                "con la cuenta y cierra la ventana.")
        elif freno:
            inf.atencion.append(f"{portal.nombre} se frenó: {freno['motivo']}")
    if inf.resultados.get("ESPERANDO_OPERADOR") and not inf.atencion:
        inf.atencion.append("Hay expedientes que esperan a una persona. Revisa: cmrg-bases estado --detalle")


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
    with pc_despierta():
        return _ejecutar(settings, notificar)


def _ejecutar(settings: Settings, notificar: bool) -> Informe:
    from .organizar import construir_vistas, generar_indice

    motor = Motor(settings)
    inf = Informe()
    try:
        asyncio.run(_pasada(motor, inf))
    except Exception as e:  # noqa: BLE001 - corre sin nadie mirando: todo fallo debe llegar al aviso
        log.exception("El autopiloto se interrumpió")
        inf.errores.append(str(e) or type(e).__name__)
    try:
        construir_vistas(settings, motor.db)
        generar_indice(settings, motor.db)
    except Exception as e:  # noqa: BLE001 - p. ej. el Excel está abierto
        log.exception("No se pudieron organizar los archivos")
        inf.errores.append(f"No se actualizaron las carpetas o el índice (¿está abierto el Excel?): {e}")
    texto = inf.texto()
    (settings.datos / "autopiloto_ultimo.txt").write_text(texto, encoding="utf-8")
    log.info("%s", texto)
    if notificar and (inf.atencion or inf.errores or inf.descargados):
        titulo = "CMRG Bases: necesita atención" if inf.atencion or inf.errores else "CMRG Bases"
        detalle = (inf.atencion + inf.errores)[:1]
        avisar(titulo, " ".join([f"{inf.descargados} expediente(s) descargados."] + detalle))
    return inf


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
