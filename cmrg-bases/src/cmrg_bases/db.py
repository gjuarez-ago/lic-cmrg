"""Persistencia en SQLite (modo WAL). Fuente de verdad local de expedientes, documentos,
versiones, eventos y cola de trabajos. El esquema sigue el modelo lógico del documento de
arquitectura para migrar a PostgreSQL sin rediseñar.

Todas las operaciones se hacen desde el hilo del event loop: son rápidas y así se evita
compartir la conexión entre hilos.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

VERSION_ESQUEMA = 1

ESQUEMA = """
CREATE TABLE IF NOT EXISTS esquema (version INTEGER NOT NULL);

CREATE TABLE IF NOT EXISTS oportunidad (
  id INTEGER PRIMARY KEY,
  portal TEXT NOT NULL,
  numero TEXT NOT NULL,
  url TEXT,
  titulo TEXT,
  dependencia TEXT,
  estado TEXT,
  municipio TEXT,
  unidad TEXT,
  especialidad TEXT,
  tipo_procedimiento TEXT,
  fecha_publicacion TEXT,
  fecha_limite TEXT,
  metadatos TEXT NOT NULL DEFAULT '{}',     -- valores crudos del portal (JSON)
  manual TEXT NOT NULL DEFAULT '{}',        -- valores capturados por una persona; prevalecen
  estado_expediente TEXT NOT NULL DEFAULT 'SIN_DESCARGAR',
  docs_esperados INTEGER,
  docs_obtenidos INTEGER,
  huella_inventario TEXT,
  cambio_detectado TEXT,
  ultima_revision TEXT,
  creado TEXT NOT NULL,
  actualizado TEXT NOT NULL,
  UNIQUE (portal, numero)
);

