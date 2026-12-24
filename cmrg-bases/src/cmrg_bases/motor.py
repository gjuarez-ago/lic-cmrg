"""Motor: toma trabajos de la cola y los ejecuta en paralelo entre portales, respetando
el cupo de cada portal, el límite global y la pausa mínima entre acciones."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import IO

from .almacen import Almacen
from .clasificacion import Clasificador
from .cola import Cola
from .conectores import Referencia, Resultado, crear
from .config import Settings
from .db import BaseDatos, ahora
from .errores import (ArchivoRechazado, ErrorBloqueo, ErrorConfiguracion, ErrorEstructura, ErrorTransitorio,
                      NoEncontrado, OperadorRequerido)
from .guardia import Guardia
from .navegador import Limitador, PoolNavegador
from .sesion import Sesion, describir_error

log = logging.getLogger("cmrg_bases.motor")

TIEMPO_MAX_TRABAJO_S = 3600


class CandadoProceso:
    """Impide dos motores sobre la misma carpeta de datos. Lo libera el sistema operativo
    si el proceso muere, así que no deja candados colgados."""

    def __init__(self, path: Path):
        self.path = path
        self._f: IO | None = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._f = open(self.path, "a+")
        try:
            if sys.platform == "win32":
                import msvcrt

                self._f.seek(0)
                msvcrt.locking(self._f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self._f.close()
            raise ErrorConfiguracion(
                f"Ya hay otro proceso de cmrg-bases trabajando sobre {self.path.parent}. Espera a que termine."
            ) from None
        return self

    def __exit__(self, *_):
        if self._f:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    self._f.seek(0)
                    msvcrt.locking(self._f.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            self._f.close()


def estado_expediente(res: Resultado, estado_previo: str) -> str:
    if res.sin_cambios:
        return estado_previo
    if res.esperados is None:
        return "VERIFICADO_SIN_CONTEO" if res.obtenidos > 0 else "SIN_DOCUMENTOS"
    if res.esperados == 0:
        return "SIN_DOCUMENTOS"
    if res.obtenidos == res.esperados:
        return "COMPLETO"
    if res.obtenidos > res.esperados:
        return "CONTEO_NO_COINCIDE"
    return "PARCIAL" if res.obtenidos > 0 else "FALLIDO"


class Motor:
    def __init__(self, settings: Settings, db: BaseDatos | None = None):
        self.settings = settings
        self.db = db or BaseDatos(settings.db_path)
        self.cola = Cola(self.db, settings.reintentos)
        self.almacen = Almacen(settings.datos)
        self.clasificador = Clasificador(settings.clasificacion)
        self.limitadores = {c: Limitador(p.pausa_s, p.pausa_max_s) for c, p in settings.portales.items()}
        self.guardia = Guardia(self.db, {c: p.proteccion for c, p in settings.portales.items() if p.proteccion})

    # ------------------------------------------------------------------ bucle principal
    async def correr(self, portales: list[str] | None = None, continuo: bool = False,
                     espera_max_s: float = 30, hasta: datetime | None = None) -> dict[str, int]:
        """Con `hasta`, a partir de esa hora no toma trabajos nuevos: termina los que están en curso."""
        habilitados = [c for c, p in self.settings.portales.items() if p.habilitado]
        if portales:
            desconocidos = set(portales) - set(self.settings.portales)
            if desconocidos:
                raise ErrorConfiguracion(f"Portales desconocidos: {', '.join(sorted(desconocidos))}")
            habilitados = [c for c in habilitados if c in portales]
        resumen: dict[str, int] = {}
        with CandadoProceso(self.settings.datos / ".motor.lock"):
            recuperados = self.cola.recuperar_en_curso()
            if recuperados:
                log.info("Se reanudan %d trabajos interrumpidos.", recuperados)
            self.almacen.limpiar_cuarentena()
            en_curso: dict[str, int] = {c: 0 for c in habilitados}
            tareas: dict[asyncio.Task, str] = {}
            async with PoolNavegador() as pool:
                while True:
                    # Protecciones: horario, límite diario y freno. Un portal en pausa no toma trabajos.
                    a_tiempo = hasta is None or datetime.now(timezone.utc) < hasta
                    activos = [c for c in habilitados if a_tiempo and self.guardia.puede_trabajar(c)]
                    while len(tareas) < self.settings.concurrencia_global:
                        con_cupo = [c for c in activos if en_curso[c] < self.settings.portales[c].concurrencia]
                        trabajo = self.cola.tomar(con_cupo)
                        if trabajo is None:
                            break
                        en_curso[trabajo["portal"]] += 1
                        t = asyncio.create_task(self._ejecutar(trabajo, pool), name=f"trabajo-{trabajo['id']}")
                        tareas[t] = trabajo["portal"]
                    if not tareas:
                        proximo = self.cola.proximo_programado(activos)
                        if proximo is None or not continuo:
                            break
                        espera = (datetime.fromisoformat(proximo) - datetime.now(timezone.utc)).total_seconds()
                        await asyncio.sleep(min(max(espera, 1), espera_max_s))
                        continue
                    listos, _ = await asyncio.wait(tareas, timeout=1, return_when=asyncio.FIRST_COMPLETED)
                    for t in listos:
                        portal = tareas.pop(t)
                        en_curso[portal] -= 1
                        try:
                            final = t.result()
                        except Exception:  # noqa: BLE001 - _ejecutar ya registra; defensa extra
                            log.exception("Fallo inesperado en %s", t.get_name())
                            final = "ERROR_INTERNO"
                        resumen[final] = resumen.get(final, 0) + 1
        return resumen

    # ------------------------------------------------------------------ un trabajo
    async def _ejecutar(self, trabajo, pool: PoolNavegador) -> str:
        portal = self.settings.portal(trabajo["portal"])
        inicio = time.monotonic()
        ejecucion_id = self.cola.iniciar_ejecucion(trabajo)
        oportunidad_id = self.db.asegurar_oportunidad(portal.codigo, trabajo["numero"], trabajo["url"])
        sesion = Sesion(
            settings=self.settings, portal=portal, db=self.db, almacen=self.almacen,
            clasificador=self.clasificador, limitador=self.limitadores[portal.codigo], pool=pool,
            trabajo_id=trabajo["id"], oportunidad_id=oportunidad_id, forzar=bool(trabajo["forzar"]),
        )
        log.info("Inicia %s %s (intento %d)", portal.codigo, trabajo["numero"], trabajo["intentos"])
        res: Resultado | None = None
        final, error_codigo, error = "FALLIDO", None, None
        try:
            if trabajo["url"] and not portal.url_permitida(trabajo["url"]):
                raise ErrorConfiguracion(f"La URL no pertenece a los hosts permitidos de {portal.codigo}.")
            conector = crear(portal)
            ref = Referencia(portal.codigo, trabajo["numero"], trabajo["url"])
            async with asyncio.timeout(TIEMPO_MAX_TRABAJO_S):
                res = await conector.descargar(ref, sesion)
            final = self._registrar_resultado(trabajo, sesion, res)
        except OperadorRequerido as e:
            error_codigo, error = describir_error(e)
            self.cola.esperar_operador(trabajo["id"], error)
            self.db.actualizar_oportunidad(oportunidad_id, estado_expediente="ESPERANDO_OPERADOR")
            final = "ESPERANDO_OPERADOR"
        except (ErrorTransitorio, TimeoutError) as e:
            error_codigo, error = describir_error(e) if isinstance(e, ErrorTransitorio) else ("TIMEOUT", str(e) or "Tiempo agotado")
            final = self.cola.reintentar_o_fallar(trabajo, error_codigo, error)
        except (ErrorEstructura, ErrorBloqueo, NoEncontrado, ErrorConfiguracion, ArchivoRechazado) as e:
            error_codigo, error = describir_error(e)
            self.cola.terminar(trabajo["id"], "FALLIDO", error_codigo=error_codigo, error=error)
            final = "FALLIDO"
        except Exception as e:  # noqa: BLE001
            error_codigo, error = self._clasificar_excepcion(e)
            if error_codigo == "TRANSITORIO":
                final = self.cola.reintentar_o_fallar(trabajo, error_codigo, error)
            else:
                log.error("Error no previsto en %s %s:\n%s", portal.codigo, trabajo["numero"], traceback.format_exc())
                self.cola.terminar(trabajo["id"], "FALLIDO", error_codigo=error_codigo, error=error)
                final = "FALLIDO"
        finally:
            await sesion.cerrar()
        if error:
            sesion.evento("ERROR", {"codigo": error_codigo, "error": error, "resultado": final})
            log.warning("%s %s -> %s [%s] %s", portal.codigo, trabajo["numero"], final, error_codigo, error)
        else:
            log.info("%s %s -> %s", portal.codigo, trabajo["numero"], final)
        sesion.metricas["segundos"] = round(time.monotonic() - inicio, 2)
        self.cola.cerrar_ejecucion(ejecucion_id, final, error_codigo, error, json.dumps(sesion.metricas))
        self.guardia.despues_de(portal.codigo, final, error_codigo, error)
        self._escribir_manifiesto(trabajo, oportunidad_id, final, res, sesion.metricas, error_codigo, error)
        return final

    @staticmethod
    def _clasificar_excepcion(e: Exception) -> tuple[str, str]:
        """Errores de Playwright: los de red y tiempos de espera son transitorios."""
        nombre, texto = type(e).__name__, str(e)
        transitorio = (
            nombre == "TimeoutError"
            or "net::ERR_" in texto
            or "Target page, context or browser has been closed" in texto
            or "Navigation failed" in texto
        )
        return ("TRANSITORIO" if transitorio else "INTERNO"), f"{nombre}: {texto.splitlines()[0] if texto else ''}"

    def _registrar_resultado(self, trabajo, sesion: Sesion, res: Resultado) -> str:
        op_id = sesion.oportunidad_id
        op = self.db.oportunidad(op_id)
        estado = estado_expediente(res, op["estado_expediente"])
        huella = Sesion.huella(res.inventario, res.esperados)
        cambios: dict = {"ultima_revision": ahora()}
        if not res.sin_cambios:
            cambios.update(estado_expediente=estado, docs_esperados=res.esperados, docs_obtenidos=res.obtenidos)
            if op["huella_inventario"] and op["huella_inventario"] != huella:
                cambios["cambio_detectado"] = ahora()
                sesion.evento("CAMBIO_INVENTARIO", {"antes": op["huella_inventario"], "ahora": huella})
            cambios["huella_inventario"] = huella
            if sesion.vigentes:
                quitados = self.db.marcar_no_publicados(op_id, sesion.vigentes)
                if quitados:
                    sesion.evento("DOCUMENTOS_RETIRADOS", {"cantidad": quitados})
        else:
            sesion.evento("SIN_CAMBIOS", None)

        meta = dict(res.metadatos)
        if meta:
            previos = json.loads(op["metadatos"] or "{}")
            cambios["metadatos"] = {**previos, **meta}
            for campo in ("titulo", "dependencia", "municipio", "tipo_procedimiento", "fecha_publicacion",
                          "fecha_limite"):
                if meta.get(campo):
                    cambios[campo] = meta[campo]
        self.db.actualizar_oportunidad(op_id, **cambios)
        self.clasificar(op_id)

        if res.sin_cambios:
            self.cola.terminar(trabajo["id"], "COMPLETO", resultado="SIN_CAMBIOS")
            return "SIN_CAMBIOS"
        if estado in ("COMPLETO", "VERIFICADO_SIN_CONTEO", "CONTEO_NO_COINCIDE"):
            self.cola.terminar(trabajo["id"], "COMPLETO", resultado=estado)
            return estado
        if estado == "SIN_DOCUMENTOS":
            self.cola.terminar(trabajo["id"], "SIN_DOCUMENTOS", resultado=estado)
            return estado
        # PARCIAL o FALLIDO: se reintenta; la próxima vez solo baja lo que falta.
        estado_final = "PARCIAL" if estado == "PARCIAL" else "FALLIDO"
        return self.cola.reintentar_o_fallar(
            trabajo, estado, f"{res.obtenidos} de {res.esperados} archivos verificados", estado_final
        )

    def clasificar(self, oportunidad_id: int) -> None:
        op = self.db.oportunidad(oportunidad_id)
        meta = json.loads(op["metadatos"] or "{}")
        manual = json.loads(op["manual"] or "{}")
        portal = self.settings.portales.get(op["portal"])
        c = self.clasificador.clasificar(
            titulo=manual.get("titulo") or op["titulo"], dependencia=op["dependencia"],
            estado_portal=meta.get("estado"), municipio=op["municipio"],
            estado_defecto=portal.estado if portal else None, manual=manual,
            texto_extra=" ".join(str(v) for v in (meta.get("crudo") or {}).values())[:5000],
        )
        meta["clasificacion"] = {"origen": c.origen, "especialidades_detectadas": c.especialidades_detectadas}
        self.db.actualizar_oportunidad(
            oportunidad_id, estado=c.estado, unidad=c.unidad, especialidad=c.especialidad, metadatos=meta,
            municipio=manual.get("municipio") or op["municipio"],
        )

    def _escribir_manifiesto(self, trabajo, oportunidad_id: int, final: str, res: Resultado | None,
                             metricas: dict, error_codigo: str | None, error: str | None) -> None:
        try:
            op = self.db.oportunidad(oportunidad_id)
            docs = [
                {k: d[k] for k in ("grupo", "nombre", "ruta_en_zip", "tipo_documento", "estado", "sha256",
                                   "version", "fecha_publicacion", "error", "blob_bytes")}
                for d in self.db.documentos(oportunidad_id)
            ]
            manifiesto = {
                "generado_utc": ahora(),
                "trabajo": {"id": trabajo["id"], "intento": trabajo["intentos"], "resultado": final,
                            "error_codigo": error_codigo, "error": error},
                "oportunidad": {k: op[k] for k in op.keys() if k not in ("metadatos", "manual")},
                "resultado_conector": (
                    {"esperados": res.esperados, "obtenidos": res.obtenidos, "sin_cambios": res.sin_cambios,
                     "notas": res.notas, "inventario": [
                         {"grupo": d.grupo, "nombre": d.nombre, "fecha": d.fecha, "descripcion": d.descripcion,
                          "url": d.url} for d in res.inventario]}
                    if res else None
                ),
                "metricas": metricas,
                "documentos": docs,
            }
            from .validacion import nombre_seguro

            carpeta = self.almacen.manifiestos / nombre_seguro(op["portal"]) / nombre_seguro(op["numero"])
            carpeta.mkdir(parents=True, exist_ok=True)
            marca = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            destino = carpeta / f"{marca}.json"
            tmp = destino.with_suffix(".tmp")
            tmp.write_text(json.dumps(manifiesto, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            os.replace(tmp, destino)
        except Exception:  # noqa: BLE001 - el manifiesto no debe tumbar el trabajo
            log.exception("No se pudo escribir el manifiesto del trabajo %s", trabajo["id"])
