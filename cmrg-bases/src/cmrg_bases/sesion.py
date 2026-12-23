"""Sesión de trabajo de un expediente: lo que el motor le presta a un conector.

Es el único camino para persistir: valida cada archivo, lo guarda en el almacén por
SHA-256, registra versión y documento, y extrae ZIP de forma segura. El progreso se
guarda archivo por archivo, así un reintento solo baja lo que falta."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from .almacen import Almacen
from .clasificacion import Clasificador
from .config import Portal, Settings
from .conectores.base import DocEsperado
from .conectores.util import Captura
from .db import BaseDatos
from .errores import ArchivoRechazado, ErrorBases, ErrorTransitorio
from .navegador import (Limitador, PoolNavegador, capturar_estado_sesion, escribir_estado_sesion,
                        leer_estado_sesion)
from .validacion import extraer_zip, validar_archivo

log = logging.getLogger("cmrg_bases.sesion")

ESTADOS_COMPLETOS = ("COMPLETO", "VERIFICADO_SIN_CONTEO")


@dataclass
class Guardado:
    documento_id: int
    sha256: str
    tipo: str
    version: int
    cambio: bool
    miembros_ok: int = 0
    miembros_error: int = 0


class Sesion:
    def __init__(self, *, settings: Settings, portal: Portal, db: BaseDatos, almacen: Almacen,
                 clasificador: Clasificador, limitador: Limitador, pool: PoolNavegador | None,
                 trabajo_id: int, oportunidad_id: int, forzar: bool = False):
        self.settings = settings
        self.portal = portal
        self.db = db
        self.almacen = almacen
        self.clasificador = clasificador
        self.limitador = limitador
        self.pool = pool
        self.trabajo_id = trabajo_id
        self.oportunidad_id = oportunidad_id
        self.forzar = forzar
        self.contexto = None
        self._cm_contexto = None
        self.vigentes: set[int] = set()
        self.metricas: dict[str, Any] = {"descargados": 0, "bytes": 0, "reutilizados": 0, "errores": 0,
                                         "versiones_nuevas": 0}
        op = db.oportunidad(oportunidad_id)
        self.huella_previa: str | None = op["huella_inventario"]
        self.estado_previo: str = op["estado_expediente"]

    # ------------------------------------------------------------------ navegador
    async def _asegurar_contexto(self):
        if self.contexto is None:
            if self.pool is None:
                raise RuntimeError("Este trabajo no tiene navegador disponible.")
            self._cm_contexto = self.pool.contexto(self.portal.navegador_visible, self.portal.sigilo,
                                                   self._ruta_sesion())
            self.contexto = await self._cm_contexto.__aenter__()
        return self.contexto

    async def pagina(self):
        ctx = await self._asegurar_contexto()
        p = await ctx.new_page()
        p.set_default_timeout(self.portal.timeout_navegacion_s * 1000)
        p.set_default_navigation_timeout(self.portal.timeout_navegacion_s * 1000)
        return p

    def hay_sesion_guardada(self) -> bool:
        ruta = self._ruta_sesion()
        return ruta is not None and leer_estado_sesion(ruta) is not None

    def _ruta_sesion(self) -> Path | None:
        return self.settings.ruta_sesion(self.portal.codigo) if self.portal.sesion_guardada else None

    async def cerrar(self) -> None:
        ruta = self._ruta_sesion()
        if ruta is not None and self.contexto is not None and ruta.exists():
            # El portal pudo renovar tokens durante el trabajo: se guarda la versión vigente.
            try:
                escribir_estado_sesion(ruta, await capturar_estado_sesion(self.contexto))
            except Exception as e:  # noqa: BLE001 - no impide cerrar el trabajo
                log.warning("No se pudo actualizar la sesión guardada de %s: %s", self.portal.codigo, e)
        if self._cm_contexto is not None:
            await self._cm_contexto.__aexit__(None, None, None)
            self._cm_contexto = None
            self.contexto = None

    async def pausa(self) -> None:
        await self.limitador.esperar()

    def alerta_operador(self, mensaje: str) -> None:
        log.warning("ATENCIÓN OPERADOR [%s %s]: %s", self.portal.codigo, self._numero(), mensaje)
        print(f"\n{'=' * 70}\n  ATENCIÓN ({self.portal.nombre}): {mensaje}\n{'=' * 70}\n", flush=True)
        if sys.platform == "win32":
            try:
                import winsound

                winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
            except Exception:  # noqa: BLE001
                pass

    def _numero(self) -> str:
        return self.db.oportunidad(self.oportunidad_id)["numero"]

    # ------------------------------------------------------------------ inventario
    @staticmethod
    def huella(inventario: list[DocEsperado], esperados: int | None) -> str:
        canon = sorted(
            [d.grupo.strip().lower(), d.nombre.strip().lower(), (d.fecha or "").strip()] for d in inventario
        )
        return hashlib.sha256(json.dumps([canon, esperados], ensure_ascii=False).encode()).hexdigest()

    def sin_cambios(self, huella: str) -> bool:
        """True si el inventario no cambió desde una descarga completa: evita bajar (y
        resolver CAPTCHAs) de nuevo. --forzar lo ignora."""
        return (not self.forzar and self.huella_previa == huella and self.estado_previo in ESTADOS_COMPLETOS)

    def registrar_inventario(self, docs: list[DocEsperado]) -> None:
        for d in docs:
            self.vigentes.add(self._asegurar_doc(d))

    def _asegurar_doc(self, d: DocEsperado, padre_id: int | None = None, ruta_en_zip: str = "") -> int:
        return self.db.asegurar_documento(
            self.oportunidad_id, d.grupo, d.nombre, ruta_en_zip=ruta_en_zip, padre_id=padre_id,
            fecha_publicacion=d.fecha, descripcion=d.descripcion, url=d.url,
            tipo_documento=self.clasificador.tipo_documento(d.nombre, d.descripcion),
        )

    def ya_verificado(self, d: DocEsperado) -> bool:
        """El documento ya está en el almacén con la misma fecha publicada."""
        if self.forzar:
            return False
        fila = self.db.buscar_documento(self.oportunidad_id, d.grupo, d.nombre)
        if not fila or fila["estado"] != "VERIFICADO" or not fila["sha256"]:
            return False
        if (fila["fecha_verificada"] or None) != (d.fecha or None):
            return False
        blob = self.db.cx.execute("SELECT ruta FROM blob WHERE sha256 = ?", (fila["sha256"],)).fetchone()
        if not blob or not Path(blob["ruta"]).exists():
            return False
        self.vigentes.add(int(fila["id"]))
        self.metricas["reutilizados"] += 1
        return True

    def error_documento(self, d: DocEsperado, exc: BaseException) -> None:
        doc_id = self._asegurar_doc(d)
        self.vigentes.add(doc_id)
        codigo = getattr(exc, "codigo", type(exc).__name__)
        self.db.marcar_documento_error(doc_id, f"{codigo}: {exc}")
        self.metricas["errores"] += 1
        log.warning("Documento con error [%s] %s: %s", self.portal.codigo, d.nombre, exc)

    def contar_verificados(self, docs: list[DocEsperado]) -> int:
        n = 0
        for d in docs:
            f = self.db.buscar_documento(self.oportunidad_id, d.grupo, d.nombre)
            if f and f["estado"] == "VERIFICADO":
                n += 1
        return n

    def evento(self, tipo: str, detalle: Any = None) -> None:
        self.db.evento(tipo, detalle, oportunidad_id=self.oportunidad_id, trabajo_id=self.trabajo_id)

    # ------------------------------------------------------------------ guardar archivos
    async def guardar(self, captura: Captura, doc: DocEsperado) -> Guardado:
        """Valida y guarda un archivo capturado; si es ZIP, extrae y registra su contenido."""
        limites = self.settings.archivos
        if not doc.nombre:
            doc.nombre = captura.nombre_sugerido or "documento"
        tmp = self.almacen.nuevo_temporal()
        try:
            if captura.descarga is not None:
                try:
                    await captura.descarga.save_as(str(tmp))
                except Exception as e:  # noqa: BLE001
                    raise ErrorTransitorio(f"La descarga no se completó: {e}") from e
            elif captura.contenido is not None:
                if len(captura.contenido) > limites.bytes_max_archivo:
                    raise ArchivoRechazado("El archivo excede el tamaño máximo permitido.")
                await asyncio.to_thread(tmp.write_bytes, captura.contenido)
            else:
                raise ErrorTransitorio("Captura vacía.")
            nombre_tipo = doc.nombre if PurePosixPath(doc.nombre).suffix else (captura.nombre_sugerido or doc.nombre)
            info = await asyncio.to_thread(validar_archivo, tmp, limites, nombre_tipo)
            ruta_blob, nuevo = await asyncio.to_thread(self.almacen.guardar_blob, tmp, info)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise

        self.db.registrar_blob(info.sha256, info.bytes, info.tipo, info.mime, str(ruta_blob))
        doc_id = self._asegurar_doc(doc)
        self.vigentes.add(doc_id)
        version, cambio = self.db.registrar_version(doc_id, info.sha256, info.advertencias, doc.fecha)
        self.metricas["descargados"] += 1
        self.metricas["bytes"] += info.bytes
        if cambio:
            self.metricas["versiones_nuevas"] += 1
            self.evento("DOCUMENTO_MODIFICADO", {"documento": doc.nombre, "grupo": doc.grupo, "version": version,
                                                 "sha256": info.sha256})
        guardado = Guardado(doc_id, info.sha256, info.tipo, version, cambio)

        if info.tipo == "zip":
            await self._registrar_zip(ruta_blob, doc, doc_id, guardado)
        return guardado

    async def _registrar_zip(self, ruta_blob: Path, doc: DocEsperado, doc_id: int, guardado: Guardado) -> None:
        limites = self.settings.archivos
        miembros = await asyncio.to_thread(extraer_zip, ruta_blob, limites, self.almacen.nuevo_temporal)
        por_ruta: dict[str, int] = {}
        vigentes_hijos: dict[int, set[int]] = {doc_id: set()}
        for m in miembros:
            padre = por_ruta.get(m.padre_ruta, doc_id) if m.padre_ruta else doc_id
            hijo = DocEsperado(grupo=doc.grupo, nombre=PurePosixPath(m.ruta).name, fecha=doc.fecha)
            hijo_id = self._asegurar_doc(hijo, padre_id=padre, ruta_en_zip=m.ruta)
            vigentes_hijos.setdefault(padre, set()).add(hijo_id)
            por_ruta[m.ruta] = hijo_id
            primer_nivel = not m.padre_ruta
            if m.error or m.info is None or m.temporal is None:
                self.db.marcar_documento_error(hijo_id, m.error or "Miembro no legible.")
                if primer_nivel:
                    guardado.miembros_error += 1
                continue
            try:
                ruta, _ = await asyncio.to_thread(self.almacen.guardar_blob, m.temporal, m.info)
            except OSError as e:
                m.temporal.unlink(missing_ok=True)
                self.db.marcar_documento_error(hijo_id, f"No se pudo guardar: {e}")
                if primer_nivel:
                    guardado.miembros_error += 1
                continue
            self.db.registrar_blob(m.info.sha256, m.info.bytes, m.info.tipo, m.info.mime, str(ruta))
            _, cambio = self.db.registrar_version(hijo_id, m.info.sha256, m.info.advertencias, doc.fecha)
            if cambio:
                self.evento("DOCUMENTO_MODIFICADO", {"documento": m.ruta, "dentro_de": doc.nombre})
            if primer_nivel:
                guardado.miembros_ok += 1
        for padre, hijos in vigentes_hijos.items():
            self.db.marcar_hijos_no_vigentes(padre, hijos)


def describir_error(exc: BaseException) -> tuple[str, str]:
    if isinstance(exc, ErrorBases):
        return exc.codigo, str(exc)
    return type(exc).__name__, str(exc)
