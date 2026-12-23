"""CFE, Micrositio de Concursos (msc.cfe.mx).

Flujo observado: filtros que cargan de forma asíncrona, campo #numProc, botón #buscar,
fila con enlace #lnkDetalle que abre el detalle en ventana nueva, anexos en tablas con
enlaces td.orangeLink a (publicación, aclaraciones, etc.).

Cambio frente a la prueba de concepto: en la POC las descargas no emitieron el evento
de descarga. Aquí cada archivo se intenta primero por HTTP directo (si el enlace tiene
URL real) y si no, por clic con captura amplia (descarga, ventana emergente o respuesta
del documento). Un archivo con error ya no detiene el resto.
"""
from __future__ import annotations

from pathlib import PurePosixPath

from playwright.async_api import TimeoutError as PWTimeout

from ..errores import ErrorBloqueo, ErrorEstructura, ErrorTransitorio, NoEncontrado, ArchivoRechazado
from .base import Conector, DocEsperado, Referencia, Resultado, registrar
from .util import JS_ENCABEZADO, capturar_archivo, descargar_http, extraer_metadatos, limpiar_grupo, mapear_pares


@registrar
class CFE(Conector):
    nombre_conector = "cfe"

    async def descargar(self, ref: Referencia, sesion) -> Resultado:
        p = self.portal
        meta_busqueda: dict = {}
        if ref.url:
            detalle = await sesion.pagina()
            await sesion.pausa()
            await detalle.goto(ref.url, wait_until="domcontentloaded")
        else:
            detalle, meta_busqueda = await self._buscar(ref.numero, sesion)

        try:
            await detalle.get_by_text("Anexos", exact=False).first.wait_for()
        except PWTimeout:
            raise ErrorEstructura("El detalle no muestra la sección de anexos.") from None
        meta = await extraer_metadatos(detalle)
        # La fila del buscador trae descripción, entidad y fechas: completa lo que falte.
        for k, v in mapear_pares(meta_busqueda).items():
            meta.setdefault(k, v)
        if meta_busqueda:
            meta["fila_busqueda"] = meta_busqueda
        meta["url_oficial"] = detalle.url

        enlaces = detalle.locator("td.orangeLink a")
        inventario = await self._inventario(enlaces)
        if not inventario:
            return Resultado(0, 0, meta, [], notas=["El detalle no lista anexos."])

        huella = sesion.huella(inventario, len(inventario))
        if sesion.sin_cambios(huella):
            return Resultado(len(inventario), len(inventario), meta, inventario, sin_cambios=True)
        sesion.registrar_inventario(inventario)

        notas = []
        for i, doc in enumerate(inventario, start=1):
            if sesion.ya_verificado(doc):
                continue
            try:
                captura = None
                if doc.url and p.url_permitida(doc.url) and not doc.url.lower().startswith("javascript"):
                    await sesion.pausa()
                    try:
                        captura = await descargar_http(sesion.contexto, doc.url, p.timeout_descarga_s,
                                                       sesion.settings.archivos.bytes_max_archivo)
                    except ErrorTransitorio:
                        captura = None  # se intenta por clic
                if captura is None:
                    await sesion.pausa()
                    captura = await capturar_archivo(detalle, doc.ref.click, p.timeout_descarga_s)
                await sesion.guardar(captura, doc)
            except ErrorBloqueo:
                raise  # el portal está negando el acceso: no insistir con los demás
            except (ErrorTransitorio, ArchivoRechazado, NoEncontrado, PWTimeout) as e:
                sesion.error_documento(doc, e)
                notas.append(f"{i}/{len(inventario)} {doc.nombre}: {e}")

        obtenidos = sesion.contar_verificados(inventario)
        return Resultado(len(inventario), obtenidos, meta, inventario, notas=notas)

    async def _buscar(self, numero: str, sesion):
        page = await sesion.pagina()
        await sesion.pausa()
        await page.goto(self.portal.url_base, wait_until="domcontentloaded")
        # Los filtros cargan por AJAX: buscar antes de que existan no devuelve nada.
        try:
            await page.locator("#tipoProcedimiento option").nth(1).wait_for(state="attached")
        except PWTimeout:
            raise ErrorTransitorio("Los filtros del buscador de CFE no terminaron de cargar.") from None
        await page.locator("#numProc").fill(numero)
        await sesion.pausa()
        await page.locator("#buscar").click()
        fila = page.get_by_role("row").filter(has_text=numero)
        try:
            await fila.first.wait_for()
        except PWTimeout:
            raise NoEncontrado(f"{numero} no aparece en el buscador de CFE.") from None
        tabla = fila.first.locator("xpath=ancestor::table[1]")
        cabeceras = [x.strip() for x in await tabla.locator("thead th").all_inner_texts()]
        celdas = [x.strip() for x in await fila.first.locator("td").all_inner_texts()]
        meta_busqueda = {c: v for c, v in zip(cabeceras, celdas) if c and v}
        enlace = fila.first.locator("#lnkDetalle")
        await sesion.pausa()
        async with page.expect_popup(timeout=self.portal.timeout_navegacion_s * 1000) as popup:
            await enlace.click()
        detalle = await popup.value
        await detalle.wait_for_load_state("domcontentloaded")
        detalle.set_default_timeout(self.portal.timeout_navegacion_s * 1000)
        return detalle, meta_busqueda

    async def _inventario(self, enlaces) -> list[DocEsperado]:
        try:
            await enlaces.first.wait_for()
        except PWTimeout:
            return []
        docs: list[DocEsperado] = []
        vistos: dict[tuple[str, str], int] = {}
        for link in await enlaces.all():
            if not await link.is_visible():
                continue
            fila = link.locator("xpath=ancestor::tr[1]")
            celdas = [c.strip() for c in await fila.get_by_role("cell").all_inner_texts()]
            tabla = fila.locator("xpath=ancestor::table[1]")
            encabezados = [x.strip().lower() for x in await tabla.locator("thead th").all_inner_texts()]
            if "archivo" in encabezados:
                i = encabezados.index("archivo")
            elif len(celdas) == 4:
                i = 0
            elif len(celdas) == 5:
                i = 1
            else:
                raise ErrorEstructura(f"Estructura de anexos desconocida ({len(celdas)} columnas).")
            if i + 2 >= len(celdas):
                raise ErrorEstructura("La fila de anexo no tiene nombre, descripción y fecha.")
            nombre = celdas[i] or (await link.inner_text()).strip()
            grupo = limpiar_grupo(await link.evaluate(JS_ENCABEZADO), "Anexos")
            href = await link.get_attribute("href")
            url = await link.evaluate("a => a.href") if href and not href.startswith(("javascript", "#")) else None
            clave = (grupo, nombre)
            if clave in vistos:  # mismo nombre publicado dos veces en el mismo grupo
                vistos[clave] += 1
                stem, ext = PurePosixPath(nombre).stem, PurePosixPath(nombre).suffix
                nombre = f"{stem} ({vistos[clave]}){ext}"
            else:
                vistos[clave] = 1
            docs.append(DocEsperado(grupo=grupo, nombre=nombre, descripcion=celdas[i + 1], fecha=celdas[i + 2],
                                    url=url, ref=link))
        return docs
