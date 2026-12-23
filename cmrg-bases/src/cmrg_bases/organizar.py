"""Organización: carpetas por características (vistas) e índice en Excel.

Las vistas se generan desde la base de datos; se pueden borrar y regenerar sin perder
nada, porque los originales viven en blobs/. En modo "enlaces" se usan hardlinks: no
ocupan espacio extra en disco (mismo volumen NTFS).
"""
from __future__ import annotations

import json
import logging
import os
import shutil
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath

from .config import Settings
from .db import BaseDatos
from .validacion import nombre_seguro

log = logging.getLogger("cmrg_bases.organizar")

LARGO_MAX_RUTA = 240  # margen bajo el límite clásico de 260 de Windows


@dataclass
class ResumenVistas:
    carpeta: Path | None
    archivos: int
    enlaces: int
    copias: int
    omitidos: int


class _Campos(dict):
    def __missing__(self, clave):
        return "SIN_DATO"


def _campos(op) -> _Campos:
    anio = (op["fecha_publicacion"] or op["creado"] or "")[:4]
    return _Campos(
        unidad=op["unidad"] or "SIN_UNIDAD",
        estado=op["estado"] or "SIN_ESTADO",
        especialidad=op["especialidad"] or "SIN_ESPECIALIDAD",
        portal=op["portal"],
        numero=op["numero"],
        dependencia=(op["dependencia"] or "SIN_DEPENDENCIA")[:60],
        tipo_procedimiento=op["tipo_procedimiento"] or "SIN_TIPO",
        anio=anio or "SIN_ANIO",
    )


def carpeta_expediente(settings: Settings, op) -> Path:
    plantilla = settings.vistas.plantilla.replace("\\", "/")
    partes = [nombre_seguro(p.format_map(_campos(op)), 60) for p in plantilla.split("/") if p]
    return Path(*partes)


def _enlazar(origen: Path, destino: Path, modo: str) -> str:
    destino.parent.mkdir(parents=True, exist_ok=True)
    if modo == "enlaces":
        try:
            os.link(origen, destino)
            return "enlace"
        except OSError:
            pass  # otro volumen o sistema de archivos sin hardlinks
    shutil.copy2(origen, destino)
    return "copia"


def _destino_unico(destino: Path, usados: set[str]) -> Path:
    clave = str(destino).lower()
    if clave not in usados:
        usados.add(clave)
        return destino
    n = 2
    while True:
        candidato = destino.with_name(f"{destino.stem} ({n}){destino.suffix}")
        if str(candidato).lower() not in usados:
            usados.add(str(candidato).lower())
            return candidato
        n += 1


def _acortar(destino: Path) -> Path:
    if len(str(destino)) <= LARGO_MAX_RUTA:
        return destino
    sobra = len(str(destino)) - LARGO_MAX_RUTA
    stem = destino.stem[: max(10, len(destino.stem) - sobra - 1)]
    return destino.with_name(f"{stem}~{destino.suffix}")


def construir_vistas(settings: Settings, db: BaseDatos) -> ResumenVistas:
    modo = settings.vistas.modo
    if modo == "ninguna":
        return ResumenVistas(None, 0, 0, 0, 0)
    raiz = settings.datos / "vistas"
    nueva = settings.datos / f"vistas.nueva-{datetime.now():%Y%m%d%H%M%S}"
    if nueva.exists():
        shutil.rmtree(nueva)
    usados: set[str] = set()
    archivos = enlaces = copias = omitidos = 0

    for op in db.oportunidades():
        base = nueva / carpeta_expediente(settings, op)
        for d in db.documentos(op["id"]):
            if d["estado"] != "VERIFICADO" or not d["blob_ruta"]:
                continue
            # El ZIP global no se repite si su contenido ya está extraído.
            if d["blob_tipo"] == "zip" and db.tiene_hijos(d["id"]):
                continue
            origen = Path(d["blob_ruta"])
            if not origen.exists():
                log.warning("Falta el archivo en el almacén: %s", origen)
                omitidos += 1
                continue
            if settings.vistas.subcarpeta == "tipo_documento":
                sub = d["tipo_documento"] or "OTRO"
            elif settings.vistas.subcarpeta == "grupo":
                sub = d["grupo"] or "SIN_GRUPO"
            else:
                sub = ""
            carpeta = base / nombre_seguro(sub, 60) if sub else base
            if d["ruta_en_zip"]:
                # Conserva subcarpetas internas del ZIP (sin la parte de ZIPs anidados).
                partes = [nombre_seguro(x, 60) for x in PurePosixPath(d["ruta_en_zip"]).parts[:-1]
                          if not x.lower().endswith(".zip")]
                carpeta = carpeta.joinpath(*partes) if partes else carpeta
            nombre = nombre_seguro(d["nombre"])
            if not PurePosixPath(nombre).suffix and d["blob_tipo"]:
                nombre = f"{nombre}.{d['blob_tipo']}"
            destino = _acortar(_destino_unico(carpeta / nombre, usados))
            try:
                tipo = _enlazar(origen, destino, modo)
            except OSError as e:
                log.warning("No se pudo crear %s: %s", destino, e)
                omitidos += 1
                continue
            archivos += 1
            enlaces += tipo == "enlace"
            copias += tipo == "copia"

    # Sustituir la vista anterior. Si algún archivo está abierto en Windows, se conserva
    # la nueva con su nombre con fecha y se avisa.
    final = raiz
    try:
        if raiz.exists():
            shutil.rmtree(raiz)
        nueva.rename(raiz) if nueva.exists() else raiz.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        log.warning("No se pudo reemplazar %s (¿archivo abierto?): %s. Vista nueva en %s", raiz, e, nueva)
        final = nueva
    return ResumenVistas(final, archivos, enlaces, copias, omitidos)


