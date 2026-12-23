"""Compras MX (comprasmx.buengobierno.gob.mx).

Dos caminos:
- Con sesión guardada (`sesion_guardada: true` y `cmrg-bases iniciar-sesion`): área de
  licitante, sin validación al descargar. Ver comprasmx_licitante.py.
- Sin sesión, o si el procedimiento ya no está vigente pero se dio su URL pública: sitio
  público, descrito abajo.

Sitio público, flujo observado en la prueba del 22/12/2026: buscador con un solo campo de texto, tabla
de resultados, detalle con tabla de anexos ("Total de Archivos") y un botón de descarga
global que pide una validación matemática (CAPTCHA). La persona la resuelve en la
ventana visible; el conector solo espera. No se omite ni automatiza el CAPTCHA.
"""
from __future__ import annotations

import asyncio
import re

from playwright.async_api import TimeoutError as PWTimeout

from ..errores import ErrorEstructura, ErrorTransitorio, NoEncontrado, OperadorRequerido
from .base import Conector, DocEsperado, Referencia, Resultado, registrar
from .comprasmx_licitante import FlujoLicitante
from .util import capturar_archivo, extraer_metadatos


SIN_CAPTCHA_S = 10  # espera antes de pedir al operador que resuelva la validación


@registrar
class ComprasMX(Conector):
    nombre_conector = "comprasmx"

    async def descargar(self, ref: Referencia, sesion) -> Resultado:
        if self.portal.sesion_guardada and sesion.hay_sesion_guardada():
            try:
                return await FlujoLicitante(self).descargar(ref, sesion)
            except NoEncontrado:
                if not ref.url:
                    raise
                # Ya no está entre los vigentes: el sitio público sí lo muestra por URL.
                await sesion.cerrar()
        return await self._descargar_publico(ref, sesion)

    async def _descargar_publico(self, ref: Referencia, sesion) -> Resultado:
        p = self.portal
        page = await sesion.pagina()
        await sesion.pausa()
        await page.goto(ref.url or p.url_base, wait_until="domcontentloaded")

        if not ref.url:
            await self._buscar(page, ref.numero, sesion)

        try:
            await page.get_by_text(ref.numero, exact=True).first.wait_for()
        except PWTimeout:
            raise NoEncontrado(f"El detalle no muestra el número {ref.numero}.") from None
        url_oficial = page.url

        tabla = page.get_by_role("table").filter(
            has=page.get_by_role("columnheader", name="Total de Archivos", exact=True)
        )
        try:
            await tabla.wait_for()
        except PWTimeout:
            raise ErrorEstructura("No apareció la tabla de anexos ('Total de Archivos').") from None
        filas = tabla.get_by_role("row").filter(has=page.locator("i.pi-download"))
        try:
            await filas.first.wait_for()
        except PWTimeout:
            raise ErrorEstructura("La tabla de anexos no tiene filas descargables.") from None

        grupos, inventario = [], []
        for fila in await filas.all():
            celdas = [c.strip() for c in await fila.get_by_role("cell").all_inner_texts()]
            if len(celdas) != 5:
                raise ErrorEstructura(f"La estructura de anexos cambió: {len(celdas)} columnas.")
            try:
                n = int(celdas[3])
            except ValueError:
                raise ErrorEstructura(f"Conteo de archivos ilegible: {celdas[3]!r}") from None
            grupos.append({"tipo": celdas[1], "descripcion": celdas[2], "archivos": n})
            inventario.append(DocEsperado(grupo=celdas[1], nombre=celdas[2], descripcion=f"{n} archivo(s)"))

        # Si la tabla tiene más páginas, el conteo visible no es el total: no se afirma.
        paginadores = page.get_by_role("button", name="Next Page", exact=True)
        hay_mas_paginas = False
        for b in await paginadores.all():
            if await b.is_enabled():
                hay_mas_paginas = True
        esperados = None if hay_mas_paginas else sum(g["archivos"] for g in grupos)

        meta = await extraer_metadatos(page)
        meta.update({"url_oficial": url_oficial, "grupos_anexos": grupos})

        huella = sesion.huella(inventario, esperados)
        if sesion.sin_cambios(huella):
            return Resultado(esperados, esperados or 0, meta, inventario, sin_cambios=True,
                             notas=["Inventario sin cambios desde la última descarga completa."])

        boton = page.locator("button:has(.pi-download)")
        if await boton.count() != 1:
            raise ErrorEstructura("No se identificó de forma inequívoca el botón de descarga global.")

        await page.bring_to_front()
        await sesion.pausa()
        # Con sesión iniciada el portal no pide la validación y el ZIP llega solo. Si en
        # unos segundos no llegó, es que la pide (sin sesión o sesión caducada): se avisa.
        tarea = asyncio.create_task(capturar_archivo(page, boton.click, p.espera_operador_s))
        hecho, _ = await asyncio.wait({tarea}, timeout=SIN_CAPTCHA_S)
        if not hecho:
            aviso = (f"{ref.numero}: resuelve la validación (CAPTCHA) en la ventana del navegador y pulsa "
                     f"Verificar. Tienes {int(p.espera_operador_s)} s.")
            if p.sesion_guardada:
                aviso += " Para no verla: cmrg-bases iniciar-sesion --portal " + p.codigo
            sesion.alerta_operador(aviso)
        try:
            captura = await tarea
        except ErrorTransitorio:
            raise OperadorRequerido(
                "No se completó la validación del portal a tiempo. Reactivar con: cmrg-bases reintentar --espera"
            ) from None

        doc = DocEsperado(grupo="EXPEDIENTE", nombre=f"{ref.numero}.zip", descripcion="Descarga global del expediente")
        guardado = await sesion.guardar(captura, doc)
        if guardado.tipo != "zip":
            # El portal entregó un solo archivo en vez del ZIP global.
            return Resultado(esperados, 1, meta, inventario,
                             notas=[f"La descarga global entregó un {guardado.tipo}, no un ZIP."])
        notas = []
        if guardado.miembros_error:
            notas.append(f"{guardado.miembros_error} archivo(s) del ZIP no pasaron la validación.")
        return Resultado(esperados, guardado.miembros_ok, meta, inventario, notas=notas)

    async def _buscar(self, page, numero: str, sesion) -> None:
        caja = page.get_by_role("textbox")
        try:
            await caja.first.wait_for()
        except PWTimeout:
            raise ErrorEstructura("No apareció el buscador de Compras MX.") from None
        if await caja.count() != 1:
            raise ErrorEstructura("El buscador cambió: se esperaba un solo campo de texto.")
        await caja.fill(numero)
        await sesion.pausa()
        await page.get_by_role("button", name=re.compile(r"Buscar$")).click()
        celda = page.get_by_role("cell", name=numero, exact=True)
        try:
            await celda.first.wait_for()
        except PWTimeout:
            raise NoEncontrado(
                f"{numero} no aparece en los anuncios vigentes. Si ya no está vigente, encólalo con --url del detalle."
            ) from None
        await sesion.pausa()
        await celda.first.click()
