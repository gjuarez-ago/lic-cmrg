"""Utilidades compartidas por los conectores: captura robusta de archivos, descarga HTTP
con la sesión del navegador y extracción de metadatos de una página."""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, Awaitable, Callable
from urllib.parse import unquote, urlparse

from ..errores import ArchivoRechazado, ErrorBloqueo, ErrorTransitorio, NoEncontrado

TIPOS_ARCHIVO = {
    "application/pdf", "application/zip", "application/x-zip-compressed", "application/octet-stream",
    "application/msword", "application/vnd.ms-excel", "application/vnd.ms-powerpoint",
    "application/vnd.rar", "application/x-rar-compressed", "application/x-7z-compressed",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}


@dataclass
class Captura:
    """Un archivo obtenido del portal, por cualquiera de las vías posibles."""

    descarga: Any = None          # playwright Download
    contenido: bytes | None = None
    nombre_sugerido: str | None = None
    url: str | None = None
    via: str = ""                 # descarga | respuesta | http


def nombre_desde_cabecera(cd: str | None) -> str | None:
    if not cd:
        return None
    m = re.search(r"filename\*\s*=\s*([^']*)'[^']*'([^;]+)", cd, re.I)
    if m:
        try:
            return unquote(m.group(2).strip().strip('"'), encoding=m.group(1) or "utf-8")
        except LookupError:
            return unquote(m.group(2).strip().strip('"'))
    m = re.search(r'filename\s*=\s*"([^"]+)"', cd, re.I) or re.search(r"filename\s*=\s*([^;]+)", cd, re.I)
    if m:
        nombre = m.group(1).strip()
        try:  # servidores que mandan UTF-8 crudo en latin-1
            nombre = nombre.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
        return nombre
    return None


def nombre_desde_url(url: str | None) -> str | None:
    if not url:
        return None
    base = PurePosixPath(unquote(urlparse(url).path)).name
    return base or None


def _es_respuesta_archivo(resp) -> bool:
    try:
        if resp.request.resource_type != "document":
            return False
    except Exception:  # noqa: BLE001
        return False
    cabeceras = resp.headers
    cd = (cabeceras.get("content-disposition") or "").lower()
    ct = (cabeceras.get("content-type") or "").split(";")[0].strip().lower()
    return "attachment" in cd or (ct in TIPOS_ARCHIVO and resp.status < 400)


async def capturar_archivo(pagina, accion: Callable[[], Awaitable[Any]], timeout_s: float,
                           gracia_descarga_s: float = 2.0) -> Captura:
    """Ejecuta `accion` (normalmente un clic) y entrega el archivo que resulte, venga como:
      1. evento de descarga en la misma página,
      2. descarga o documento en una ventana emergente (pestaña nueva),
      3. respuesta HTTP de un documento con Content-Disposition attachment o tipo de archivo
         (p. ej. un PDF que el navegador mostraría en línea).
    La descarga tiene preferencia: si llega una respuesta, se espera `gracia_descarga_s` por
    si el navegador la convierte en descarga. Las ventanas emergentes se cierran al final.
    """
    ctx = pagina.context
    descargas: list[Any] = []
    respuestas: list[Any] = []
    emergentes: list[Any] = []

    def on_descarga(d):
        descargas.append(d)

    def on_respuesta(r):
        if _es_respuesta_archivo(r):
            respuestas.append(r)

    def on_pagina(p):
        emergentes.append(p)
        p.on("download", on_descarga)
        p.on("response", on_respuesta)

    pagina.on("download", on_descarga)
    pagina.on("response", on_respuesta)
    ctx.on("page", on_pagina)
    loop = asyncio.get_running_loop()
    try:
        await accion()
        limite = loop.time() + timeout_s
        vista_respuesta: float | None = None
        while loop.time() < limite:
            if descargas:
                d = descargas[0]
                return Captura(descarga=d, nombre_sugerido=d.suggested_filename, url=d.url, via="descarga")
            if respuestas:
                if vista_respuesta is None:
                    vista_respuesta = loop.time()
                elif loop.time() - vista_respuesta >= gracia_descarga_s:
                    r = respuestas.pop(0)
                    vista_respuesta = None
                    try:
                        cuerpo = await r.body()
                    except Exception:  # noqa: BLE001 - el cuerpo no siempre está disponible
                        continue
                    nombre = nombre_desde_cabecera(r.headers.get("content-disposition")) or nombre_desde_url(r.url)
                    return Captura(contenido=cuerpo, nombre_sugerido=nombre, url=r.url, via="respuesta")
            await asyncio.sleep(0.25)
        raise ErrorTransitorio(f"El portal no entregó el archivo en {int(timeout_s)} s.")
    finally:
        pagina.remove_listener("download", on_descarga)
        pagina.remove_listener("response", on_respuesta)
        ctx.remove_listener("page", on_pagina)
        for p in emergentes:
            try:
                if not p.is_closed():
                    await p.close()
            except Exception:  # noqa: BLE001
                pass


