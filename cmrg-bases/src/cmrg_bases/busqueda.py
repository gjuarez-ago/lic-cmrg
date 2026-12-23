"""Búsqueda de procedimientos vigentes por entidad federativa, SIN cuenta.

- Compras MX: sitio público (/sitiopublico/), filtro "Entidad Federativa" dentro de
  "Filtros". Nunca usa la sesión guardada: la cuenta de CMRG solo se usa para descargar
  los expedientes ya elegidos.
- CFE: Micrositio de Concursos, filtros #entidadFederativa y #estado (Vigente).

Se hace una búsqueda por entidad (así cada resultado sabe de qué entidad es), con las
mismas pausas que el portal usa al descargar.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from playwright.async_api import TimeoutError as PWTimeout

from .clasificacion import Clasificador, normalizar
from .config import Portal
from .errores import ErrorConfiguracion, ErrorEstructura
from .navegador import Limitador, PoolNavegador

log = logging.getLogger("cmrg_bases.busqueda")

URL_PUBLICO_CMX = "https://comprasmx.buengobierno.gob.mx/sitiopublico/#/"
MAX_PAGINAS = 15


@dataclass
class Hallazgo:
    portal: str
    numero: str
    estado: str                    # clave de la entidad (COL, JAL...)
    entidad: str                   # nombre como lo muestra el portal
    titulo: str = ""
    dependencia: str = ""
    estatus: str = ""
    apertura: str = ""
    crudo: dict = field(default_factory=dict)


async def buscar(portal: Portal, estados: list[str], clasificador: Clasificador) -> list[Hallazgo]:
    if portal.conector == "comprasmx":
        funcion = _buscar_comprasmx
    elif portal.conector == "cfe":
        funcion = _buscar_cfe
    else:
        raise ErrorConfiguracion(f"La búsqueda por entidad no está disponible para {portal.codigo}.")
    limitador = Limitador(portal.pausa_s, portal.pausa_max_s)
    hallazgos: list[Hallazgo] = []
    async with PoolNavegador() as pool:
        for estado in estados:
            # Un contexto limpio por entidad: el portal recuerda los filtros entre búsquedas
            # (incluso al recargar) y mezclaría entidades. Sin estado_sesion: nunca usa la cuenta.
            async with pool.contexto(visible=False, sigilo=portal.sigilo) as ctx:
                page = await ctx.new_page()
                page.set_default_timeout(portal.timeout_navegacion_s * 1000)
                encontrados = await funcion(page, portal, estado, clasificador, limitador)
            log.info("%s %s: %d vigentes", portal.codigo, estado, len(encontrados))
            hallazgos += encontrados
    return hallazgos


def _opcion_de(opciones: list[str], estado: str, clasificador: Clasificador) -> str:
    candidatas = [o for o in opciones if clasificador.estado_de(o) == estado]
    if len(candidatas) != 1:
        raise ErrorEstructura(f"No se encontró una opción única de entidad para {estado} (opciones: {candidatas}).")
    return candidatas[0]


# ---------------------------------------------------------------------- Compras MX
async def _buscar_comprasmx(page, portal: Portal, estado: str, clasificador: Clasificador,
                            limitador: Limitador) -> list[Hallazgo]:
    await limitador.esperar()
    # Misma URL en cada entidad: la aplicación no recarga sola y conservaría el panel abierto
    # y la entidad anterior seleccionada. Se fuerza una carga limpia.
    await page.goto(URL_PUBLICO_CMX, wait_until="domcontentloaded")
    try:
        await page.wait_for_load_state("networkidle", timeout=30000)
    except PWTimeout:
        pass
    etiqueta = page.locator("label:visible", has_text="Entidad Federativa")
    if not await etiqueta.count():
        await page.get_by_role("button", name="Filtros").first.click()
    contenedor = page.locator("div").filter(has=page.locator("label", has_text="Entidad Federativa")).last
    control = contenedor.locator("p-multiselect").first
    try:
        await control.wait_for()
    except PWTimeout:
        raise ErrorEstructura("No apareció el filtro 'Entidad Federativa' en Compras MX.") from None
    await control.click()
    opciones = page.locator("li[role=option]:visible")
    await opciones.first.wait_for()
    nombre = _opcion_de([t.strip() for t in await opciones.all_inner_texts()], estado, clasificador)
    await opciones.filter(has_text=re.compile(rf"^\s*{re.escape(nombre)}\s*$")).first.click()
    await page.keyboard.press("Escape")
    # Verificación: el filtro debe mostrar exactamente la entidad pedida.
    elegido = " ".join((await control.locator(".p-multiselect-label").inner_text()).split())
    if normalizar(elegido) != normalizar(nombre):
        raise ErrorEstructura(f"El filtro de entidad quedó en '{elegido}' en lugar de '{nombre}'.")
    await limitador.esperar()
    await page.get_by_role("button", name="Buscar").first.click()
    try:
        await page.wait_for_load_state("networkidle", timeout=30000)
    except PWTimeout:
        pass
    await page.wait_for_timeout(2000)

    hallazgos: list[Hallazgo] = []
    for _ in range(MAX_PAGINAS):
        tabla = page.locator("table").filter(has=page.locator("th", has_text="Número de identificación")).first
        cab = [c.strip() for c in await tabla.locator("thead th").all_inner_texts()]
        for fila in await tabla.locator("tbody tr").all():
            celdas = [c.strip() for c in await fila.locator("td").all_inner_texts()]
            if len(celdas) != len(cab) or len(celdas) < 8:
                continue
            d = dict(zip(cab, celdas))
            hallazgos.append(Hallazgo(
                portal=portal.codigo, numero=d.get("Número de identificación", ""), estado=estado, entidad=nombre,
                titulo=d.get("Nombre", ""), dependencia=d.get("Siglas dependencia o entidad", ""),
                estatus=d.get("Estatus", ""), apertura=d.get("Fecha de presentación y apertura de proposiciones", ""),
                crudo=d))
        siguiente = page.locator("button.p-paginator-next:visible").first
        if not await siguiente.count() or not await siguiente.is_enabled():
            break
        await limitador.esperar()
        await siguiente.click()
        await page.wait_for_timeout(2500)
    return [h for h in hallazgos if h.numero]


# ---------------------------------------------------------------------- CFE
async def _buscar_cfe(page, portal: Portal, estado: str, clasificador: Clasificador,
                      limitador: Limitador) -> list[Hallazgo]:
    await limitador.esperar()
    await page.goto(portal.url_base, wait_until="domcontentloaded")
    try:
        await page.locator("#entidadFederativa option").nth(1).wait_for(state="attached")
        await page.locator("#tipoProcedimiento option").nth(1).wait_for(state="attached")
    except PWTimeout:
        raise ErrorEstructura("Los filtros del buscador de CFE no terminaron de cargar.") from None
    opciones = await page.evaluate(
        "() => [...document.querySelectorAll('#entidadFederativa option')].map(o => [o.value, o.text.trim()])")
    nombre = _opcion_de([t for _, t in opciones], estado, clasificador)
    valor = next(v for v, t in opciones if t == nombre)
    await page.select_option("#entidadFederativa", valor)
    await page.select_option("#estado", "1")  # Vigente
    await limitador.esperar()
    await page.locator("#buscar").click()
    try:
        await page.locator("#lnkDetalle").first.wait_for(timeout=30000)
    except PWTimeout:
        return []  # sin resultados
    await page.wait_for_timeout(2000)
    tabla = page.locator("#lnkDetalle").first.locator("xpath=ancestor::table[1]")
    cab = [c.strip() for c in await tabla.locator("thead th").all_inner_texts()]
    hallazgos = []
    for fila in await tabla.locator("tbody tr").all():
        celdas = [c.strip() for c in await fila.locator("td").all_inner_texts()]
        d = dict(zip(cab, celdas))
        numero = d.get("Número de Procedimiento", "")
        if numero and normalizar(d.get("Estado", "")) == "vigente":
            hallazgos.append(Hallazgo(
                portal=portal.codigo, numero=numero, estado=estado, entidad=nombre,
                titulo=d.get("Descripción", ""), estatus=d.get("Estado", ""), crudo=d))
    return hallazgos