# ---------------------------------------------------------------------- índice Excel
def generar_indice(settings: Settings, db: BaseDatos, destino: Path | None = None) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    destino = destino or settings.datos / "indice_expedientes.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "Expedientes"
    cab_exp = ["Portal", "Número", "Título", "Dependencia", "Estado", "Unidad", "Especialidad",
               "Tipo procedimiento", "Fecha publicación", "Fecha límite", "Estado expediente",
               "Docs esperados", "Docs obtenidos", "Docs con error", "Cambio detectado", "Última revisión",
               "Carpeta", "URL oficial"]
    ws.append(cab_exp)
    wd = wb.create_sheet("Documentos")
    cab_doc = ["Portal", "Número", "Grupo", "Tipo documento", "Nombre", "Ruta en ZIP", "Fecha publicación",
               "Estado", "Versión", "Bytes", "SHA-256", "Advertencias", "Error"]
    wd.append(cab_doc)

    resaltar = {
        "COMPLETO": "C6EFCE", "VERIFICADO_SIN_CONTEO": "FFEB9C", "PARCIAL": "FFC7CE", "FALLIDO": "FFC7CE",
        "ESPERANDO_OPERADOR": "FFEB9C", "CONTEO_NO_COINCIDE": "FFC7CE", "SIN_DOCUMENTOS": "FFC7CE",
    }
    errores_por_op: dict[int, int] = defaultdict(int)
    for op in db.oportunidades():
        docs = db.documentos(op["id"])
        for d in docs:
            if d["estado"] == "ERROR":
                errores_por_op[op["id"]] += 1
            wd.append([op["portal"], op["numero"], d["grupo"], d["tipo_documento"], d["nombre"], d["ruta_en_zip"],
                       d["fecha_publicacion"], d["estado"], d["version"], d["blob_bytes"], d["sha256"],
                       ", ".join(json.loads(d["advertencias"])) if d["advertencias"] else None, d["error"]])
        meta = json.loads(op["metadatos"] or "{}")
        carpeta = settings.datos / "vistas" / carpeta_expediente(settings, op)
        ws.append([op["portal"], op["numero"], op["titulo"], op["dependencia"], op["estado"], op["unidad"],
                   op["especialidad"], op["tipo_procedimiento"], op["fecha_publicacion"], op["fecha_limite"],
                   op["estado_expediente"], op["docs_esperados"], op["docs_obtenidos"],
                   errores_por_op[op["id"]] or None, op["cambio_detectado"], op["ultima_revision"],
                   str(carpeta), meta.get("url_oficial") or op["url"]])
        fila = ws.max_row
        color = resaltar.get(op["estado_expediente"])
        if color:
            ws.cell(fila, 11).fill = PatternFill("solid", fgColor=color)
        if settings.vistas.modo != "ninguna":
            ws.cell(fila, 17).hyperlink = carpeta.as_uri()
        url = meta.get("url_oficial") or op["url"]
        if url:
            ws.cell(fila, 18).hyperlink = url

    for hoja, anchos in ((ws, [11, 30, 50, 35, 8, 18, 18, 18, 14, 18, 22, 9, 9, 9, 20, 20, 40, 50]),
                         (wd, [11, 30, 22, 18, 45, 35, 14, 16, 8, 12, 20, 30, 40])):
        for i, ancho in enumerate(anchos, start=1):
            hoja.column_dimensions[get_column_letter(i)].width = ancho
        for c in hoja[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="1F3864")
            c.alignment = Alignment(vertical="center", wrap_text=True)
        hoja.freeze_panes = "C2"
        hoja.auto_filter.ref = hoja.dimensions

    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_name(f"~{destino.stem}.tmp.xlsx")
    wb.save(tmp)
    try:
        os.replace(tmp, destino)
    except PermissionError:
        alterno = destino.with_name(f"{destino.stem}_{datetime.now():%Y%m%d_%H%M%S}{destino.suffix}")
        os.replace(tmp, alterno)
        log.warning("El índice está abierto en Excel; se guardó como %s", alterno)
        return alterno
    return destino
