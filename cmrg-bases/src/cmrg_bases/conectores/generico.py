"""Conector genérico configurable para portales sencillos (estatales, dependencias):
abre la URL del detalle de la licitación y descarga los enlaces a documentos.

Configuración en portales/<codigo>.yaml:
  enlaces.selector              selector CSS de candidatos (por defecto a[href])
  enlaces.extensiones           extensiones que cuentan como documento
  enlaces.patrones_href         regex adicionales sobre el href (APIs sin extensión)
  enlaces.agrupar_por_encabezado agrupa por el título más cercano
  metadatos                     {campo: selector CSS} opcionales

No sigue enlaces a otros dominios ni a páginas: solo baja documentos del propio portal.
"""
from __future__ import annotations

import re
from pathlib import PurePosixPath
from urllib.parse import unquote, urlparse

from playwright.async_api import TimeoutError as PWTimeout

from ..errores import ArchivoRechazado, ErrorBloqueo, ErrorConfiguracion, ErrorTransitorio, NoEncontrado
from .base import Conector, DocEsperado, Referencia, Resultado, registrar
from .util import JS_ENCABEZADO, capturar_archivo, descargar_http, extraer_metadatos, limpiar_grupo

JS_ENLACES = r"""
([selector, agrupar]) => {
  const encabezado = agrupar ? (""" + JS_ENCABEZADO + r""") : null;
  const out = [];
  document.querySelectorAll(selector).forEach((a, i) => {
    const r = a.getBoundingClientRect();
    out.push({
      i,
      href: a.href || '',
      texto: (a.innerText || a.getAttribute('title') || '').replace(/\s+/g, ' ').trim(),
      grupo: encabezado ? encabezado(a) : '',
      visible: !!(r.width || r.height),
    });
  });
  return out;
}
"""


@registrar
class Generico(Conector):
    nombre_conector = "generico"

    def __init__(self, portal):
        super().__init__(portal)
        cfg = portal.extra.get("enlaces") or {}
        self.selector = cfg.get("selector", "a[href]")
        self.extensiones = {str(e).lower().lstrip(".") for e in cfg.get("extensiones", ["pdf", "zip"])}
        try:
            self.patrones = [re.compile(x, re.I) for x in (cfg.get("patrones_href") or [])]
        except re.error as e:
            raise ErrorConfiguracion(f"{portal.codigo}: patrón inválido en enlaces.patrones_href: {e}") from None
        self.agrupar = bool(cfg.get("agrupar_por_encabezado", True))
        self.selectores_meta: dict[str, str] = portal.extra.get("metadatos") or {}

    def es_documento(self, href: str) -> bool:
        if not href or not self.portal.url_permitida(href):
            return False
        ruta = unquote(urlparse(href).path).lower()
        ext = PurePosixPath(ruta).suffix.lstrip(".")
        return ext in self.extensiones or any(p.search(href) for p in self.patrones)

    @staticmethod
    def nombre_documento(texto: str, href: str) -> str:
        base = PurePosixPath(unquote(urlparse(href).path)).name
        if texto and len(texto) <= 150:
            # Si el texto ya trae extensión úsalo tal cual; si no, agrega la del enlace.
            if PurePosixPath(texto).suffix or not PurePosixPath(base).suffix:
                return texto
            return f"{texto}{PurePosixPath(base).suffix}"
        return base or texto[:150] or "documento"

    async def descargar(self, ref: Referencia, sesion) -> Resultado:
        p = self.portal
        if not ref.url:
            raise ErrorConfiguracion(
                f"El portal {p.codigo} usa el conector genérico: indica --url con la página de la licitación."
            )
        page = await sesion.pagina()
        await sesion.pausa()
        resp = await page.goto(ref.url, wait_until="domcontentloaded")
        if resp is not None:
            if resp.status in (401, 403, 429):
                raise ErrorBloqueo(f"El portal respondió {resp.status}.")
            if resp.status == 404:
                raise NoEncontrado(f"La página de la licitación no existe (404): {ref.url}")
            if resp.status >= 500:
                raise ErrorTransitorio(f"El portal respondió {resp.status}.")
        try:  # páginas que cargan los anexos por AJAX
            await page.wait_for_load_state("networkidle", timeout=10_000)
        except PWTimeout:
            pass

        meta = await extraer_metadatos(page)
        for campo, selector in self.selectores_meta.items():
            try:
                loc = page.locator(selector).first
                if await loc.count():
                    meta[campo] = (await loc.inner_text()).strip()
            except Exception:  # noqa: BLE001 - selector opcional
                pass
        if not meta.get("titulo"):
            # Respaldo: el encabezado principal o el título de la página.
            try:
                h1 = page.locator("h1").first
                texto = (await h1.inner_text()).strip() if await h1.count() else (await page.title()).strip()
            except Exception:  # noqa: BLE001
                texto = ""
            if texto:
                meta["titulo"], meta["titulo_origen"] = texto[:500], "encabezado_pagina"
        meta["url_oficial"] = page.url

        inventario = await self._inventario(page)
        if not inventario:
            return Resultado(0, 0, meta, [], notas=["No se encontraron enlaces a documentos con la configuración actual."])
        huella = sesion.huella(inventario, len(inventario))
        if sesion.sin_cambios(huella):
            return Resultado(len(inventario), len(inventario), meta, inventario, sin_cambios=True)
        sesion.registrar_inventario(inventario)

        notas = []
        for doc in inventario:
            if sesion.ya_verificado(doc):
                continue
            try:
                await sesion.pausa()
                try:
                    captura = await descargar_http(sesion.contexto, doc.url, p.timeout_descarga_s,
                                                   sesion.settings.archivos.bytes_max_archivo)
                except ErrorTransitorio:
                    # Algunos portales solo entregan el archivo desde la página (JS, sesión).
                    captura = await capturar_archivo(page, doc.ref.click, p.timeout_descarga_s)
                await sesion.guardar(captura, doc)
            except ErrorBloqueo:
                raise
            except (ErrorTransitorio, ArchivoRechazado, NoEncontrado, PWTimeout) as e:
                sesion.error_documento(doc, e)
                notas.append(f"{doc.nombre}: {e}")
        return Resultado(len(inventario), sesion.contar_verificados(inventario), meta, inventario, notas=notas)

    async def _inventario(self, page) -> list[DocEsperado]:
        candidatos = await page.evaluate(JS_ENLACES, [self.selector, self.agrupar])
        docs: list[DocEsperado] = []
        vistos_href: set[str] = set()
        nombres: dict[tuple[str, str], int] = {}
        todos = page.locator(self.selector)
        for c in candidatos:
            href = c["href"].split("#")[0]
            if not c["visible"] or href in vistos_href or not self.es_documento(href):
                continue
            vistos_href.add(href)
            grupo = limpiar_grupo(c["grupo"])
            nombre = self.nombre_documento(c["texto"], href)
            clave = (grupo, nombre)
            nombres[clave] = nombres.get(clave, 0) + 1
            if nombres[clave] > 1:
                pp = PurePosixPath(nombre)
                nombre = f"{pp.stem} ({nombres[clave]}){pp.suffix}"
            docs.append(DocEsperado(grupo=grupo, nombre=nombre, url=href, descripcion=c["texto"] or None,
                                    ref=todos.nth(c["i"])))
        return docs
