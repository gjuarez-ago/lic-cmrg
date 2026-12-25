"""Búsqueda de procedimientos vigentes por entidad federativa, SIN cuenta.

- Compras MX: sitio público (/sitiopublico/), filtro "Entidad Federativa" dentro de
  "Filtros". Nunca usa la sesión guardada: la cuenta de CMRG solo se usa para descargar
  los expedientes ya elegidos.
- CFE: Micrositio de Concursos, filtros #entidadFederativa y #estado (Vigente).

Se hace una búsqueda por entidad (así cada resultado sabe de qué entidad es), con las
mismas pausas que el portal usa al descargar.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

from playwright.async_api import Error as PWError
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


async def buscar(portal: Portal, estados: list[str], clasificador: Clasificador,
                 errores: list[str] | None = None, diagnostico: Path | None = None) -> list[Hallazgo]:
    """Con `errores`, una entidad que falla se anota ahí y se sigue con las demás; sin él, se
    lanza el error. Con `diagnostico` (carpeta), guarda una captura de la página que falló."""
    if portal.conector == "comprasmx":
        funcion = _buscar_comprasmx
    elif portal.conector == "cfe":
        funcion = _buscar_cfe
    else:
        raise ErrorConfiguracion(f"La búsqueda por entidad no está disponible para {portal.codigo}.")
    limitador = Limitador(portal.pausa_s, portal.pausa_max_s)

    async def una(pool, estado: str) -> list[Hallazgo]:
        # Un contexto limpio por entidad: el portal recuerda los filtros entre búsquedas
        # (incluso al recargar) y mezclaría entidades. Sin estado_sesion: nunca usa la cuenta.
        async with pool.contexto(visible=False, sigilo=portal.sigilo) as ctx:
            page = await ctx.new_page()
            page.set_default_timeout(portal.timeout_navegacion_s * 1000)
            try:
                return await funcion(page, portal, estado, clasificador, limitador)
            except Exception:
                if diagnostico is not None:
                    try:
                        diagnostico.mkdir(parents=True, exist_ok=True)
                        await page.screenshot(path=str(diagnostico / f"busqueda_{portal.codigo}_{estado}.png"),
                                              timeout=10000)
                    except Exception:  # noqa: BLE001 - la página pudo haberse cerrado
                        pass
                raise

    hallazgos: list[Hallazgo] = []
    async with PoolNavegador() as pool:
        for estado in estados:
            try:
                encontrados = await una(pool, estado)
            except (ErrorEstructura, PWError) as e:
                # El portal a veces no termina de pintar los filtros: un solo intento más.
                log.warning("%s %s: se repite la búsqueda (%s)", portal.codigo, estado, str(e).split("\n")[0])
                try:
                    encontrados = await una(pool, estado)
                except (ErrorEstructura, PWError) as e2:
                    if errores is None:
                        raise
                    log.error("%s %s: falló la búsqueda: %s", portal.codigo, estado, e2)
                    errores.append(f"{estado}: {str(e2).splitlines()[0]}")
                    continue
            log.info("%s %s: %d vigentes", portal.codigo, estado, len(encontrados))
            hallazgos += encontrados
    return hallazgos


def _opcion_de(opciones: list[str], estado: str, clasificador: Clasificador) -> str:
    candidatas = [o for o in opciones if clasificador.estado_de(o) == estado]
    if len(candidatas) != 1:
        raise ErrorEstructura(f"No se encontró una opción única de entidad para {estado} (opciones: {candidatas}).")
    return candidatas[0]


# ---------------------------------------------------------------------- Compras MX
def _consulta(filtrada: bool):
    """Reconoce la respuesta del portal con la lista de expedientes, con o sin filtro de entidad."""
    def es(resp) -> bool:
        if "/sitiopublico/expedientes" not in resp.url or resp.request.method != "POST":
            return False
        try:
            return bool(json.loads(resp.request.post_data or "{}").get("id_entidad_federativa")) == filtrada
        except ValueError:
            return False
    return es


async def _numeros(resp) -> tuple[list[str], bool]:
    """Números de la respuesta y si están todos (el portal entrega hasta 100 por consulta)."""
    try:
        registros = (await resp.json())["data"][0]["registros"]
        return [str(x["numero_procedimiento"]).strip() for x in registros], len(registros) < 100
    except (ValueError, KeyError, IndexError, TypeError):
        raise ErrorEstructura("Cambió la respuesta de la búsqueda de Compras MX.") from None


async def _buscar_comprasmx(page, portal: Portal, estado: str, clasificador: Clasificador,
                            limitador: Limitador) -> list[Hallazgo]:
    await limitador.esperar()
    # Misma URL en cada entidad: la aplicación no recarga sola y conservaría el panel abierto
    # y la entidad anterior seleccionada. Se fuerza una carga limpia.
    # Al abrir, el portal hace una consulta general. Si llega después de elegir la entidad, borra
    # el filtro: hay que esperarla antes de tocar nada.
    async with page.expect_response(_consulta(filtrada=False)) as inicial:
        await page.goto(URL_PUBLICO_CMX, wait_until="domcontentloaded")
    await inicial.value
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
    # El portal sigue cargando catálogos y a veces borra lo elegido: si el filtro queda vacío, se
    # vuelve a elegir. Solo si está vacío: un segundo clic sobre lo ya elegido lo quitaría.
    for intento in range(3):
        await control.click()
        opciones = page.locator("li[role=option]:visible")
        await opciones.first.wait_for()
        nombre = _opcion_de([t.strip() for t in await opciones.all_inner_texts()], estado, clasificador)
        await opciones.filter(has_text=re.compile(rf"^\s*{re.escape(nombre)}\s*$")).first.click()
        await page.keyboard.press("Escape")
        await page.wait_for_timeout(1500)
        elegido = " ".join((await control.locator(".p-multiselect-label").inner_text()).split())
        if normalizar(elegido):
            break
        log.info("%s %s: el portal borró el filtro (intento %d)", portal.codigo, estado, intento + 1)
    # Verificación: el filtro debe mostrar exactamente la entidad pedida.
    if normalizar(elegido) != normalizar(nombre):
        raise ErrorEstructura(f"El filtro de entidad quedó en '{elegido}' en lugar de '{nombre}'.")
    await limitador.esperar()
    # Se espera la respuesta filtrada y a que la tabla la muestre: leer antes daría la lista
    # general, con licitaciones de otros estados.
    async with page.expect_response(_consulta(filtrada=True)) as filtrada:
        await page.get_by_role("button", name="Buscar").first.click()
    numeros, completa = await _numeros(await filtrada.value)
    if not numeros:
        return []
    await page.locator("table tbody tr:first-child").filter(has_text=numeros[0]).first.wait_for()
    await page.wait_for_timeout(1000)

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
    hallazgos = [h for h in hallazgos if h.numero]
    if completa and {h.numero for h in hallazgos} != set(numeros):
        raise ErrorEstructura(f"La tabla de {nombre} mostró {len(hallazgos)} expedientes y el portal entregó {len(numeros)}.")
    return hallazgos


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
