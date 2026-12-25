"""Validación de archivos descargados. Nunca ejecuta ni abre documentos: solo inspecciona
bytes. El tipo se decide por contenido (firma mágica), no por la extensión publicada.

Un hash detecta cambios e integridad; no acredita autenticidad ni procedencia.
"""
from __future__ import annotations

import hashlib
import re
import shutil
import stat
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath
from typing import BinaryIO, Callable

from .config import LimitesArchivo
from .errores import ArchivoRechazado, ErrorTransitorio

MIME = {
    "pdf": "application/pdf",
    "zip": "application/zip",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "doc": "application/msword",
    "xls": "application/vnd.ms-excel",
    "ppt": "application/vnd.ms-powerpoint",
    "rar": "application/vnd.rar",
    "7z": "application/x-7z-compressed",
    "png": "image/png",
    "jpg": "image/jpeg",
    "txt": "text/plain",
    "csv": "text/csv",
    "xml": "application/xml",
}

_RESERVADOS_WIN = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


@dataclass
class MiembroZip:
    ruta: str
    bytes: int
    comprimido: int
    cifrado: bool


@dataclass
class InfoArchivo:
    tipo: str
    mime: str
    bytes: int
    sha256: str
    advertencias: list[str] = field(default_factory=list)
    miembros: list[MiembroZip] | None = None

    def a_dict(self) -> dict:
        return asdict(self)


def sha256_stream(stream: BinaryIO) -> str:
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()


def sha256_archivo(path: Path) -> str:
    with Path(path).open("rb") as f:
        return sha256_stream(f)


def _extension(nombre: str | None) -> str:
    if not nombre:
        return ""
    return PurePosixPath(nombre.replace("\\", "/")).suffix.lower().lstrip(".")


def decodificar_nombre_zip(info: zipfile.ZipInfo) -> str:
    """Los ZIP generados en Windows en español suelen traer nombres en CP850 sin la
    bandera UTF-8; zipfile los decodifica como CP437 y quedan acentos rotos."""
    if info.flag_bits & 0x800:
        return info.filename
    try:
        crudo = info.filename.encode("cp437")
    except UnicodeEncodeError:
        return info.filename
    for codec in ("utf-8", "cp850"):
        try:
            return crudo.decode(codec)
        except UnicodeDecodeError:
            continue
    return info.filename


def _tipo_office(zf: zipfile.ZipFile) -> tuple[str | None, list[str]]:
    nombres = zf.namelist()
    if "[Content_Types].xml" not in nombres:
        return None, []
    advert = []
    if any(n.lower().endswith("vbaproject.bin") for n in nombres):
        advert.append("contiene_macros")
    for prefijo, tipo in (("word/", "docx"), ("xl/", "xlsx"), ("ppt/", "pptx")):
        if any(n.startswith(prefijo) for n in nombres):
            return tipo, advert
    return "office_desconocido", advert


def detectar_tipo(path: Path, nombre_publicado: str | None = None) -> tuple[str, list[str]]:
    """Devuelve (tipo, advertencias) según los primeros bytes del archivo."""
    with Path(path).open("rb") as f:
        cabeza = f.read(2048)
    ext = _extension(nombre_publicado)
    inicio = cabeza.lstrip()[:512].lower()

    if cabeza.startswith(b"PK\x03\x04") or cabeza.startswith(b"PK\x05\x06"):
        try:
            with zipfile.ZipFile(path) as zf:
                tipo, adv = _tipo_office(zf)
        except zipfile.BadZipFile:
            raise ArchivoRechazado("Cabecera ZIP con estructura dañada.") from None
        return (tipo, adv) if tipo else ("zip", [])
    if cabeza.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        # Formato binario de Office (OLE). La extensión publicada decide doc/xls/ppt.
        return (ext if ext in ("doc", "xls", "ppt") else "ole"), []
    if cabeza.startswith(b"Rar!\x1a\x07"):
        return "rar", ["no_inspeccionado"]
    if cabeza.startswith(b"7z\xbc\xaf\x27\x1c"):
        return "7z", ["no_inspeccionado"]
    if re.match(rb"AC1\d{3}", cabeza[:6]):
        return "dwg", []  # plano de AutoCAD (firma AC1012 ... AC1032)
    if cabeza.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", []
    if cabeza.startswith(b"\xff\xd8\xff"):
        return "jpg", []
    # Después de las firmas de contenedores: un ZIP o RAR sin comprimir cuyo primer archivo es un
    # PDF también lleva "%PDF-" en los primeros bytes. (Un PDF puede traer basura antes de su firma.)
    if b"%PDF-" in cabeza[:1024]:
        return "pdf", []
    if inicio.startswith(b"<!doctype html") or inicio.startswith(b"<html") or b"<html" in inicio[:256]:
        raise ArchivoRechazado(
            "El portal devolvió una página HTML en lugar del archivo (posible error o sesión expirada)."
        )
    if inicio.startswith(b"<?xml"):
        return "xml", []
    if cabeza and b"\x00" not in cabeza:
        return ("csv" if ext == "csv" else "txt"), []
    return "desconocido", []


