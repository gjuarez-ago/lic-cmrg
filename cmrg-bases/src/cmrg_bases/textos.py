"""Texto de los documentos descargados, página por página, sin salir de esta PC.

PDF con texto: se lee directo. PDF escaneado: OCR de Windows (español). DOCX y DOC: sin páginas,
todo el texto cuenta como una sola. El resultado se guarda en textos/ab/<sha256>.json, porque
el contenido de un blob nunca cambia y el OCR es lo lento.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import struct
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path
from xml.etree import ElementTree

log = logging.getLogger("cmrg_bases.textos")

VERSION = 1
LEGIBLES = ("pdf", "docx", "doc")
MIN_TEXTO_PAGINA = 40           # con menos letras, la página es una imagen
MAX_PAGINAS_OCR = 150
MAX_XML = 80 * 1024 * 1024
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class NoLegible(Exception):
    """El documento no se pudo leer; el mensaje es para la persona."""


@dataclass
class Texto:
    paginas: list[str]
    ocr: bool = False        # alguna página se leyó con OCR: puede traer errores
    sin_leer: int = 0        # páginas escaneadas que no se leyeron
    con_paginas: bool = True


def leer(ruta: Path, tipo: str, sha256: str, cache: Path, con_ocr: bool = True) -> Texto:
    archivo = cache / sha256[:2] / f"{sha256}.json"
    try:
        d = json.loads(archivo.read_text(encoding="utf-8"))
        if d.pop("version", None) == VERSION:
            guardado = Texto(**d)
            if not (con_ocr and guardado.sin_leer and not guardado.ocr):
                return guardado
    except (OSError, ValueError, TypeError):
        pass
    if tipo == "pdf":
        t = _pdf(ruta, con_ocr)
    elif tipo == "docx":
        t = Texto([_docx(ruta)], con_paginas=False)
    elif tipo == "doc":
        t = Texto([_doc(ruta)], con_paginas=False)
    else:
        raise NoLegible(f"no se leen archivos .{tipo}")
    tmp = archivo.with_suffix(f".{os.getpid()}.tmp")
    try:
        archivo.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps({"version": VERSION, **asdict(t)}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, archivo)
    except OSError as e:  # la caché solo ahorra tiempo: sin ella el texto sirve igual
        log.warning("No se guardó el texto de %s: %s", ruta.name, e)
        tmp.unlink(missing_ok=True)
    return t


# ---------------------------------------------------------------------- PDF
def _pdf(ruta: Path, con_ocr: bool) -> Texto:
    import pypdfium2 as pdfium

    try:
        doc = pdfium.PdfDocument(ruta)
    except pdfium.PdfiumError as e:
        raise NoLegible(f"el PDF no se pudo abrir ({e})") from None
    try:
        paginas = []
        for i in range(len(doc)):
            hoja = doc[i]
            texto = hoja.get_textpage().get_text_range()
            # U+FFFE: guion de corte de línea según PDFium.
            paginas.append(texto.replace("\ufffe", "").replace("\r\n", "\n"))
            hoja.close()
        vacias = [i for i, p in enumerate(paginas) if len(p.strip()) < MIN_TEXTO_PAGINA]
        leidas = 0
        if vacias and con_ocr:
            leidas = asyncio.run(_ocr(doc, vacias[:MAX_PAGINAS_OCR], paginas))
        return Texto(paginas, ocr=leidas > 0, sin_leer=len(vacias) - leidas)
    finally:
        doc.close()


async def _ocr(doc, indices: list[int], paginas: list[str]) -> int:
    """Reconoce las páginas dadas y las deja en `paginas`. Devuelve cuántas pudo leer."""
    try:
        from winrt.windows.globalization import Language
        from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.media.ocr import OcrEngine
        motor = OcrEngine.try_create_from_language(Language("es-MX")) or \
            OcrEngine.try_create_from_user_profile_languages()
    except (ImportError, OSError) as e:
        log.warning("Sin OCR en este equipo: %s", e)
        return 0
    if motor is None:
        log.warning("Windows no tiene instalado el reconocimiento de texto en español.")
        return 0
    leidas = 0
    for i in indices:
        hoja = doc[i]
        ancho, alto = hoja.get_size()
        escala = min(200 / 72, OcrEngine.max_image_dimension / max(ancho, alto, 1), 5000 / max(ancho, alto, 1))
        mapa = hoja.render(scale=escala, prefer_bgrx=True)
        imagen = SoftwareBitmap.create_copy_from_buffer(
            memoryview(bytes(mapa.buffer)), BitmapPixelFormat.BGRA8, mapa.width, mapa.height)
        resultado = await motor.recognize_async(imagen)
        paginas[i] = "\n".join(linea.text for linea in resultado.lines)
        mapa.close()
        hoja.close()
        leidas += 1
    return leidas


# ---------------------------------------------------------------------- Word
def _docx(ruta: Path) -> str:
    try:
        with zipfile.ZipFile(ruta) as z:
            if z.getinfo("word/document.xml").file_size > MAX_XML:
                raise NoLegible("el documento de Word es demasiado grande")
            raiz = ElementTree.fromstring(z.read("word/document.xml"))
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as e:
        raise NoLegible(f"el documento de Word está dañado ({e})") from None
    parrafos = []
    for p in raiz.iter(f"{_W}p"):
        trozos = []
        for n in p.iter():
            if n.tag == f"{_W}t":
                trozos.append(n.text or "")
            elif n.tag in (f"{_W}tab", f"{_W}br"):
                trozos.append(" ")
        parrafos.append("".join(trozos))
    return "\n".join(parrafos)


def _doc(ruta: Path) -> str:
    """Word 97-2003: sigue la tabla de piezas ([MS-DOC] 2.4.1) para armar el texto."""
    import olefile

    try:
        with olefile.OleFileIO(str(ruta)) as ole:
            wd = ole.openstream("WordDocument").read()
            banderas = struct.unpack_from("<H", wd, 0x0A)[0]
            if banderas & 0x0100:
                raise NoLegible("el documento de Word tiene contraseña")
            tabla = ole.openstream("1Table" if banderas & 0x0200 else "0Table").read()
        inicio, largo = struct.unpack_from("<II", wd, 0x01A2)
        clx, i = tabla[inicio:inicio + largo], 0
        while clx[i] == 1:  # formatos: no traen texto
            i += 3 + struct.unpack_from("<H", clx, i + 1)[0]
        if clx[i] != 2:
            raise ValueError("sin tabla de piezas")
        tam = struct.unpack_from("<I", clx, i + 1)[0]
        plc = clx[i + 5:i + 5 + tam]
        n = (tam - 4) // 12
        cps = struct.unpack_from(f"<{n + 1}I", plc, 0)
        partes = []
        for k in range(n):
            fc = struct.unpack_from("<I", plc, 4 * (n + 1) + 8 * k + 2)[0]
            letras = cps[k + 1] - cps[k]
            if fc & 0x40000000:
                pos = (fc & 0x3FFFFFFF) // 2
                partes.append(wd[pos:pos + letras].decode("cp1252", "replace"))
            else:
                partes.append(wd[fc:fc + 2 * letras].decode("utf-16-le", "replace"))
    except (OSError, struct.error, IndexError, ValueError) as e:
        raise NoLegible(f"el documento de Word no se pudo leer ({e})") from None
    texto = "".join(partes).replace("\r", "\n").replace("\x07", "\n").replace("\x0b", "\n").replace("\x0c", "\n")
    texto = re.sub(r"\x13[^\x14\x15]*\x14?", "", texto)  # instrucciones de campos (índices, ligas)
    return re.sub(r"[\x00-\x08\x0e-\x1f]", "", texto)
