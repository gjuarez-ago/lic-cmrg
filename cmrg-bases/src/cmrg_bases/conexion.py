"""Conectar un portal con cuenta: la persona entra en la ventana oficial, se guarda la sesión
(nunca la contraseña) y se lanza el autopiloto. Lo usan el visor (Perfil) y el .cmd.

El avance queda en `sesiones/<portal>.conexion`, que el visor lee para mostrarlo.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import sys
import time
from datetime import timedelta

from .config import Portal, Settings
from .db import BaseDatos, ahora
from .errores import ErrorBases
from .guardia import Guardia
from .motor import CandadoProceso

log = logging.getLogger("cmrg_bases.conexion")

TAREA = "CMRG Bases Autopiloto"
ESPERA_PASADA = timedelta(hours=4)  # Windows corta la tarea a las 4 h


def anotar(settings: Settings, codigo: str, fase: str, mensaje: str) -> None:
    ruta = settings.ruta_sesion(codigo).with_suffix(".conexion")
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(".conexion.tmp")
    tmp.write_text(json.dumps({"fase": fase, "mensaje": mensaje, "cuando": ahora(), "pid": os.getpid()},
                              ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, ruta)


async def dentro(portal: Portal, paginas) -> bool:
    """¿La persona ya entró? Sin esto, cerrar la ventana sin entrar se tomaba como sesión nueva."""
    if portal.conector != "comprasmx":
        return True  # otros portales: no hay una señal conocida
    for p in paginas:
        if "/auth/realms/" in p.url or "/contrataciones/" not in p.url:
            continue
        if await p.get_by_text("Usuario", exact=True).count():
            return True
    return False


async def _entrar(settings: Settings, portal: Portal, url: str | None, minutos: float,
                  visible: bool = True, revisar_cada: float = 2) -> dict | None:
    from .navegador import PoolNavegador, capturar_estado_sesion

    ultimo = None
    async with PoolNavegador() as pool:
        async with pool.contexto(visible=visible, sigilo=portal.sigilo,
                                 estado_sesion=settings.ruta_sesion(portal.codigo)) as ctx:
            page = await ctx.new_page()
            await page.goto(url or portal.extra.get("url_licitante") or portal.url_base,
                            wait_until="domcontentloaded")
            limite = time.monotonic() + minutos * 60
            while ctx.pages and time.monotonic() < limite:
                try:
                    ultimo = await capturar_estado_sesion(ctx) if await dentro(portal, ctx.pages) else None
                except Exception:  # noqa: BLE001 - la página navega o la ventana se está cerrando
                    pass
                await asyncio.sleep(revisar_cada)
    return ultimo


def _guardar(settings: Settings, portal: Portal, estado: dict) -> None:
    from .autopiloto import registrar_inicio_sesion
    from .navegador import escribir_estado_sesion

    escribir_estado_sesion(settings.ruta_sesion(portal.codigo), estado)
    registrar_inicio_sesion(settings, portal.codigo)
    guardia = Guardia(BaseDatos(settings.db_path), {})
    freno = guardia.freno_vigente(portal.codigo)
    if freno and str(freno["motivo"] or "").startswith("SESION"):
        guardia.liberar(portal.codigo)
        log.info("Se liberó el freno de %s por sesión caducada", portal.codigo)


def pasada_en_marcha(settings: Settings) -> bool:
    if not (settings.datos / "autopiloto_en_curso.txt").exists():
        return False
    try:
        with CandadoProceso(settings.datos / ".autopiloto.lock"):
            return False  # nadie lo tiene: la marca es de una pasada que se cortó
    except ErrorBases:
        return True


def _lanzar_tarea() -> None:
    r = subprocess.run(["schtasks", "/run", "/tn", TAREA], capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode:
        raise ErrorBases(f"La sesión se guardó, pero no se pudo iniciar la tarea '{TAREA}' de Windows.")


def _continuar(settings: Settings, portal: Portal, pausa_s: float = 10) -> None:
    """Si ya hay una pasada, Windows ignoraría la nueva: se espera a que termine para que el portal
    recién conectado sí se descargue hoy."""
    limite = time.monotonic() + ESPERA_PASADA.total_seconds()
    espero = False
    while pasada_en_marcha(settings):
        if time.monotonic() > limite:
            raise ErrorBases("La sesión se guardó, pero la pasada en marcha no terminó. Se usará en la siguiente.")
        if not espero:
            anotar(settings, portal.codigo, "ESPERANDO_PASADA",
                   "Sesión guardada. Hay una pasada en marcha; al terminar empieza otra.")
        espero = True
        time.sleep(pausa_s)
    if espero:
        time.sleep(pausa_s)  # que Windows dé por terminada la tarea anterior
    _lanzar_tarea()


def conectar(settings: Settings, portal: Portal, url: str | None = None, minutos: float = 10,
             continuar: bool = False) -> bool:
    if not portal.sesion_guardada:
        raise ErrorBases(f"{portal.codigo}: agrega 'sesion_guardada: true' a su YAML para usar esta sesión.")
    with CandadoProceso(settings.ruta_sesion(portal.codigo).with_suffix(".conexion.lock")):
        try:
            anotar(settings, portal.codigo, "ENTRANDO",
                   "Entra con la cuenta en la ventana que se abrió y, cuando termines, ciérrala.")
            estado = asyncio.run(_entrar(settings, portal, url, minutos))
            st = (estado or {}).get("storage_state") or {}
            if not estado or not (st.get("cookies") or st.get("origins") or estado["session_storage"]):
                anotar(settings, portal.codigo, "SIN_SESION",
                       "La ventana se cerró sin haber entrado. No se cambió nada; vuelve a intentarlo.")
                return False
            _guardar(settings, portal, estado)
            if continuar:
                _continuar(settings, portal)
            anotar(settings, portal.codigo, "LISTO", "Sesión guardada."
                   + (" Ya empezó la búsqueda y descarga." if continuar else ""))
            return True
        except Exception as e:
            log.exception("No se pudo conectar %s", portal.codigo)
            anotar(settings, portal.codigo, "ERROR",
                   str(e) if isinstance(e, ErrorBases) else "No se pudo completar la conexión. Vuelve a intentarlo.")
            raise