def _validar_pdf(path: Path, tam: int) -> list[str]:
    with path.open("rb") as f:
        f.seek(max(0, tam - 8192))
        cola = f.read()
    if b"%%EOF" not in cola:
        # Casi siempre es una descarga cortada: vale la pena reintentar.
        raise ErrorTransitorio("PDF sin marcador de fin (%%EOF): descarga posiblemente incompleta.")
    if b"/Encrypt" in cola:
        return ["pdf_cifrado"]
    return []


def _ruta_insegura(nombre: str) -> bool:
    p = PurePosixPath(nombre.replace("\\", "/"))
    return (
        nombre.startswith(("/", "\\"))
        or bool(re.match(r"^[A-Za-z]:", nombre))
        or ".." in p.parts
        or "\x00" in nombre
    )


def inspeccionar_zip(path: Path, limites: LimitesArchivo) -> tuple[list[MiembroZip], list[str]]:
    """Revisa la estructura sin extraer: rutas, duplicados, enlaces simbólicos, cifrado,
    límites de tamaño, número de miembros y tasa de compresión sospechosa."""
    advert: list[str] = []
    miembros: list[MiembroZip] = []
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as e:
        raise ArchivoRechazado(f"ZIP dañado: {e}") from None
    with zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if not infos:
            raise ArchivoRechazado("El ZIP está vacío.")
        if len(infos) > limites.zip_max_miembros:
            raise ArchivoRechazado(f"El ZIP tiene {len(infos)} archivos; límite {limites.zip_max_miembros}.")
        total = sum(i.file_size for i in infos)
        if total > limites.zip_bytes_max_descomprimido:
            raise ArchivoRechazado("El ZIP excede el límite de tamaño descomprimido.")
        vistos: set[str] = set()
        for info in infos:
            nombre = decodificar_nombre_zip(info)
            if _ruta_insegura(nombre):
                raise ArchivoRechazado(f"Ruta insegura dentro del ZIP: {nombre!r}")
            clave = nombre.replace("\\", "/").lower()  # Windows no distingue mayúsculas
            if clave in vistos:
                raise ArchivoRechazado(f"Ruta duplicada dentro del ZIP: {nombre!r}")
            vistos.add(clave)
            if stat.S_ISLNK(info.external_attr >> 16):
                raise ArchivoRechazado(f"Enlace simbólico dentro del ZIP: {nombre!r}")
            if info.file_size > 1024 * 1024 and info.file_size / max(info.compress_size, 1) > limites.zip_ratio_max:
                raise ArchivoRechazado(f"Compresión sospechosa (posible zip bomb) en {nombre!r}")
            cifrado = bool(info.flag_bits & 0x1)
            if cifrado:
                advert.append(f"miembro_cifrado:{nombre}")
            miembros.append(MiembroZip(nombre, info.file_size, info.compress_size, cifrado))
    return miembros, advert


