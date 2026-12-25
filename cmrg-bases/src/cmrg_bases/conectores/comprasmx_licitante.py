"""Compras MX desde el área de licitante (/contrataciones/), con la sesión que la persona
inició a mano (`cmrg-bases iniciar-sesion`). Con sesión el portal no pide la validación
matemática al descargar.

Flujo observado el 23/12/2026: lista de procedimientos con pestañas "Mis procedimientos"
y "Procedimientos vigentes", filtro por número, número como enlace (td.p-link2) al detalle
(#/licitante/procedimiento-detalle-lp/<uuid>), datos en campos de solo lectura dentro de
paneles plegables, y en ANEXOS una fila por tipo de documento con dos íconos:
"Listar documentos" (diálogo con los archivos) y "Descargar documentos" (un archivo
directo si la fila trae uno; un ZIP con el nombre de la fila si trae varios).

Solo se consulta y descarga. Nunca se presionan "Agregar a mis procedimientos" ni nada de
"Mi proposición" o "Solicitudes de aclaración": esas acciones quedan a nombre de CMRG.
"""
from __future__ import annotations

import logging
import re

from playwright.async_api import TimeoutError as PWTimeout

from ..errores import (ErrorBloqueo, ErrorCandado, ErrorEstructura, ErrorTransitorio, NoEncontrado,
                       SesionCaducada)
from .base import DocEsperado, Referencia, Resultado
from .util import capturar_archivo, mapear_pares

log = logging.getLogger("cmrg_bases.conectores.comprasmx")

URL_LICITANTE = "https://comprasmx.buengobierno.gob.mx/contrataciones/#/licitante/lista-procedimientos"
RUTA_LISTA = "/licitante/lista-procedimientos"
SECCIONES = ("DATOS DEL ENTE CONTRATANTE", "DATOS GENERALES", "CRONOGRAMA DE EVENTOS",
             "DATOS ESPECÍFICOS", "ANEXOS")
MAX_PAGINAS_ANEXOS = 20
TAMAÑO = re.compile(r"^\d+([.,]\d+)?\s*(bytes|kb|mb|gb)$", re.IGNORECASE)

MENSAJE_SESION = ("La sesión de Compras MX no está activa (caducó o se cerró). Vuelve a entrar con: "
                  "cmrg-bases iniciar-sesion --portal comprasmx --url {url}  y luego: cmrg-bases reintentar --espera")

# Pares etiqueta -> valor de los campos de solo lectura, en orden de aparición: cada campo
# toma la etiqueta visible más reciente que lo precede.
JS_PARES_CAMPOS = r"""
() => {
  const L = t => (t || '').replace(/\s+/g, ' ').trim();
  const out = {};
  let etiqueta = '';
  for (const e of document.querySelectorAll('label, input, textarea')) {
    if (!(e.offsetWidth || e.offsetHeight)) continue;
    // textContent: en los paneles recién desplegados innerText de las etiquetas sale vacío.
    if (e.tagName === 'LABEL') { etiqueta = L(e.textContent).replace(/\*/g, '').trim().replace(/:$/, ''); continue; }
    if (e.type === 'checkbox' || e.type === 'radio' || !e.value) continue;
    if (etiqueta && !(etiqueta in out) && etiqueta.length <= 120) out[etiqueta] = L(e.value).slice(0, 1000);
  }
  return out;
}
"""

JS_MARCAR_FILTRO_NUMERO = r"""
() => {
  const L = t => (t || '').replace(/\s+/g, ' ').trim().toLowerCase();
  for (const i of document.querySelectorAll('input')) {
    if (!i.offsetWidth) continue;
    let c = i;
    for (let k = 0; k < 5 && c; k++) {
      c = c.parentElement;
      const l = c && c.querySelector('label');
      if (l) {
        if (L(l.innerText).startsWith('número de procedimiento')) { i.setAttribute('data-cmrg', 'numero'); return true; }
        break;
      }
    }
  }
  return false;
}
"""


# Candado: controles que podrían actuar a nombre de CMRG. Nunca se presionan, aunque el
# portal cambie y un selector termine apuntando a ellos.
PROHIBIDOS = re.compile(
    # Al inicio de palabra: "Descargar" no debe chocar con "cargar".
    r"(?<![a-záéíóúñ])(agregar|participa|enviar|env[ií]o|firma|registr|guardar|aceptar|confirmar|presentar|"
    r"manifest|inscrib|eliminar|borrar|cancelar|solicitar|adjuntar|cargar|subir|responder|proposici)",
    re.IGNORECASE,
)
PERMITIDOS = re.compile(r"^(descargar documentos|listar documentos|buscar|procedimientos vigentes|cerrar|"
                        r"first page|previous page|next page|last page|datos del ente contratante|datos generales|"
                        r"cronograma de eventos|datos espec[ií]ficos|anexos)$", re.IGNORECASE)

