"""Protecciones de uso por portal, para no abusar del portal ni arriesgar la cuenta de CMRG.

Se configuran en el YAML del portal, sección `proteccion`:

    proteccion:
      limite_diario: 15            # ejecuciones contra el portal por día (hora de CDMX)
      horario:                     # solo en este horario (hora de CDMX)
        dias: [lun, mar, mie, jue, vie]
        desde: "08:00"
        hasta: "19:00"
      frenar_tras_fallos: 2        # N ejecuciones seguidas con error -> freno hasta el siguiente horario

Además, cualquier BLOQUEO (acceso negado, 401/403/429, candado de botones) frena el portal
de inmediato. El freno queda en la base de datos: sobrevive a reinicios y se libera con
`cmrg-bases frenos --liberar PORTAL` o, si fue por sesión caducada, al volver a iniciar sesión.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from typing import Any

from .db import BaseDatos, ahora
from .errores import ErrorConfiguracion

log = logging.getLogger("cmrg_bases.guardia")

# México no tiene horario de verano desde 2022: CDMX es UTC-6 todo el año.
CDMX = timezone(timedelta(hours=-6), "CDMX")
DIAS = {"lun": 0, "mar": 1, "mie": 2, "jue": 3, "vie": 4, "sab": 5, "dom": 6}
NOMBRE_DIA = {v: k for k, v in DIAS.items()}
RESULTADOS_ERROR = ("FALLIDO", "REINTENTO", "ESPERANDO_OPERADOR", "ERROR_INTERNO")
CODIGOS_FRENO_INMEDIATO = ("BLOQUEO", "CANDADO", "SESION")

ESQUEMA_FRENO = """
CREATE TABLE IF NOT EXISTS freno (
  portal TEXT PRIMARY KEY,
  hasta TEXT,                -- ISO UTC; NULL = sin freno vigente
  motivo TEXT,
  creado TEXT,
  liberado TEXT              -- última liberación: los fallos anteriores ya no cuentan
);
"""


@dataclass(frozen=True)
class Horario:
    dias: frozenset[int]
    desde: time
    hasta: time

    def abierto(self, momento: datetime) -> bool:
        local = momento.astimezone(CDMX)
        return local.weekday() in self.dias and self.desde <= local.time() < self.hasta

    def siguiente_apertura(self, momento: datetime) -> datetime:
        local = momento.astimezone(CDMX)
        for i in range(0, 8):
            dia = (local + timedelta(days=i)).date()
            inicio = datetime.combine(dia, self.desde, CDMX)
            if dia.weekday() in self.dias and inicio > local:
                return inicio.astimezone(timezone.utc)
        return (local + timedelta(days=1)).astimezone(timezone.utc)


@dataclass(frozen=True)
class Proteccion:
    limite_diario: int | None = None
    horario: Horario | None = None
    frenar_tras_fallos: int | None = None

    @property
    def activa(self) -> bool:
        return bool(self.limite_diario or self.horario or self.frenar_tras_fallos)


def _hora(v: Any, nombre: str, origen) -> time:
    try:
        h, m = str(v).split(":")
        return time(int(h), int(m))
    except (ValueError, TypeError):
        raise ErrorConfiguracion(f"{origen}: proteccion.horario.{nombre} debe tener forma HH:MM.") from None


def cargar_proteccion(d: dict | None, origen) -> Proteccion:
    if not d:
        return Proteccion()
    if not isinstance(d, dict):
        raise ErrorConfiguracion(f"{origen}: 'proteccion' debe ser una sección.")
    horario = None
    if d.get("horario"):
        h = d["horario"]
        dias = h.get("dias", ["lun", "mar", "mie", "jue", "vie"])
        try:
            dias_n = frozenset(DIAS[str(x).lower()[:3]] for x in dias)
        except KeyError:
            raise ErrorConfiguracion(f"{origen}: proteccion.horario.dias usa lun, mar, mie, jue, vie, sab, dom.") from None
        horario = Horario(dias_n, _hora(h.get("desde", "08:00"), "desde", origen),
                          _hora(h.get("hasta", "19:00"), "hasta", origen))
        if horario.desde >= horario.hasta:
            raise ErrorConfiguracion(f"{origen}: proteccion.horario.desde debe ser antes de hasta.")
    limite = d.get("limite_diario")
    fallos = d.get("frenar_tras_fallos")
    for nombre, v in (("limite_diario", limite), ("frenar_tras_fallos", fallos)):
        if v is not None and (not isinstance(v, int) or v < 1):
            raise ErrorConfiguracion(f"{origen}: proteccion.{nombre} debe ser un entero mayor que cero.")
    return Proteccion(limite, horario, fallos)


@dataclass
class Guardia:
    db: BaseDatos
    protecciones: dict[str, Proteccion]
    _avisados: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.db.cx.executescript(ESQUEMA_FRENO)

    # ------------------------------------------------------------------ consulta
    def motivo_espera(self, portal: str, momento: datetime | None = None) -> str | None:
        """None si el portal puede trabajar ahora; si no, el motivo (para mostrarlo)."""
        momento = momento or datetime.now(timezone.utc)
        freno = self.freno_vigente(portal, momento)
        if freno:
            return f"frenado hasta {_local(freno['hasta'])}: {freno['motivo']}"
        p = self.protecciones.get(portal) or Proteccion()
        if p.horario and not p.horario.abierto(momento):
            return f"fuera de horario; se retoma {_local(p.horario.siguiente_apertura(momento).isoformat())}"
        if p.limite_diario and self.ejecuciones_hoy(portal, momento) >= p.limite_diario:
            return f"límite diario alcanzado ({p.limite_diario}); se retoma mañana"
        return None

    def puede_trabajar(self, portal: str) -> bool:
        motivo = self.motivo_espera(portal)
        if motivo and portal not in self._avisados:
            log.warning("%s en pausa: %s", portal, motivo)
            self._avisados.add(portal)
        return motivo is None

    def ejecuciones_hoy(self, portal: str, momento: datetime | None = None) -> int:
        momento = momento or datetime.now(timezone.utc)
        inicio_dia = datetime.combine(momento.astimezone(CDMX).date(), time(0, 0), CDMX).astimezone(timezone.utc)
        fila = self.db.cx.execute(
            """SELECT COUNT(*) AS n FROM ejecucion e JOIN trabajo t ON t.id = e.trabajo_id
               WHERE t.portal = ? AND e.inicio >= ?""",
            (portal, inicio_dia.isoformat(timespec="milliseconds")),
        ).fetchone()
        return int(fila["n"])

    def freno_vigente(self, portal: str, momento: datetime | None = None):
        momento = momento or datetime.now(timezone.utc)
        fila = self.db.cx.execute("SELECT * FROM freno WHERE portal = ?", (portal,)).fetchone()
        if fila and fila["hasta"] and datetime.fromisoformat(fila["hasta"]) > momento:
            return fila
        return None

    def frenos(self) -> list:
        return self.db.cx.execute("SELECT * FROM freno WHERE hasta IS NOT NULL ORDER BY portal").fetchall()

    # ------------------------------------------------------------------ registro
    def despues_de(self, portal: str, final: str, error_codigo: str | None, error: str | None) -> None:
        """Se llama al terminar cada trabajo: decide si hay que frenar el portal."""
        if error_codigo in CODIGOS_FRENO_INMEDIATO:
            self.frenar(portal, f"{error_codigo}: {error or ''}".strip())
            return
        p = self.protecciones.get(portal) or Proteccion()
        if p.frenar_tras_fallos and self.fallos_seguidos(portal) >= p.frenar_tras_fallos:
            self.frenar(portal, f"{p.frenar_tras_fallos} ejecuciones seguidas con error (último: {error_codigo or final})")

    def fallos_seguidos(self, portal: str) -> int:
        fila = self.db.cx.execute("SELECT liberado FROM freno WHERE portal = ?", (portal,)).fetchone()
        desde = (fila["liberado"] if fila and fila["liberado"] else "")
        n = 0
        for r in self.db.cx.execute(
            """SELECT e.resultado FROM ejecucion e JOIN trabajo t ON t.id = e.trabajo_id
               WHERE t.portal = ? AND e.fin IS NOT NULL AND e.inicio >= ? ORDER BY e.id DESC LIMIT 50""",
            (portal, desde),
        ):
            if r["resultado"] in RESULTADOS_ERROR:
                n += 1
            else:
                break
        return n

    def frenar(self, portal: str, motivo: str, momento: datetime | None = None) -> datetime:
        momento = momento or datetime.now(timezone.utc)
        p = self.protecciones.get(portal) or Proteccion()
        if p.horario:
            hasta = p.horario.siguiente_apertura(momento + timedelta(hours=12))
        else:
            hasta = momento + timedelta(hours=24)
        t = ahora()
        with self.db.transaccion():
            self.db.cx.execute(
                """INSERT INTO freno(portal, hasta, motivo, creado) VALUES (?, ?, ?, ?)
                   ON CONFLICT(portal) DO UPDATE SET hasta = excluded.hasta, motivo = excluded.motivo,
                                                     creado = excluded.creado""",
                (portal, hasta.isoformat(timespec="milliseconds"), motivo[:500], t),
            )
        log.error("FRENO %s hasta %s: %s. Para liberarlo: cmrg-bases frenos --liberar %s",
                  portal, _local(hasta.isoformat()), motivo, portal)
        return hasta

    def liberar(self, portal: str) -> bool:
        t = ahora()
        with self.db.transaccion():
            cur = self.db.cx.execute(
                """INSERT INTO freno(portal, hasta, motivo, creado, liberado) VALUES (?, NULL, NULL, ?, ?)
                   ON CONFLICT(portal) DO UPDATE SET hasta = NULL, liberado = excluded.liberado""",
                (portal, t, t),
            )
        self._avisados.discard(portal)
        return cur.rowcount > 0


def _local(iso: str) -> str:
    d = datetime.fromisoformat(iso).astimezone(CDMX)
    return f"{NOMBRE_DIA[d.weekday()]} {d:%d/%m %H:%M}"