async def descargar_http(ctx, url: str, timeout_s: float, bytes_max: int) -> Captura:
    """Descarga directa reutilizando cookies del contexto del navegador. Más rápida que
    hacer clic, y no deja ventanas abiertas."""
    try:
        resp = await ctx.request.get(url, timeout=timeout_s * 1000, max_redirects=5, fail_on_status_code=False)
    except Exception as e:  # noqa: BLE001 - errores de red de Playwright
        raise ErrorTransitorio(f"Error de red al descargar {url}: {e}") from e
    try:
        estado = resp.status
        if estado in (401, 403, 429):
            raise ErrorBloqueo(f"El portal respondió {estado} al descargar {url}.")
        if estado == 404 or estado == 410:
            raise NoEncontrado(f"El documento ya no existe en el portal ({estado}): {url}")
        if estado >= 500:
            raise ErrorTransitorio(f"El portal respondió {estado} al descargar {url}.")
        if estado >= 400:
            raise ErrorBloqueo(f"El portal respondió {estado} al descargar {url}.")
        largo = resp.headers.get("content-length")
        if largo and largo.isdigit() and int(largo) > bytes_max:
            raise ArchivoRechazado(f"El archivo anuncia {largo} bytes; límite {bytes_max}.")
        cuerpo = await resp.body()
        nombre = nombre_desde_cabecera(resp.headers.get("content-disposition")) or nombre_desde_url(resp.url)
        return Captura(contenido=cuerpo, nombre_sugerido=nombre, url=resp.url, via="http")
    finally:
        await resp.dispose()


# JavaScript ejecutado en la página. Devuelve el encabezado más cercano antes del
# elemento (caption de la tabla, h1-h6, legend o un bloque corto de texto sin enlaces).
JS_ENCABEZADO = r"""
(el) => {
  const corto = (t) => (t || '').trim().split('\n')[0].trim().slice(0, 120);
  let n = el.closest('table') || el;
  for (let nivel = 0; n && nivel < 8; nivel++) {
    if (n.tagName === 'TABLE' && n.caption && corto(n.caption.innerText)) return corto(n.caption.innerText);
    let p = n.previousElementSibling;
    for (let pasos = 0; p && pasos < 6; pasos++) {
      const t = corto(p.innerText);
      if (/^H[1-6]$/.test(p.tagName) || p.tagName === 'LEGEND') { if (t) return t; }
      else if (t && t.length <= 80 && !p.querySelector('a, table, input, select')) return t;
      p = p.previousElementSibling;
    }
    n = n.parentElement;
  }
  return '';
}
"""

# Pares etiqueta/valor visibles (tablas de dos columnas, <dt>/<dd>, "Etiqueta:" + hermano).
JS_PARES = r"""
() => {
  const limpio = (t) => (t || '').replace(/\s+/g, ' ').trim();
  const out = {};
  const poner = (k, v) => {
    k = limpio(k).replace(/:$/, ''); v = limpio(v);
    if (k && v && k.length <= 80 && v.length <= 1000 && !(k in out)) out[k] = v;
  };
  document.querySelectorAll('tr').forEach(tr => {
    const c = tr.querySelectorAll('th, td');
    if (c.length === 2) poner(c[0].innerText, c[1].innerText);
  });
  document.querySelectorAll('dt').forEach(dt => {
    const dd = dt.nextElementSibling;
    if (dd && dd.tagName === 'DD') poner(dt.innerText, dd.innerText);
  });
  document.querySelectorAll('label, strong, b, span, div, p').forEach(e => {
    if (e.children.length > 1) return;
    const t = limpio(e.innerText);
    if (t.endsWith(':') && t.length <= 80) {
      // Compras MX: <label>Etiqueta:</label><br><span>Valor</span>; el <br> no es el valor.
      let s = e.nextElementSibling;
      while (s && s.tagName === 'BR') s = s.nextElementSibling;
      if (s) poner(t, s.innerText);
    }
  });
  return out;
}
"""

def limpiar_grupo(texto: str | None, defecto: str = "Documentos") -> str:
    """Quita anotaciones entre corchetes o paréntesis al final (zonas horarias, notas)."""
    t = (texto or "").strip()
    final = re.compile(r"\s*(\[[^\]]*\]|\((?:[^()]|\([^()]*\))*\))$")
    while True:
        nuevo = final.sub("", t).strip()
        if nuevo == t:
            break
        t = nuevo
    return re.sub(r"\s+", " ", t).strip() or defecto


# Mapa de etiquetas comunes en portales mexicanos -> campo normalizado.
ETIQUETAS = {
    "titulo": r"(descripcion|nombre) (del|de la) (procedimiento|contratacion|concurso|licitacion)|^objeto|^titulo|descripcion general|^descripcion$",
    # Anclado al inicio: "Correo electrónico unidad compradora" no es la dependencia.
    "dependencia": r"^(dependencia|entidad convocante|unidad compradora|area contratante|unidad requirente|convocante)",
    # "Estado" a secas suele ser el estatus (Vigente/Cerrado), no la entidad: no se usa.
    "estado": r"entidad federativa|lugar de entrega",
    "municipio": r"municipio|localidad|ubicacion del sitio",
    "tipo_procedimiento": r"tipo de (procedimiento|contratacion)|caracter|modalidad",
    "fecha_publicacion": r"fecha (y hora )?(de )?publicacion",
    "fecha_limite": r"presentacion y apertura|apertura de (proposiciones|propuestas|ofertas)|fecha limite",
}


def mapear_pares(pares: dict[str, str]) -> dict[str, str]:
    from ..clasificacion import normalizar

    salida: dict[str, str] = {}
    for clave, valor in pares.items():
        k = normalizar(clave)
        for campo, patron in ETIQUETAS.items():
            if campo not in salida and re.search(patron, k):
                salida[campo] = valor
                break
    return salida


async def extraer_metadatos(pagina) -> dict[str, Any]:
    """Mejor esfuerzo: devuelve {'crudo': pares, ...campos mapeados}. No inventa campos."""
    try:
        pares = await pagina.evaluate(JS_PARES)
    except Exception:  # noqa: BLE001
        return {}
    return {"crudo": pares, **mapear_pares(pares)}
