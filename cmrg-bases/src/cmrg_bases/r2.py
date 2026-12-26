"""Copia del almacén en Cloudflare R2 (API S3). Solo sube: nunca borra nada en R2.

    blobs/ab/abcdef….pdf               misma ruta que en esta PC; cada contenido una sola vez
    respaldos/AAAA-MM-DD/*.db.gz       bases de cmrg-bases y del visor, una copia por día

Lo que falta se decide comparando contra la lista real del bucket, así que se puede cortar y
reanudar. Cada archivo se comprueba tres veces: su SHA-256 antes de subir, el MD5 que revisa R2 al
recibirlo y el tamaño en la lista final. Las llaves van cifradas con Windows, fuera del repositorio.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import logging
import re
import shutil
import socket
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from .config import Settings
from .errores import ErrorBases, ErrorConfiguracion
from .guardia import CDMX
from .motor import CandadoProceso
from .navegador import escribir_estado_sesion, leer_estado_sesion

log = logging.getLogger("cmrg_bases.r2")

EN_PARALELO = 4
FALLOS_MAX = 5  # con tantos fallos el problema es general (red, llaves): no se insiste con miles
BASES = ("cmrg_bases.db", "visor_decisiones.db")
LLAVES_MAL = ("InvalidAccessKeyId", "SignatureDoesNotMatch", "AccessDenied", "Unauthorized", "401", "403")


@dataclass
class ResumenR2:
    total: int = 0
    en_r2: int = 0
    subidos: int = 0
    bytes: int = 0
    respaldos: int = 0
    errores: list[str] = field(default_factory=list)
    cortado: bool = False

    @property
    def completo(self) -> bool:
        return not self.errores and self.en_r2 == self.total

    def texto(self) -> str:
        t = f"Copia en R2: {self.en_r2} de {self.total} archivos; {self.subidos} subidos ahora ({self.bytes / 1e6:.0f} MB)"
        return t + ("; se acabó el tiempo, sigue en la próxima pasada" if self.cortado else "")


# ---------------------------------------------------------------------- llaves
def ruta_llaves(settings: Settings) -> Path:
    return settings.datos / "credenciales" / "r2.json"


def extremo(texto: str) -> str:
    """Acepta el Account ID o la dirección S3 que muestra Cloudflare (con o sin el bucket al final)."""
    texto = texto.strip()
    if re.fullmatch(r"[0-9a-fA-F]{32}", texto):
        return f"https://{texto.lower()}.r2.cloudflarestorage.com"
    u = urlparse(texto)
    if u.scheme == "https" and re.fullmatch(r"[0-9a-f]{32}(\.[a-z]+)?\.r2\.cloudflarestorage\.com", u.netloc.lower()):
        return f"https://{u.netloc.lower()}"
    raise ErrorConfiguracion("No parece un Account ID (32 letras y números) ni la dirección S3 de R2.")


def leer_llaves(settings: Settings) -> dict | None:
    return leer_estado_sesion(ruta_llaves(settings))


def crear_cliente(llaves: dict):
    try:
        import boto3
        from botocore.config import Config
    except ImportError as e:
        raise ErrorConfiguracion("Falta boto3. Ejecuta: python -m pip install -e .") from e
    return boto3.client(
        "s3", endpoint_url=llaves["extremo"], region_name="auto",
        aws_access_key_id=llaves["id"], aws_secret_access_key=llaves["secreto"],
        config=Config(retries={"max_attempts": 5, "mode": "standard"}, connect_timeout=15, read_timeout=120,
                      max_pool_connections=EN_PARALELO, s3={"addressing_style": "path"},
                      request_checksum_calculation="when_required", response_checksum_validation="when_required"))


def explicar(e: Exception) -> str:
    """Mensaje útil y sin datos de la petición."""
    codigo = str((getattr(e, "response", None) or {}).get("Error", {}).get("Code", ""))
    if codigo in LLAVES_MAL:
        return "R2 rechazó las llaves o no tienen permiso de lectura y escritura en ese bucket"
    if codigo in ("NoSuchBucket", "404"):
        return "no existe ese bucket en la cuenta"
    if codigo in ("BadDigest", "InvalidDigest"):
        return "el archivo llegó dañado y R2 lo rechazó"
    return codigo or type(e).__name__


def configurar(settings: Settings, extremo_: str, bucket: str, id_: str, secreto: str, cliente=None) -> None:
    """Prueba las llaves con un archivo propio y solo entonces las guarda."""
    bucket, id_, secreto = bucket.strip(), id_.strip(), secreto.strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", bucket):
        raise ErrorConfiguracion("El nombre del bucket solo lleva minúsculas, números y guiones.")
    if not id_ or not secreto:
        raise ErrorConfiguracion("Faltan las llaves.")
    llaves = {"extremo": extremo(extremo_), "bucket": bucket, "id": id_, "secreto": secreto,
              "equipo": socket.gethostname(), "guardado": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    c = cliente or crear_cliente(llaves)
    try:
        _poner(c, bucket, "prueba-cmrg.txt", b"Prueba de conexion de cmrg-bases.\n")
        c.list_objects_v2(Bucket=bucket, MaxKeys=1)
        c.delete_object(Bucket=bucket, Key="prueba-cmrg.txt")
    except Exception as e:
        raise ErrorBases(f"No se guardó nada: {explicar(e)}.") from None
    escribir_estado_sesion(ruta_llaves(settings), llaves)


# ---------------------------------------------------------------------- subida
def _poner(c, bucket: str, clave: str, cuerpo, md5: bytes | None = None, **extra) -> None:
    md5 = md5 if md5 is not None else hashlib.md5(cuerpo, usedforsecurity=False).digest()
    r = c.put_object(Bucket=bucket, Key=clave, Body=cuerpo, ContentMD5=base64.b64encode(md5).decode("ascii"), **extra)
    if r.get("ETag", "").strip('"') != md5.hex():
        raise ErrorBases("R2 guardó algo distinto a lo enviado")


def listar(c, bucket: str, prefijo: str) -> dict[str, int]:
    tamaños: dict[str, int] = {}
    for pagina in c.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefijo):
        tamaños.update((o["Key"], o["Size"]) for o in pagina.get("Contents", []))
    return tamaños


def _subir_blob(c, bucket: str, ruta: Path, clave: str, blob: dict) -> int:
    sha, md5 = hashlib.sha256(), hashlib.md5(usedforsecurity=False)
    with open(ruta, "rb") as f:
        while trozo := f.read(1 << 20):
            sha.update(trozo)
            md5.update(trozo)
        if sha.hexdigest() != blob["sha256"]:
            raise ErrorBases("el archivo de esta PC está dañado (SHA-256 distinto); no se subió")
        f.seek(0)
        _poner(c, bucket, clave, f, md5.digest(), ContentType=blob["mime"] or "application/octet-stream",
               Metadata={"sha256": blob["sha256"]})
    return blob["bytes"]


def _respaldar_bases(settings: Settings, c, bucket: str) -> int:
    n = 0
    dia = f"{datetime.now(CDMX):%Y-%m-%d}"
    carpeta = settings.datos / "cuarentena"
    carpeta.mkdir(parents=True, exist_ok=True)
    for nombre in BASES:
        origen = settings.datos / nombre
        if not origen.exists():
            continue
        tmp, gz = carpeta / f"r2-{nombre}", carpeta / f"r2-{nombre}.gz"
        try:
            # Copia consistente aunque otro programa esté escribiendo.
            de, a = sqlite3.connect(f"{origen.as_uri()}?mode=ro", uri=True), sqlite3.connect(tmp)
            try:
                de.backup(a)
            finally:
                a.close()
                de.close()
            with open(tmp, "rb") as f, gzip.open(gz, "wb") as g:
                shutil.copyfileobj(f, g)
            _poner(c, bucket, f"respaldos/{dia}/{nombre}.gz", gz.read_bytes(), ContentType="application/gzip")
            n += 1
        finally:
            tmp.unlink(missing_ok=True)
            gz.unlink(missing_ok=True)
    return n


def subir(settings: Settings, hasta: datetime | None = None, cliente=None, avance=None) -> ResumenR2:
    llaves = leer_llaves(settings)
    if not llaves:
        raise ErrorConfiguracion("R2 no está configurado en esta PC. Abre scripts\\configurar_r2.cmd.")
    c, bucket = cliente or crear_cliente(llaves), llaves["bucket"]
    res = ResumenR2()
    with CandadoProceso(settings.datos / ".r2.lock"):
        cx = sqlite3.connect(f"{settings.db_path.as_uri()}?mode=ro", uri=True, timeout=30)
        cx.row_factory = sqlite3.Row
        try:
            blobs = [dict(f) for f in cx.execute("SELECT sha256, bytes, mime, ruta FROM blob ORDER BY creado, sha256")]
        finally:
            cx.close()
        for b in blobs:
            b["clave"] = f"blobs/{b['sha256'][:2]}/{Path(b['ruta']).name}"
        res.total = len(blobs)
        try:
            remotos = listar(c, bucket, "blobs/")
        except Exception as e:
            raise ErrorBases(f"No se pudo leer R2: {explicar(e)}.") from None
        faltan = [b for b in blobs if remotos.get(b["clave"]) != b["bytes"]]
        candado, parar = threading.Lock(), threading.Event()

        def uno(b: dict) -> None:
            if parar.is_set():
                return
            if hasta and datetime.now(timezone.utc) >= hasta:
                res.cortado = True
                return
            try:
                n = _subir_blob(c, bucket, Path(b["ruta"]), b["clave"], b)
            except Exception as e:  # noqa: BLE001 - un archivo con problema no detiene a los demás
                motivo = str(e) if isinstance(e, ErrorBases) else \
                    "no está en esta PC" if isinstance(e, FileNotFoundError) else explicar(e)
                log.warning("R2: %s: %s", b["clave"], motivo)
                with candado:
                    res.errores.append(f"{b['clave']}: {motivo}")
                    if len(res.errores) >= FALLOS_MAX:
                        parar.set()
                return
            with candado:
                res.subidos += 1
                res.bytes += n
                if avance:
                    avance(res.subidos, len(faltan), res.bytes)

        with ThreadPoolExecutor(EN_PARALELO) as grupo:
            list(grupo.map(uno, faltan))
        if parar.is_set():
            res.errores.append(f"Se detuvo tras {FALLOS_MAX} fallos; lo que falta se reintenta en la próxima subida.")
        try:
            res.respaldos = _respaldar_bases(settings, c, bucket)
        except Exception as e:  # noqa: BLE001
            log.exception("No se pudieron respaldar las bases")
            res.errores.append(f"Respaldo de las bases: {explicar(e)}")
        try:
            if res.subidos:
                remotos = listar(c, bucket, "blobs/")
            res.en_r2 = sum(remotos.get(b["clave"]) == b["bytes"] for b in blobs)
        except Exception as e:  # noqa: BLE001
            res.errores.append(f"No se pudo comprobar la lista final: {explicar(e)}")
    log.info("%s; errores: %d", res.texto(), len(res.errores))
    return res
