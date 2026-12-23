"""Cola persistente de trabajos sobre SQLite.

Estados: PENDIENTE -> EN_CURSO -> COMPLETO | PARCIAL | SIN_DOCUMENTOS | FALLIDO
                                 -> REINTENTO (programado con backoff) -> EN_CURSO ...
                                 -> ESPERANDO_OPERADOR (requiere una persona; no gasta intentos)
         CANCELADO en cualquier momento previo al fin.

Semántica "al menos una vez": si el proceso muere, los EN_CURSO vuelven a la cola al
arrancar (el candado de proceso garantiza que no hay otro motor usándolos). La
escritura de resultados es idempotente por (oportunidad, documento, sha256).
"""
from __future__ import annotations

import random
import sqlite3
from datetime import datetime, timedelta, timezone

from .config import Reintentos
from .db import BaseDatos, ahora

ACTIVOS = ("PENDIENTE", "EN_CURSO", "REINTENTO", "ESPERANDO_OPERADOR")
FINALES = ("COMPLETO", "PARCIAL", "SIN_DOCUMENTOS", "FALLIDO", "CANCELADO")


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds")


def backoff(intento: int, cfg: Reintentos, azar: random.Random | None = None) -> float:
    """Exponencial con jitter completo: U(0.5, 1) * base * 2^(intento-1), con tope."""
    azar = azar or random
    bruto = min(cfg.espera_max_s, cfg.espera_base_s * (2 ** max(0, intento - 1)))
    return bruto * (0.5 + azar.random() / 2)


