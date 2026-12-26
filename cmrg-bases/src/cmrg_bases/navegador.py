"""Pool de navegador: una sola instancia de Chromium por modo (visible / oculto) y un
contexto aislado por expediente. Mucho más ligero que abrir un navegador por descarga.
Se lanza de forma perezosa: si ningún conector lo necesita, no se abre.

Modo sigilo (opcional, por portal con `sigilo: true`): usa playwright-stealth para que el
navegador no se anuncie como automatizado (navigator.webdriver, "HeadlessChrome", idioma).
No resuelve CAPTCHA ni cambia el ritmo: la pausa por portal y el paso manual se mantienen."""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import random
import socket
import subprocess
import sys
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import AsyncIterator

from . import cifrado
from .errores import ErrorConfiguracion


class PoolNavegador:
    def __init__(self) -> None:
        self._pw = None
        self._navegadores: dict[tuple[bool, bool], object] = {}
        self._candado = asyncio.Lock()

    async def __aenter__(self) -> "PoolNavegador":
        return self

    async def __aexit__(self, *_) -> None:
        await self.cerrar()

    async def _navegador(self, visible: bool, sigilo: bool = False):
        clave = (visible, sigilo)
        async with self._candado:
            nav = self._navegadores.get(clave)
            if nav is not None and nav.is_connected():
                return nav
            if self._pw is None:
                from playwright.async_api import async_playwright
                self._pw = await async_playwright().start()
            try:
                args = list(ARGS_SIGILO) if sigilo else []
                nav = await self._pw.chromium.launch(headless=not visible, args=args)
            except Exception as e:  # noqa: BLE001 - se traduce a un mensaje accionable
                if "Executable doesn't exist" in str(e) or "playwright install" in str(e):
                    raise ErrorConfiguracion(
                        "Chromium de Playwright no está instalado. Ejecuta: python -m playwright install chromium"
                    ) from e
                raise
            self._navegadores[clave] = nav
            return nav

    @asynccontextmanager
    async def contexto(self, visible: bool, sigilo: bool = False,
                       estado_sesion: Path | None = None) -> AsyncIterator[object]:
        stealth = _stealth() if sigilo else None  # falla antes de abrir nada si falta el paquete
        nav = await self._navegador(visible, sigilo)
        opciones: dict = dict(
            accept_downloads=True,
            locale="es-MX",
            timezone_id="America/Mexico_City",
            viewport={"width": 1366, "height": 900},
        )
        if sigilo:
            opciones["user_agent"] = agente_usuario(nav.version)
            opciones["extra_http_headers"] = {"Accept-Language": ACCEPT_LANGUAGE}
        guardado = leer_estado_sesion(estado_sesion) if estado_sesion else None
        if guardado:
            opciones["storage_state"] = guardado.get("storage_state") or {"cookies": [], "origins": []}
        ctx = await nav.new_context(**opciones)
        if stealth is not None:
            await stealth.apply_stealth_async(ctx)
        if guardado and guardado.get("session_storage"):
            await ctx.add_init_script(JS_RESTAURAR_SESSION % json.dumps(guardado["session_storage"]))
        try:
            yield ctx
        finally:
            try:
                await ctx.close()
            except Exception:  # noqa: BLE001 - el navegador pudo haberse cerrado
                pass

    async def cerrar(self) -> None:
        for nav in self._navegadores.values():
            try:
                await nav.close()
            except Exception:  # noqa: BLE001
                pass
        self._navegadores.clear()
        if self._pw is not None:
            await self._pw.stop()
            self._pw = None


# ---------------------------------------------------------------- sesión guardada
# Se guarda la SESIÓN del navegador (cookies, localStorage y sessionStorage), nunca la
# contraseña: la persona inicia sesión a mano con `cmrg-bases iniciar-sesion`.
JS_RESTAURAR_SESSION = """
(() => {
  const datos = %s;
  const propios = datos[location.origin];
  if (!propios) return;
  for (const [k, v] of Object.entries(propios)) {
    try { if (sessionStorage.getItem(k) === null) sessionStorage.setItem(k, v); } catch (e) {}
  }
})();
"""