JS_DESCRIBIR = r"""e => [e.innerText || '', e.getAttribute('ptooltip') || '', e.getAttribute('aria-label') || '',
                       e.getAttribute('title') || ''].map(t => t.replace(/\s+/g, ' ').trim()).filter(Boolean).join(' | ')"""


async def clic(locator) -> None:
    """Clic enviado directo al elemento, tras pasar el candado. El menú lateral del portal
    puede quedar encimado (en ventana visible) y un clic normal espera a que nada lo tape."""
    descripcion = (await locator.evaluate(JS_DESCRIBIR)).strip()
    partes = [p.strip() for p in descripcion.split("|") if p.strip()]
    # 1) Si cualquier texto del control (letrero, tooltip, aria-label, title) suena a una
    #    acción a nombre de CMRG, se bloquea siempre.
    # 2) Si no, solo pasa lo que está en la lista blanca, la celda con el número (abre el
    #    detalle) o la X de un diálogo. Cualquier otra cosa también se bloquea.
    if any(PROHIBIDOS.search(p) for p in partes):
        raise ErrorCandado(f"Se bloqueó un clic en un control prohibido: '{descripcion}'.")
    exento = await locator.evaluate("e => e.matches('td.p-link2, .p-dialog-header-close')")
    if not exento and not any(PERMITIDOS.match(p) for p in partes):
        raise ErrorCandado(f"Se bloqueó un clic en un control fuera de la lista permitida: '{descripcion or 'sin texto'}'.")
    await locator.dispatch_event("click")