class Cola:
    def __init__(self, db: BaseDatos, reintentos: Reintentos):
        self.db = db
        self.cx = db.cx
        self.reintentos = reintentos

    # ------------------------------------------------------------------ alta
    def encolar(self, portal: str, numero: str, url: str | None = None, prioridad: int = 0,
                forzar: bool = False) -> tuple[int, bool]:
        """Devuelve (id, creado). Si ya hay un trabajo activo para el mismo expediente,
        no se duplica: se devuelve el existente (y se sube su prioridad si aplica)."""
        t = ahora()
        with self.db.transaccion():
            existente = self.cx.execute(
                f"SELECT id, prioridad FROM trabajo WHERE portal = ? AND numero = ? AND tipo = 'DESCARGAR' "
                f"AND estado IN ({','.join('?' * len(ACTIVOS))})",
                (portal, numero, *ACTIVOS),
            ).fetchone()
            if existente:
                self.cx.execute(
                    "UPDATE trabajo SET prioridad = MAX(prioridad, ?), url = COALESCE(?, url), "
                    "forzar = MAX(forzar, ?), actualizado = ? WHERE id = ?",
                    (prioridad, url, int(forzar), t, existente["id"]),
                )
                return int(existente["id"]), False
            cur = self.cx.execute(
                """INSERT INTO trabajo(portal, numero, url, prioridad, estado, max_intentos, forzar,
                                       programado_en, creado, actualizado)
                   VALUES (?, ?, ?, ?, 'PENDIENTE', ?, ?, ?, ?, ?)""",
                (portal, numero, url, prioridad, self.reintentos.maximo, int(forzar), t, t, t),
            )
            return int(cur.lastrowid), True

    # ------------------------------------------------------------------ ejecución
    def recuperar_en_curso(self) -> int:
        """Llamar solo con el candado de proceso tomado."""
        cur = self.cx.execute(
            "UPDATE trabajo SET estado = 'REINTENTO', programado_en = ?, actualizado = ?, "
            "error = COALESCE(error, '') || ' [interrumpido: se reanuda]' WHERE estado = 'EN_CURSO'",
            (ahora(), ahora()),
        )
        return cur.rowcount

    def tomar(self, portales: list[str]) -> sqlite3.Row | None:
        """Toma el siguiente trabajo listo de alguno de los portales dados, por prioridad
        y antigüedad. Cuenta el intento al tomarlo."""
        if not portales:
            return None
        t = ahora()
        with self.db.transaccion():
            fila = self.cx.execute(
                f"""SELECT id FROM trabajo
                    WHERE estado IN ('PENDIENTE', 'REINTENTO') AND programado_en <= ?
                      AND portal IN ({','.join('?' * len(portales))})
                    ORDER BY prioridad DESC, programado_en, id LIMIT 1""",
                (t, *portales),
            ).fetchone()
            if not fila:
                return None
            self.cx.execute(
                "UPDATE trabajo SET estado = 'EN_CURSO', intentos = intentos + 1, actualizado = ? WHERE id = ?",
                (t, fila["id"]),
            )
            return self.cx.execute("SELECT * FROM trabajo WHERE id = ?", (fila["id"],)).fetchone()

    def proximo_programado(self, portales: list[str]) -> str | None:
        if not portales:
            return None
        fila = self.cx.execute(
            f"SELECT MIN(programado_en) AS p FROM trabajo WHERE estado IN ('PENDIENTE','REINTENTO') "
            f"AND portal IN ({','.join('?' * len(portales))})",
            portales,
        ).fetchone()
        return fila["p"] if fila else None

    def terminar(self, trabajo_id: int, estado: str, resultado: str | None = None,
                 error_codigo: str | None = None, error: str | None = None) -> None:
        assert estado in FINALES, estado
        self.cx.execute(
            "UPDATE trabajo SET estado = ?, resultado = ?, error_codigo = ?, error = ?, actualizado = ? WHERE id = ?",
            (estado, resultado, error_codigo, (error or "")[:2000] or None, ahora(), trabajo_id),
        )

    def reintentar_o_fallar(self, trabajo: sqlite3.Row, error_codigo: str, error: str,
                            estado_final: str = "FALLIDO") -> str:
        """Programa un reintento con backoff si quedan intentos; si no, deja el estado final."""
        fila = self.cx.execute("SELECT intentos, max_intentos FROM trabajo WHERE id = ?", (trabajo["id"],)).fetchone()
        if fila["intentos"] < fila["max_intentos"]:
            espera = backoff(fila["intentos"], self.reintentos)
            cuando = _iso(datetime.now(timezone.utc) + timedelta(seconds=espera))
            self.cx.execute(
                "UPDATE trabajo SET estado = 'REINTENTO', programado_en = ?, error_codigo = ?, error = ?, "
                "actualizado = ? WHERE id = ?",
                (cuando, error_codigo, error[:2000], ahora(), trabajo["id"]),
            )
            return "REINTENTO"
        self.terminar(trabajo["id"], estado_final, error_codigo=error_codigo, error=error)
        return estado_final

    def esperar_operador(self, trabajo_id: int, motivo: str) -> None:
        # No consume el intento: la causa no es una falla del sistema.
        self.cx.execute(
            "UPDATE trabajo SET estado = 'ESPERANDO_OPERADOR', intentos = MAX(intentos - 1, 0), "
            "error_codigo = 'OPERADOR', error = ?, actualizado = ? WHERE id = ?",
            (motivo[:2000], ahora(), trabajo_id),
        )

    # ------------------------------------------------------------------ administración
    def reactivar(self, *, ids: list[int] | None = None, estados: list[str] | None = None,
                  portal: str | None = None) -> int:
        """Devuelve trabajos a PENDIENTE (p. ej. los que esperaban operador o fallaron)."""
        condiciones, params = [], []
        if ids:
            condiciones.append(f"id IN ({','.join('?' * len(ids))})")
            params += ids
        if estados:
            condiciones.append(f"estado IN ({','.join('?' * len(estados))})")
            params += estados
        if portal:
            condiciones.append("portal = ?")
            params.append(portal)
        if not condiciones:
            raise ValueError("Indica ids, estados o portal.")
        condiciones.append("estado != 'EN_CURSO'")
        t = ahora()
        reactivados = 0
        with self.db.transaccion():
            filas = self.cx.execute(
                f"SELECT id, portal, numero, estado FROM trabajo WHERE {' AND '.join(condiciones)}", params
            ).fetchall()
            for f in filas:
                if f["estado"] in ("PENDIENTE", "REINTENTO", "ESPERANDO_OPERADOR"):
                    self.cx.execute(
                        "UPDATE trabajo SET estado = 'PENDIENTE', intentos = 0, programado_en = ?, actualizado = ? "
                        "WHERE id = ?", (t, t, f["id"]),
                    )
                    reactivados += 1
                elif f["estado"] in FINALES:
                    # Un trabajo terminado no se reabre: se crea otro, conservando el historial.
                    activo = self.cx.execute(
                        f"SELECT 1 FROM trabajo WHERE portal = ? AND numero = ? AND tipo = 'DESCARGAR' "
                        f"AND estado IN ({','.join('?' * len(ACTIVOS))})",
                        (f["portal"], f["numero"], *ACTIVOS),
                    ).fetchone()
                    if not activo:
                        viejo = self.cx.execute("SELECT * FROM trabajo WHERE id = ?", (f["id"],)).fetchone()
                        self.cx.execute(
                            """INSERT INTO trabajo(portal, numero, url, prioridad, estado, max_intentos, forzar,
                                                   programado_en, creado, actualizado)
                               VALUES (?, ?, ?, ?, 'PENDIENTE', ?, ?, ?, ?, ?)""",
                            (viejo["portal"], viejo["numero"], viejo["url"], viejo["prioridad"],
                             self.reintentos.maximo, viejo["forzar"], t, t, t),
                        )
                        reactivados += 1
        return reactivados

    def cancelar(self, ids: list[int]) -> int:
        cur = self.cx.execute(
            f"UPDATE trabajo SET estado = 'CANCELADO', actualizado = ? WHERE id IN ({','.join('?' * len(ids))}) "
            f"AND estado IN ('PENDIENTE', 'REINTENTO', 'ESPERANDO_OPERADOR')",
            (ahora(), *ids),
        )
        return cur.rowcount

    def resumen(self) -> list[sqlite3.Row]:
        return self.cx.execute(
            "SELECT portal, estado, COUNT(*) AS n FROM trabajo GROUP BY portal, estado ORDER BY portal, estado"
        ).fetchall()

    def listar(self, estados: list[str] | None = None, portal: str | None = None, limite: int = 100) -> list[sqlite3.Row]:
        condiciones, params = [], []
        if estados:
            condiciones.append(f"estado IN ({','.join('?' * len(estados))})")
            params += estados
        if portal:
            condiciones.append("portal = ?")
            params.append(portal)
        where = f"WHERE {' AND '.join(condiciones)}" if condiciones else ""
        return self.cx.execute(
            f"SELECT * FROM trabajo {where} ORDER BY id DESC LIMIT ?", (*params, limite)
        ).fetchall()

    # ------------------------------------------------------------------ bitácora de ejecución
    def iniciar_ejecucion(self, trabajo: sqlite3.Row) -> int:
        cur = self.cx.execute(
            "INSERT INTO ejecucion(trabajo_id, intento, inicio) VALUES (?, ?, ?)",
            (trabajo["id"], trabajo["intentos"], ahora()),
        )
        return int(cur.lastrowid)

    def cerrar_ejecucion(self, ejecucion_id: int, resultado: str, error_codigo: str | None = None,
                         error: str | None = None, metricas: str | None = None) -> None:
        self.cx.execute(
            "UPDATE ejecucion SET fin = ?, resultado = ?, error_codigo = ?, error = ?, metricas = ? WHERE id = ?",
            (ahora(), resultado, error_codigo, (error or "")[:2000] or None, metricas, ejecucion_id),
        )