def validar_archivo(path: Path, limites: LimitesArchivo, nombre_publicado: str | None = None) -> InfoArchivo:
    """Valida un archivo descargado. Lanza ArchivoRechazado si no debe guardarse."""
    path = Path(path)
    tam = path.stat().st_size
    if tam == 0:
        raise ErrorTransitorio("Archivo vacío: la descarga no entregó contenido.")
    if tam > limites.bytes_max_archivo:
        raise ArchivoRechazado(f"El archivo pesa {tam} bytes; límite {limites.bytes_max_archivo}.")
    tipo, advert = detectar_tipo(path, nombre_publicado)
    if tipo not in limites.tipos_permitidos:
        raise ArchivoRechazado(f"Tipo de archivo no permitido o no reconocido: {tipo}")
    miembros = None
    if tipo == "pdf":
        advert += _validar_pdf(path, tam)
    elif tipo == "zip":
        miembros, adv_zip = inspeccionar_zip(path, limites)
        advert += adv_zip
    ext = _extension(nombre_publicado)
    if ext and ext != tipo and not (ext in ("jpeg",) and tipo == "jpg"):
        advert.append(f"extension_publicada_{ext}_contenido_{tipo}")
    return InfoArchivo(
        tipo=tipo, mime=MIME.get(tipo, "application/octet-stream"), bytes=tam,
        sha256=sha256_archivo(path), advertencias=advert, miembros=miembros,
    )


@dataclass
class MiembroExtraido:
    ruta: str               # ruta dentro del ZIP (anidados: "a.zip/b.pdf")
    padre_ruta: str         # "" si es de primer nivel
    info: InfoArchivo | None
    temporal: Path | None   # archivo temporal listo para el almacén; None si hubo error
    error: str | None = None


def extraer_zip(
    path: Path,
    limites: LimitesArchivo,
    nuevo_temporal: Callable[[], Path],
    profundidad: int = 1,
    prefijo: str = "",
) -> list[MiembroExtraido]:
    """Extrae cada miembro a un temporal propio (nunca usa la ruta interna del ZIP en el
    disco) y lo valida. Un miembro malo se reporta sin tirar todo el expediente.
    El CRC se comprueba al leer cada miembro completo."""
    resultado: list[MiembroExtraido] = []
    inspeccionar_zip(path, limites)  # repetir: el archivo pudo cambiar desde la descarga
    with zipfile.ZipFile(path) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            nombre = decodificar_nombre_zip(info)
            ruta = f"{prefijo}{nombre}"
            if info.flag_bits & 0x1:
                resultado.append(MiembroExtraido(ruta, prefijo.rstrip("/"), None, None, "Miembro cifrado: no se puede leer."))
                continue
            tmp = nuevo_temporal()
            try:
                with zf.open(info) as src, tmp.open("wb") as dst:
                    shutil.copyfileobj(src, dst, 1024 * 1024)
                miembro_info = validar_archivo(tmp, limites, nombre)
            except (ArchivoRechazado, ErrorTransitorio, zipfile.BadZipFile, OSError) as e:
                tmp.unlink(missing_ok=True)
                resultado.append(MiembroExtraido(ruta, prefijo.rstrip("/"), None, None, f"{type(e).__name__}: {e}"))
                continue
            resultado.append(MiembroExtraido(ruta, prefijo.rstrip("/"), miembro_info, tmp))
            if miembro_info.tipo == "zip":
                if profundidad < limites.zip_profundidad_max:
                    resultado += extraer_zip(tmp, limites, nuevo_temporal, profundidad + 1, f"{ruta}/")
                else:
                    miembro_info.advertencias.append("zip_anidado_no_extraido")
    return resultado


def nombre_seguro(nombre: str, max_len: int = 120) -> str:
    """Nombre utilizable como archivo o carpeta en Windows."""
    limpio = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", nombre).strip().rstrip(". ")
    limpio = re.sub(r"\s+", " ", limpio)
    if not limpio:
        limpio = "SIN_DATO"
    base = limpio.split(".")[0].lower()
    if base in _RESERVADOS_WIN:
        limpio = f"_{limpio}"
    if len(limpio) > max_len:
        stem, dot, ext = limpio.rpartition(".")
        if dot and 0 < len(ext) <= 5:
            limpio = stem[: max_len - len(ext) - 1].rstrip(". ") + "." + ext
        else:
            limpio = limpio[:max_len].rstrip(". ")
    return limpio