class FlujoLicitante:
    def __init__(self, conector):
        self.conector = conector
        self.portal = conector.portal
        self._paso = "inicio"
        self._rechazo: str | None = None

    @property
    def paso(self) -> str:
        return self._paso

    @paso.setter
    def paso(self, valor: str) -> None:
        self.revisar_rechazo()
        self._paso = valor
        log.info("comprasmx licitante: %s", valor)

    def revisar_rechazo(self) -> None:
        if self._rechazo:
            if self._rechazo.startswith("401"):
                raise SesionCaducada(MENSAJE_SESION.format(url=URL_LICITANTE) + f" (respuesta {self._rechazo})")
            raise ErrorBloqueo(f"Compras MX respondió {self._rechazo}. Se detiene para no insistir.")

    @property
    def url(self) -> str:
        return str(self.portal.extra.get("url_licitante") or URL_LICITANTE)

    # ------------------------------------------------------------------ flujo
    async def descargar(self, ref: Referencia, sesion) -> Resultado:
        page = await sesion.pagina()
        try:
            return await self._descargar(page, ref, sesion)
        except Exception:
            await self._captura_de_falla(page, ref, sesion)
            self.revisar_rechazo()  # si hubo un 401/403/429, ese es el motivo real
            raise

    async def _captura_de_falla(self, page, ref: Referencia, sesion) -> None:
        """Deja una imagen de la pantalla para diagnosticar fallas del portal."""
        try:
            carpeta = sesion.settings.datos / "diagnostico"
            carpeta.mkdir(parents=True, exist_ok=True)
            ruta = carpeta / f"comprasmx_{re.sub(r'[^A-Za-z0-9-]', '_', ref.numero)}.png"
            await page.screenshot(path=str(ruta), full_page=True)
            log.warning("Captura de la falla: %s (paso: %s)", ruta, self.paso)
        except Exception:  # noqa: BLE001
            pass

    async def _descargar(self, page, ref: Referencia, sesion) -> Resultado:
        # Cualquier 401/403/429 del portal detiene todo: no se insiste.
        def vigilar(resp):
            if (self._rechazo is None and resp.status in (401, 403, 429)
                    and "comprasmx.buengobierno.gob.mx" in resp.url
                    and resp.request.resource_type in ("document", "xhr", "fetch")):
                self._rechazo = f"{resp.status} en {resp.url.split('?')[0][:120]}"
        page.on("response", vigilar)
        await self._abrir_lista(page, sesion)
        await self._buscar_y_abrir(page, ref.numero, sesion)
        url_oficial = page.url

        self.paso = "desplegar secciones"
        for seccion in SECCIONES:  # desplegar paneles: solo cambia la vista
            boton = page.get_by_role("button", name=seccion, exact=True)
            if await boton.count() and await boton.first.get_attribute("aria-expanded") != "true":
                await clic(boton.first)
                await page.wait_for_timeout(800)
        try:
            await page.locator("i.pi-download[ptooltip='Descargar documentos']").first.wait_for()
        except PWTimeout:
            raise ErrorEstructura("El detalle de licitante no muestra anexos descargables.") from None

        self.paso = "leer datos del procedimiento"
        pares = await page.evaluate(JS_PARES_CAMPOS)
        meta = {"crudo": pares, **mapear_pares(pares), "url_oficial": url_oficial, "via": "licitante"}

        self.paso = "listar anexos"
        filas = await self._leer_anexos(page, sesion)
        meta["grupos_anexos"] = [{"tipo": f["tipo"], "descripcion": f["descripcion"], "archivos": len(f["archivos"])}
                                 for f in filas]
        inventario = [DocEsperado(grupo=f["tipo"], nombre=a) for f in filas for a in f["archivos"]]
        esperados = len(inventario)

        huella = sesion.huella(inventario, esperados)
        if sesion.sin_cambios(huella):
            return Resultado(esperados, esperados, meta, inventario, sin_cambios=True,
                             notas=["Inventario sin cambios desde la última descarga completa."])

        obtenidos, notas = 0, []
        for f in filas:
            varios = len(f["archivos"]) > 1
            doc = DocEsperado(grupo=f["tipo"],
                              nombre=f"{f['descripcion']}.zip" if varios else f["archivos"][0],
                              descripcion=f"{len(f['archivos'])} archivo(s)")
            # Un ZIP se vuelve a bajar siempre: es un solo clic y así se revalidan sus
            # archivos (si alguno falló antes, el ZIP queda VERIFICADO pero el archivo no).
            if not varios and sesion.ya_verificado(doc):
                obtenidos += 1
                continue
            self.paso = f"descargar {f['tipo']} / {f['descripcion']}"
            try:
                await f["ir"]()
                await sesion.pausa()
                captura = await capturar_archivo(page, lambda: clic(f["boton"]), self.portal.timeout_descarga_s)
                guardado = await sesion.guardar(captura, doc)
            except (ErrorTransitorio, PWTimeout) as e:
                sesion.error_documento(doc, e)
                notas.append(f"{f['tipo']} / {f['descripcion']}: {e}")
                continue
            if varios:
                if guardado.tipo != "zip":
                    # Un archivo suelto no es la fila completa: no debe quedar como verificado.
                    e = ErrorTransitorio(f"se esperaba un ZIP con {len(f['archivos'])} archivos y llegó un {guardado.tipo}.")
                    sesion.error_documento(doc, e)
                    notas.append(f"{f['descripcion']}: {e}")
                else:
                    obtenidos += guardado.miembros_ok
                    if guardado.miembros_error:
                        notas.append(f"{f['descripcion']}: {guardado.miembros_error} archivo(s) del ZIP no pasaron la validación.")
            else:
                obtenidos += 1
        self.revisar_rechazo()
        return Resultado(esperados, min(obtenidos, esperados), meta, inventario, notas=notas)

    # ------------------------------------------------------------------ pasos
    async def _abrir_lista(self, page, sesion) -> None:
        self.paso = "abrir lista de procedimientos"
        await sesion.pausa()
        await page.goto(self.url, wait_until="domcontentloaded")
        try:
            await page.wait_for_load_state("networkidle", timeout=30000)
        except PWTimeout:
            pass
        if "/auth/realms/" in page.url:  # el portal mandó a la pantalla de acceso
            raise SesionCaducada(MENSAJE_SESION.format(url=URL_LICITANTE))
        # Al entrar, el portal redirige a #/: se vuelve a la lista.
        if RUTA_LISTA not in page.url:
            await page.evaluate("r => { location.hash = r; }", RUTA_LISTA)
        pestaña = page.get_by_text("Procedimientos vigentes", exact=True).first
        try:
            await pestaña.wait_for(timeout=45000)
        except PWTimeout:
            if "/auth/realms/" in page.url or not await page.get_by_text("Usuario", exact=True).count():
                raise SesionCaducada(MENSAJE_SESION.format(url=URL_LICITANTE)) from None
            raise ErrorEstructura("No apareció la pestaña 'Procedimientos vigentes'.") from None
        self.paso = "pestaña Procedimientos vigentes"
        await sesion.pausa()
        await clic(pestaña)
        # La pestaña "Mis procedimientos" sigue en la página, oculta: solo cuenta lo visible.
        await page.locator("td.p-link2:visible").first.wait_for()

    async def _buscar_y_abrir(self, page, numero: str, sesion) -> None:
        self.paso = f"buscar {numero}"
        if not await page.evaluate(JS_MARCAR_FILTRO_NUMERO):
            raise ErrorEstructura("No se encontró el filtro 'Número de procedimiento de contratación'.")
        await page.locator("[data-cmrg=numero]").fill(numero)
        await sesion.pausa()
        await clic(page.locator("button:visible").filter(has_text=re.compile(r"^\s*Buscar\s*$")).first)
        celda = page.locator("td.p-link2:visible").filter(has_text=numero)
        try:
            await celda.first.wait_for(timeout=45000)
        except PWTimeout:
            raise NoEncontrado(f"{numero} no aparece en los procedimientos vigentes del área de licitante.") from None
        self.paso = "abrir detalle"
        await sesion.pausa()
        await clic(celda.first)
        try:
            await page.get_by_role("button", name="ANEXOS", exact=True).wait_for()
        except PWTimeout:
            raise ErrorEstructura("No abrió el detalle del procedimiento.") from None

    async def _leer_anexos(self, page, sesion) -> list[dict]:
        """Recorre las filas de ANEXOS (todas las páginas). Para cada fila lista sus archivos
        con 'Listar documentos' (solo lectura) y guarda cómo volver a ella para descargar."""
        panel = page.locator(".p-accordion-tab").filter(
            has=page.get_by_role("button", name="ANEXOS", exact=True))
        tabla = panel.locator("table").first
        filas: list[dict] = []
        for num_pagina in range(MAX_PAGINAS_ANEXOS):
            renglones = tabla.locator("tbody tr").filter(has=page.locator("i.pi-download"))
            for i in range(await renglones.count()):
                renglon = renglones.nth(i)
                celdas = [c.strip() for c in await renglon.locator("td").all_inner_texts()]
                if len(celdas) < 4:
                    raise ErrorEstructura(f"La tabla de anexos cambió: {len(celdas)} columnas.")
                archivos = await self._listar(page, renglon, sesion)
                if not archivos:
                    continue
                filas.append({
                    "tipo": celdas[1].replace("*", "").strip(),
                    "descripcion": celdas[2].strip() or celdas[1].replace("*", "").strip(),
                    "archivos": archivos,
                    "boton": renglon.locator("i.pi-download[ptooltip='Descargar documentos']"),
                    "ir": self._ir_a_pagina(panel, num_pagina),
                })
            siguiente = panel.locator("button.p-paginator-next")
            if not await siguiente.count() or not await siguiente.first.is_enabled():
                break
            await clic(siguiente.first)
            await page.wait_for_timeout(1500)
        if not filas:
            raise ErrorEstructura("ANEXOS no lista archivos.")
        if num_pagina:  # se recorrió más de una página: volver a la primera
            await self._ir_a_pagina(panel, 0)()
        return filas

    @staticmethod
    def _ir_a_pagina(panel, num_pagina: int):
        async def ir():
            primera = panel.locator("button.p-paginator-first")
            if await primera.count() and await primera.first.is_enabled():
                await clic(primera.first)
            for _ in range(num_pagina):
                await clic(panel.locator("button.p-paginator-next").first)
            if num_pagina:
                await panel.page.wait_for_timeout(1000)
        return ir

    async def _listar(self, page, renglon, sesion) -> list[str]:
        await sesion.pausa()
        await clic(renglon.locator("i.pi-list[ptooltip='Listar documentos']"))
        dialogo = page.locator(".p-dialog:visible").last
        try:
            await dialogo.locator("tbody tr").first.wait_for(timeout=20000)
        except PWTimeout:
            raise ErrorEstructura("'Listar documentos' no mostró la lista de archivos.") from None
        nombres = []
        for fila in await dialogo.locator("tbody tr").all():
            celdas = [c.strip() for c in await fila.locator("td").all_inner_texts()]
            nombre = next((c for c in celdas[1:] if "." in c and not TAMAÑO.match(c)), "")
            if nombre:
                nombres.append(nombre)
        cerrar = dialogo.locator(".p-dialog-header-close")
        if await cerrar.count():
            await clic(cerrar.first)
        else:
            await page.keyboard.press("Escape")
        await dialogo.wait_for(state="hidden")
        return nombres