CREATE TABLE IF NOT EXISTS blob (
  sha256 TEXT PRIMARY KEY,
  bytes INTEGER NOT NULL,
  tipo TEXT NOT NULL,
  mime TEXT,
  ruta TEXT NOT NULL,
  creado TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documento (
  id INTEGER PRIMARY KEY,
  oportunidad_id INTEGER NOT NULL REFERENCES oportunidad(id),
  grupo TEXT NOT NULL DEFAULT '',
  nombre TEXT NOT NULL,
  ruta_en_zip TEXT NOT NULL DEFAULT '',
  padre_id INTEGER REFERENCES documento(id),
  fecha_publicacion TEXT,
  descripcion TEXT,
  url TEXT,
  tipo_documento TEXT,
  estado TEXT NOT NULL DEFAULT 'PENDIENTE',  -- PENDIENTE VERIFICADO ERROR YA_NO_PUBLICADO
  sha256 TEXT REFERENCES blob(sha256),
  version INTEGER NOT NULL DEFAULT 0,
  fecha_verificada TEXT,                     -- fecha publicada que tenía al descargarse
  advertencias TEXT,
  error TEXT,
  observado TEXT NOT NULL,
  UNIQUE (oportunidad_id, grupo, nombre, ruta_en_zip)
);
CREATE INDEX IF NOT EXISTS documento_padre ON documento(padre_id);

CREATE TABLE IF NOT EXISTS documento_version (
  documento_id INTEGER NOT NULL REFERENCES documento(id),
  version INTEGER NOT NULL,
  sha256 TEXT NOT NULL REFERENCES blob(sha256),
  observado TEXT NOT NULL,
  PRIMARY KEY (documento_id, version),
  UNIQUE (documento_id, sha256)
);

CREATE TABLE IF NOT EXISTS evento (
  id INTEGER PRIMARY KEY,
  oportunidad_id INTEGER REFERENCES oportunidad(id),
  trabajo_id INTEGER,
  tipo TEXT NOT NULL,
  detalle TEXT,
  creado TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS evento_oportunidad ON evento(oportunidad_id, creado);

CREATE TABLE IF NOT EXISTS trabajo (
  id INTEGER PRIMARY KEY,
  tipo TEXT NOT NULL DEFAULT 'DESCARGAR',
  portal TEXT NOT NULL,
  numero TEXT NOT NULL,
  url TEXT,
  prioridad INTEGER NOT NULL DEFAULT 0,
  estado TEXT NOT NULL,
  intentos INTEGER NOT NULL DEFAULT 0,
  max_intentos INTEGER NOT NULL,
  forzar INTEGER NOT NULL DEFAULT 0,
  programado_en TEXT NOT NULL,
  resultado TEXT,
  error_codigo TEXT,
  error TEXT,
  creado TEXT NOT NULL,
  actualizado TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS trabajo_activo ON trabajo(portal, numero, tipo)
  WHERE estado IN ('PENDIENTE', 'EN_CURSO', 'REINTENTO', 'ESPERANDO_OPERADOR');
CREATE INDEX IF NOT EXISTS trabajo_listo ON trabajo(estado, programado_en, prioridad);

CREATE TABLE IF NOT EXISTS ejecucion (
  id INTEGER PRIMARY KEY,
  trabajo_id INTEGER NOT NULL REFERENCES trabajo(id),
  intento INTEGER NOT NULL,
  inicio TEXT NOT NULL,
  fin TEXT,
  resultado TEXT,
  error_codigo TEXT,
  error TEXT,
  metricas TEXT
);

-- Lo que piden las bases, con cita y página (requisitos.py). Se puede borrar y volver a generar.
CREATE TABLE IF NOT EXISTS requisitos (
  oportunidad_id INTEGER PRIMARY KEY REFERENCES oportunidad(id),
  huella TEXT NOT NULL,
  datos TEXT NOT NULL,
  creado TEXT NOT NULL
);

-- Qué licitaciones interesan (interes.py) y cuáles ya se avisaron.
CREATE TABLE IF NOT EXISTS busqueda (
  id INTEGER PRIMARY KEY,
  nombre TEXT NOT NULL UNIQUE,
  criterios TEXT NOT NULL,
  activa INTEGER NOT NULL DEFAULT 1,
  creado TEXT NOT NULL,
  actualizado TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS busqueda_hallazgo (
  busqueda_id INTEGER NOT NULL REFERENCES busqueda(id),
  oportunidad_id INTEGER NOT NULL REFERENCES oportunidad(id),
  veredicto TEXT NOT NULL,
  visto TEXT NOT NULL,
  PRIMARY KEY (busqueda_id, oportunidad_id)
);
"""

# Campos de oportunidad que se pueden actualizar desde el código.
_CAMPOS_OPORTUNIDAD = {
    "url", "titulo", "dependencia", "estado", "municipio", "unidad", "especialidad",
    "tipo_procedimiento", "fecha_publicacion", "fecha_limite", "metadatos", "manual",
    "estado_expediente", "docs_esperados", "docs_obtenidos", "huella_inventario",
    "cambio_detectado", "ultima_revision",
}


def ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _json(valor: Any) -> str:
    return json.dumps(valor, ensure_ascii=False, sort_keys=True, default=str)


# Con la hora límite leída de las bases, que usa fechas.limite_de.
OPORTUNIDADES = """SELECT o.*, (SELECT json_extract(r.datos, '$.limite') FROM requisitos r
                              WHERE r.oportunidad_id = o.id) AS limite_bases FROM oportunidad o"""


class BaseDatos:
    def __init__(self, path: Path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.cx = sqlite3.connect(path, timeout=30, isolation_level=None)  # autocommit; transacciones explícitas
        self.cx.row_factory = sqlite3.Row
        self.cx.execute("PRAGMA journal_mode=WAL")
        self.cx.execute("PRAGMA foreign_keys=ON")
        self.cx.execute("PRAGMA busy_timeout=30000")
        self._migrar()

    def cerrar(self) -> None:
        self.cx.close()

    def _migrar(self) -> None:
        self.cx.executescript(ESQUEMA)
        fila = self.cx.execute("SELECT version FROM esquema").fetchone()
        if fila is None:
            self.cx.execute("INSERT INTO esquema(version) VALUES (?)", (VERSION_ESQUEMA,))
        elif fila["version"] > VERSION_ESQUEMA:
            raise RuntimeError(
                f"La base {self.path} es de una versión más nueva ({fila['version']}); actualiza cmrg-bases."
            )

    def transaccion(self):
        return _Transaccion(self.cx)

    # ---------------------------------------------------------------- oportunidades
    def asegurar_oportunidad(self, portal: str, numero: str, url: str | None = None,
                             manual: dict | None = None) -> int:
        t = ahora()
        self.cx.execute(
            """INSERT INTO oportunidad(portal, numero, url, creado, actualizado)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(portal, numero) DO UPDATE SET
                 url = COALESCE(excluded.url, oportunidad.url)""",
            (portal, numero, url, t, t),
        )
        fila = self.cx.execute(
            "SELECT id, manual FROM oportunidad WHERE portal = ? AND numero = ?", (portal, numero)
        ).fetchone()
        if manual:
            combinado = {**json.loads(fila["manual"] or "{}"), **{k: v for k, v in manual.items() if v}}
            self.actualizar_oportunidad(fila["id"], manual=combinado)
        return int(fila["id"])

    def actualizar_oportunidad(self, oportunidad_id: int, **campos: Any) -> None:
        desconocidos = set(campos) - _CAMPOS_OPORTUNIDAD
        if desconocidos:
            raise ValueError(f"Campos no válidos: {desconocidos}")
        if not campos:
            return
        valores = {k: (_json(v) if k in ("metadatos", "manual") else v) for k, v in campos.items()}
        asignaciones = ", ".join(f"{k} = ?" for k in valores)
        self.cx.execute(
            f"UPDATE oportunidad SET {asignaciones}, actualizado = ? WHERE id = ?",
            (*valores.values(), ahora(), oportunidad_id),
        )

    def oportunidad(self, oportunidad_id: int) -> sqlite3.Row:
        return self.cx.execute("SELECT * FROM oportunidad WHERE id = ?", (oportunidad_id,)).fetchone()

    def buscar_oportunidad(self, portal: str, numero: str) -> sqlite3.Row | None:
        return self.cx.execute(
            "SELECT * FROM oportunidad WHERE portal = ? AND numero = ?", (portal, numero)
        ).fetchone()

    def oportunidades(self, portal: str | None = None) -> list[sqlite3.Row]:
        if portal:
            return self.cx.execute(
                OPORTUNIDADES + " WHERE portal = ? ORDER BY portal, numero", (portal,)
            ).fetchall()
        return self.cx.execute(OPORTUNIDADES + " ORDER BY portal, numero").fetchall()

    # ---------------------------------------------------------------- blobs y documentos
    def registrar_blob(self, sha256: str, bytes_: int, tipo: str, mime: str, ruta: str) -> None:
        self.cx.execute(
            # Mismo contenido con otro tipo: se reconoció mal antes y ahora se corrige.
            """INSERT INTO blob(sha256, bytes, tipo, mime, ruta, creado) VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(sha256) DO UPDATE SET tipo = excluded.tipo, mime = excluded.mime, ruta = excluded.ruta
               WHERE tipo <> excluded.tipo""",
            (sha256, bytes_, tipo, mime, ruta, ahora()),
        )

    def asegurar_documento(self, oportunidad_id: int, grupo: str, nombre: str, *, ruta_en_zip: str = "",
                           padre_id: int | None = None, fecha_publicacion: str | None = None,
                           descripcion: str | None = None, url: str | None = None,
                           tipo_documento: str | None = None) -> int:
        t = ahora()
        self.cx.execute(
            """INSERT INTO documento(oportunidad_id, grupo, nombre, ruta_en_zip, padre_id, fecha_publicacion,
                                     descripcion, url, tipo_documento, observado)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(oportunidad_id, grupo, nombre, ruta_en_zip) DO UPDATE SET
                 padre_id = COALESCE(excluded.padre_id, documento.padre_id),
                 fecha_publicacion = COALESCE(excluded.fecha_publicacion, documento.fecha_publicacion),
                 descripcion = COALESCE(excluded.descripcion, documento.descripcion),
                 url = COALESCE(excluded.url, documento.url),
                 tipo_documento = COALESCE(excluded.tipo_documento, documento.tipo_documento),
                 estado = CASE WHEN documento.estado = 'YA_NO_PUBLICADO' THEN
                            CASE WHEN documento.sha256 IS NULL THEN 'PENDIENTE' ELSE 'VERIFICADO' END
                          ELSE documento.estado END,
                 observado = excluded.observado""",
            (oportunidad_id, grupo, nombre, ruta_en_zip, padre_id, fecha_publicacion, descripcion, url,
             tipo_documento, t),
        )
        return int(self.cx.execute(
            "SELECT id FROM documento WHERE oportunidad_id = ? AND grupo = ? AND nombre = ? AND ruta_en_zip = ?",
            (oportunidad_id, grupo, nombre, ruta_en_zip),
        ).fetchone()["id"])

    def documento(self, documento_id: int) -> sqlite3.Row:
        return self.cx.execute("SELECT * FROM documento WHERE id = ?", (documento_id,)).fetchone()

    def buscar_documento(self, oportunidad_id: int, grupo: str, nombre: str, ruta_en_zip: str = "") -> sqlite3.Row | None:
        return self.cx.execute(
            "SELECT * FROM documento WHERE oportunidad_id = ? AND grupo = ? AND nombre = ? AND ruta_en_zip = ?",
            (oportunidad_id, grupo, nombre, ruta_en_zip),
        ).fetchone()

    def registrar_version(self, documento_id: int, sha256: str, advertencias: Iterable[str] = (),
                          fecha_publicacion: str | None = None) -> tuple[int, bool]:
        """Asocia el contenido al documento. Devuelve (versión, es_cambio). Una versión
        nueva se crea solo si el contenido es distinto al de cualquier versión previa."""
        t = ahora()
        with self.transaccion():
            previa = self.cx.execute(
                "SELECT version FROM documento_version WHERE documento_id = ? AND sha256 = ?",
                (documento_id, sha256),
            ).fetchone()
            doc = self.documento(documento_id)
            if previa:
                version, cambio = int(previa["version"]), doc["sha256"] not in (None, sha256)
            else:
                version = int(self.cx.execute(
                    "SELECT COALESCE(MAX(version), 0) + 1 AS v FROM documento_version WHERE documento_id = ?",
                    (documento_id,),
                ).fetchone()["v"])
                self.cx.execute(
                    "INSERT INTO documento_version(documento_id, version, sha256, observado) VALUES (?, ?, ?, ?)",
                    (documento_id, version, sha256, t),
                )
                cambio = doc["sha256"] is not None
            self.cx.execute(
                """UPDATE documento SET sha256 = ?, version = ?, estado = 'VERIFICADO', error = NULL,
                     advertencias = ?, fecha_verificada = ?, observado = ? WHERE id = ?""",
                (sha256, version, _json(list(advertencias)) if advertencias else None, fecha_publicacion, t,
                 documento_id),
            )
        return version, cambio

    def marcar_documento_error(self, documento_id: int, error: str) -> None:
        # Si ya había una versión válida se conserva; solo se anota el error del intento.
        self.cx.execute(
            """UPDATE documento SET error = ?, observado = ?,
                 estado = CASE WHEN sha256 IS NULL THEN 'ERROR' ELSE estado END
               WHERE id = ?""",
            (error[:2000], ahora(), documento_id),
        )

    def marcar_no_publicados(self, oportunidad_id: int, vigentes: set[int]) -> int:
        """Documentos de primer nivel que el portal ya no lista (se conservan, no se borran)."""
        filas = self.cx.execute(
            "SELECT id FROM documento WHERE oportunidad_id = ? AND padre_id IS NULL AND estado != 'YA_NO_PUBLICADO'",
            (oportunidad_id,),
        ).fetchall()
        quitar = [f["id"] for f in filas if f["id"] not in vigentes]
        for i in quitar:
            self.cx.execute("UPDATE documento SET estado = 'YA_NO_PUBLICADO' WHERE id = ?", (i,))
        return len(quitar)

    def marcar_hijos_no_vigentes(self, padre_id: int, vigentes: set[int]) -> int:
        """Miembros de una versión anterior del ZIP que ya no vienen en la actual."""
        filas = self.cx.execute(
            "SELECT id FROM documento WHERE padre_id = ? AND estado != 'YA_NO_PUBLICADO'", (padre_id,)
        ).fetchall()
        quitar = [f["id"] for f in filas if f["id"] not in vigentes]
        for i in quitar:
            self.cx.execute("UPDATE documento SET estado = 'YA_NO_PUBLICADO' WHERE id = ?", (i,))
        return len(quitar)

    def documentos(self, oportunidad_id: int) -> list[sqlite3.Row]:
        return self.cx.execute(
            """SELECT d.*, b.ruta AS blob_ruta, b.tipo AS blob_tipo, b.bytes AS blob_bytes
               FROM documento d LEFT JOIN blob b ON b.sha256 = d.sha256
               WHERE d.oportunidad_id = ? ORDER BY d.padre_id IS NOT NULL, d.grupo, d.nombre, d.ruta_en_zip""",
            (oportunidad_id,),
        ).fetchall()

    def tiene_hijos(self, documento_id: int) -> bool:
        return self.cx.execute(
            "SELECT 1 FROM documento WHERE padre_id = ? AND estado = 'VERIFICADO' LIMIT 1", (documento_id,)
        ).fetchone() is not None

    # ---------------------------------------------------------------- eventos
    def evento(self, tipo: str, detalle: Any = None, oportunidad_id: int | None = None,
               trabajo_id: int | None = None) -> None:
        self.cx.execute(
            "INSERT INTO evento(oportunidad_id, trabajo_id, tipo, detalle, creado) VALUES (?, ?, ?, ?, ?)",
            (oportunidad_id, trabajo_id, tipo, _json(detalle) if detalle is not None else None, ahora()),
        )

    def eventos(self, oportunidad_id: int, limite: int = 50) -> list[sqlite3.Row]:
        return self.cx.execute(
            "SELECT * FROM evento WHERE oportunidad_id = ? ORDER BY id DESC LIMIT ?", (oportunidad_id, limite)
        ).fetchall()


class _Transaccion:
    """BEGIN IMMEDIATE / COMMIT / ROLLBACK, reentrante."""

    def __init__(self, cx: sqlite3.Connection):
        self.cx = cx
        self.propia = False

    def __enter__(self):
        if not self.cx.in_transaction:
            self.cx.execute("BEGIN IMMEDIATE")
            self.propia = True
        return self.cx

    def __exit__(self, tipo, *_):
        if self.propia:
            self.cx.execute("ROLLBACK" if tipo else "COMMIT")
        return False