def leer_estado_sesion(ruta: Path) -> dict | None:
    """La sesión solo se usa en el equipo donde la persona la inició: usarla desde otra
    computadora u otra IP (p. ej. un VPS) es una señal rara para el portal."""
    try:
        estado = json.loads(Path(ruta).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return None  # archivo dañado: se trabaja sin sesión y el operador resuelve el CAPTCHA
    if not isinstance(estado, dict):
        return None
    equipo = estado.get("equipo")
    if equipo and equipo != socket.gethostname():
        logging.getLogger("cmrg_bases.navegador").warning(
            "La sesión guardada en %s se inició en el equipo '%s', no en este ('%s'): no se usa. "
            "Inicia sesión aquí con cmrg-bases iniciar-sesion.", ruta, equipo, socket.gethostname())
        return None
    if "cifrado" not in estado:
        return estado  # guardada antes de que se cifrara; se cifra la próxima vez que se escriba
    try:
        return json.loads(cifrado.descifrar(base64.b64decode(estado["cifrado"])))
    except (OSError, ValueError, AttributeError):
        logging.getLogger("cmrg_bases.navegador").warning(
            "No se pudo descifrar %s: solo la abre el usuario de Windows que inició la sesión.", ruta)
        return None


async def capturar_estado_sesion(ctx) -> dict:
    storage = await ctx.storage_state()
    session_storage: dict[str, dict] = {}
    for pagina in ctx.pages:
        try:
            origen, valores = await pagina.evaluate(
                "() => [location.origin, Object.fromEntries(Object.entries(sessionStorage))]")
        except Exception:  # noqa: BLE001 - página cerrándose o sin origen
            continue
        if origen and origen != "null" and valores:
            session_storage.setdefault(origen, {}).update(valores)
    return {"storage_state": storage, "session_storage": session_storage, "equipo": socket.gethostname(),
            "guardado": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def escribir_estado_sesion(ruta: Path, estado: dict) -> None:
    """Escribe de forma atómica, cifrado con Windows (DPAPI) y legible solo para el usuario actual."""
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(".tmp")
    texto = json.dumps(estado, ensure_ascii=False)
    if cifrado.disponible():
        texto = json.dumps({"equipo": estado.get("equipo"), "guardado": estado.get("guardado"),
                            "cifrado": base64.b64encode(cifrado.cifrar(texto.encode("utf-8"))).decode("ascii")})
    tmp.write_text(texto, encoding="utf-8")
    os.replace(tmp, ruta)
    _solo_usuario_actual(ruta)


def _solo_usuario_actual(ruta: Path) -> None:
    if sys.platform == "win32":
        usuario = os.environ.get("USERNAME")
        if usuario:
            subprocess.run(["icacls", str(ruta), "/inheritance:r", "/grant:r", f"{usuario}:F"],
                           capture_output=True, check=False)
    else:
        os.chmod(ruta, 0o600)


IDIOMAS = ("es-MX", "es")
ACCEPT_LANGUAGE = "es-MX,es;q=0.9"
ARGS_SIGILO = ("--disable-blink-features=AutomationControlled", f"--accept-lang={','.join(IDIOMAS)}")


def agente_usuario(version_chromium: str) -> str:
    """User-Agent de Chrome de escritorio con la versión real del Chromium que corre,
    sin el "HeadlessChrome" que delata el modo oculto."""
    return ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
            f"Chrome/{version_chromium} Safari/537.36")


def _stealth():
    try:
        from playwright_stealth import Stealth
    except ImportError as e:
        raise ErrorConfiguracion(
            "El portal pide sigilo pero playwright-stealth no está instalado. "
            "Ejecuta: pip install playwright-stealth==2.0.3"
        ) from e
    # Idioma y plataforma coherentes con el contexto es-MX en Windows.
    return Stealth(navigator_languages_override=IDIOMAS, navigator_platform_override="Win32")


class Limitador:
    """Espaciado entre acciones contra un mismo portal, compartido por todos los
    expedientes de ese portal (cortesía con el servidor y menos riesgo de bloqueo).
    Con intervalo_max_s mayor que intervalo_s, cada espera se sortea en ese rango: un
    ritmo exacto y repetido es más fácil de identificar como automático."""

    def __init__(self, intervalo_s: float, intervalo_max_s: float | None = None,
                 azar: random.Random | None = None):
        self.intervalo = max(0.0, intervalo_s)
        self.intervalo_max = max(self.intervalo, intervalo_max_s if intervalo_max_s is not None else 0.0)
        self._azar = azar or random.Random()
        self._candado = asyncio.Lock()
        self._ultimo = 0.0

    def siguiente_intervalo(self) -> float:
        if self.intervalo_max > self.intervalo:
            return self._azar.uniform(self.intervalo, self.intervalo_max)
        return self.intervalo

    async def esperar(self) -> None:
        loop = asyncio.get_running_loop()
        async with self._candado:
            faltan = self._ultimo + self.siguiente_intervalo() - loop.time()
            if faltan > 0:
                await asyncio.sleep(faltan)
            self._ultimo = loop.time()
