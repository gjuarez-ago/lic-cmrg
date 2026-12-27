"""Copia en Google Drive de las licitaciones que interesan, para leerlas ahí o con Claude.

    Licitaciones CMRG - sincronizadas/
      [NUMERO] título - cierra AAAA-MM-DD/
        00 Ficha.txt            datos, requisitos con cita y lista de documentos
        Documentos/             los originales, con los ZIP ya abiertos
        Texto/                  el texto de cada documento por páginas, en partes que Claude alcanza a leer

Va en un solo sentido, de esta PC a Drive, y nunca borra. El permiso (drive.file) solo alcanza a los
archivos que crea este programa. Lo que ya está se reconoce por una marca invisible en cada archivo
(appProperties), así que se puede cortar, reanudar, y renombrar o mover carpetas en Drive.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import re
import secrets
import socket
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qs, urlencode, urlparse

from .config import Settings
from .db import BaseDatos
from .errores import ErrorBases, ErrorConfiguracion
from .motor import CandadoProceso
from .navegador import escribir_estado_sesion, leer_estado_sesion
from .textos import LEGIBLES, NoLegible, Texto, leer
from .validacion import nombre_seguro

log = logging.getLogger("cmrg_bases.drive")

AUTORIZAR = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/drive/v3"
SUBIDA = "https://www.googleapis.com/upload/drive/v3"
PERMISO = "https://www.googleapis.com/auth/drive.file"
CARPETA = "application/vnd.google-apps.folder"

RAIZ = "Licitaciones CMRG - sincronizadas"
INTERESAN = ("EN_ANALISIS", "PARTICIPAMOS")
PARTE = 60_000          # letras por archivo de texto
INTENTOS = 5
FALLOS_MAX = 5          # con tantos fallos el problema es general: no se insiste
REINTENTAR = (429, 500, 502, 503, 504)
RETIRADO = "[RETIRADO] "
LIMITES = ("rateLimitExceeded", "userRateLimitExceeded")


class ErrorDrive(ErrorBases):
    codigo = "DRIVE"


# ---------------------------------------------------------------------- autorización
def ruta_llaves(settings: Settings) -> Path:
    return settings.datos / "credenciales" / "drive.json"


def leer_cliente(ruta: Path) -> dict:
    try:
        d = json.loads(ruta.read_text(encoding="utf-8"))["installed"]
        return {"id": d["client_id"], "secreto": d["client_secret"]}
    except OSError:
        raise ErrorConfiguracion("No se pudo abrir ese archivo.") from None
    except (ValueError, KeyError, TypeError):
        raise ErrorConfiguracion("Ese archivo no es de un cliente OAuth de tipo \"App de escritorio\".") from None


def _http():
    import urllib3

    return urllib3.PoolManager(timeout=urllib3.Timeout(connect=15, read=180), retries=False)


def _pedir_token(http, datos: dict) -> dict:
    import urllib3

    try:
        r = http.request("POST", TOKEN, body=urlencode(datos).encode(),
                         headers={"Content-Type": "application/x-www-form-urlencoded"})
    except urllib3.exceptions.HTTPError:
        raise ErrorDrive("no hay conexión con Google") from None
    try:
        d = json.loads(r.data)
    except ValueError:
        d = {}
    if r.status == 200 and d.get("access_token"):
        return d
    if d.get("error") == "invalid_grant":
        raise ErrorConfiguracion("Google ya no acepta la autorización. Abre otra vez scripts\\configurar_drive.cmd.")
    raise ErrorDrive(f"Google no dio acceso ({d.get('error') or r.status})")


def autorizar(cliente: dict, abrir, minutos: int = 10) -> str:
    """Abre el permiso de Google en el navegador y devuelve el refresh token (OAuth con PKCE)."""
    estado, verificador = secrets.token_urlsafe(24), secrets.token_urlsafe(64)
    respuesta: dict = {}

    class Vuelta(BaseHTTPRequestHandler):
        def log_message(self, *_):  # la dirección trae el código: no se registra
            pass

        def do_GET(self):
            q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
            valida = secrets.compare_digest(q.get("state", "").encode(), estado.encode())
            if valida:
                respuesta.update(q)
            texto = ("Listo. Ya puedes cerrar esta pestaña y volver a la ventana negra." if valida and "code" in q
                     else "No se autorizó.")
            cuerpo = f"<!doctype html><meta charset=utf-8><p>{texto}</p>".encode()
            self.send_response(200 if valida else 400)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(cuerpo)))
            self.end_headers()
            self.wfile.write(cuerpo)

    with HTTPServer(("127.0.0.1", 0), Vuelta) as srv:
        srv.timeout = 1
        destino = f"http://127.0.0.1:{srv.server_port}"
        reto = base64.urlsafe_b64encode(hashlib.sha256(verificador.encode()).digest()).rstrip(b"=").decode()
        abrir(f"{AUTORIZAR}?" + urlencode({
            "client_id": cliente["id"], "redirect_uri": destino, "response_type": "code", "scope": PERMISO,
            "state": estado, "code_challenge": reto, "code_challenge_method": "S256",
            "access_type": "offline", "prompt": "consent"}))
        fin = time.monotonic() + minutos * 60
        while not respuesta and time.monotonic() < fin:
            srv.handle_request()
    if "code" not in respuesta:
        raise ErrorConfiguracion("No se autorizó el acceso. No se guardó nada.")
    d = _pedir_token(_http(), {"grant_type": "authorization_code", "code": respuesta["code"], "redirect_uri": destino,
                               "client_id": cliente["id"], "client_secret": cliente["secreto"],
                               "code_verifier": verificador})
    if PERMISO not in d.get("scope", "").split() or not d.get("refresh_token"):
        raise ErrorConfiguracion("Google no dio el permiso para crear archivos. No se guardó nada.")
    return d["refresh_token"]


def configurar(settings: Settings, archivo: Path, abrir) -> str:
    """Autoriza, comprueba la cuenta y guarda cifrado. Devuelve el correo de la cuenta."""
    llaves = {**leer_cliente(archivo), "equipo": socket.gethostname(),
              "guardado": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    llaves["refresco"] = autorizar(llaves, abrir)
    correo = Drive(llaves).cuenta()["user"]["emailAddress"]
    escribir_estado_sesion(ruta_llaves(settings), llaves)
    return correo


# ---------------------------------------------------------------------- API
class Drive:
    def __init__(self, llaves: dict):
        self.llaves, self.http = llaves, _http()
        self._token, self._vence = "", 0.0

    def _cabeceras(self) -> dict:
        if time.monotonic() >= self._vence:
            d = _pedir_token(self.http, {"grant_type": "refresh_token", "refresh_token": self.llaves["refresco"],
                                         "client_id": self.llaves["id"], "client_secret": self.llaves["secreto"]})
            self._token, self._vence = d["access_token"], time.monotonic() + int(d.get("expires_in", 3600)) - 120
        return {"Authorization": f"Bearer {self._token}"}

    def _pedir(self, metodo: str, url: str, cuerpo: dict | None = None, **cab):
        import urllib3

        motivo = ""
        for n in range(INTENTOS):
            if n:
                time.sleep(min(30, 2 ** n) * (0.5 + secrets.randbelow(100) / 200))
            try:
                r = self.http.request(metodo, url, body=None if cuerpo is None else json.dumps(cuerpo).encode(),
                                      headers={**self._cabeceras(), "Content-Type": "application/json", **cab})
            except urllib3.exceptions.HTTPError:
                motivo = "se cortó la conexión con Google"
                continue
            if r.status < 300:
                return r
            motivo = self._motivo(r)
            if r.status == 401:
                self._vence = 0.0
            elif r.status not in REINTENTAR and motivo not in LIMITES:
                break
        raise ErrorDrive({"storageQuotaExceeded": "no queda espacio en Drive",
                          "accessNotConfigured": "falta activar Google Drive API en el proyecto de Google Cloud",
                          }.get(motivo, motivo))

    @staticmethod
    def _motivo(r) -> str:
        try:
            return json.loads(r.data)["error"]["errors"][0]["reason"]
        except (ValueError, KeyError, IndexError, TypeError):
            return f"Google respondió {r.status}"

    def cuenta(self) -> dict:
        return json.loads(self._pedir("GET", f"{API}/about?fields=user(emailAddress),storageQuota").data)

    def listar(self) -> list[dict]:
        """Todo lo que ha creado este programa y no está en la papelera."""
        salida, pagina = [], None
        while True:
            q = {"q": "trashed = false and appProperties has { key='cmrg' and value='1' }", "pageSize": 1000,
                 "orderBy": "createdTime", "fields": "nextPageToken,files(id,name,appProperties)"}
            d = json.loads(self._pedir("GET", f"{API}/files?" + urlencode({**q, **({"pageToken": pagina} if pagina else {})})).data)
            salida += d.get("files", [])
            pagina = d.get("nextPageToken")
            if not pagina:
                return salida

    def carpeta(self, nombre: str, clave: str, padre: str | None) -> str:
        return json.loads(self._pedir("POST", f"{API}/files?fields=id", {
            "name": nombre, "mimeType": CARPETA, "appProperties": {"cmrg": "1", "clave": clave},
            **({"parents": [padre]} if padre else {})}).data)["id"]

    def renombrar(self, id_: str, nombre: str) -> None:
        self._pedir("PATCH", f"{API}/files/{id_}?fields=id", {"name": nombre})

    def subir(self, abrir, tamaño: int, md5: str, nombre: str, mime: str, props: dict, padre: str,
              id_: str | None = None) -> None:
        """Crea el archivo, o reemplaza su contenido (Drive guarda la versión anterior)."""
        import urllib3

        meta = {"name": nombre, "appProperties": props} | ({} if id_ else {"parents": [padre], "mimeType": mime})
        url = f"{SUBIDA}/files{f'/{id_}' if id_ else ''}?uploadType=resumable&fields=id,md5Checksum"
        for n in range(3):
            r = self._pedir("PATCH" if id_ else "POST", url, meta,
                            **{"X-Upload-Content-Type": mime, "X-Upload-Content-Length": str(tamaño)})
            try:
                with abrir() as f:
                    r = self.http.request("PUT", r.headers["Location"], body=f, headers={
                        "Content-Type": mime, "Content-Length": str(tamaño)})
            except urllib3.exceptions.HTTPError:
                motivo = "se cortó la subida"
            else:
                if r.status < 300:
                    if json.loads(r.data).get("md5Checksum") != md5:
                        raise ErrorDrive("Drive guardó algo distinto a lo enviado")
                    return
                motivo = self._motivo(r)
                if r.status not in REINTENTAR:
                    break
            time.sleep(2 ** n)
        raise ErrorDrive("no queda espacio en Drive" if motivo == "storageQuotaExceeded" else motivo)


# ---------------------------------------------------------------------- qué se sube
@dataclass
class ResumenDrive:
    licitaciones: int = 0
    subidos: int = 0
    bytes: int = 0
    iguales: int = 0
    errores: list[str] = field(default_factory=list)
    cortado: bool = False

    def texto(self) -> str:
        if not self.licitaciones and not self.errores:
            return "Copia en Drive: ninguna licitación vigente marcada \"En análisis\" o \"Participamos\" en el visor"
        t = (f"Copia en Drive: {self.licitaciones} licitación(es); {self.subidos} archivos subidos ahora "
             f"({self.bytes / 1e6:.0f} MB), {self.iguales} sin cambios")
        return t + ("; se acabó el tiempo, sigue en la próxima pasada" if self.cortado else "")


def elegidas(settings: Settings, db: BaseDatos) -> list[tuple[dict, str, datetime | None]]:
    """Las vigentes que una persona marcó en el visor, primero la que cierra antes."""
    from .fechas import limite_de

    ruta = settings.datos / "visor_decisiones.db"
    if not ruta.exists():
        return []
    cx = sqlite3.connect(f"{ruta.as_uri()}?mode=ro", uri=True, timeout=30)
    try:
        marcadas = {(p, n): e for p, n, e in cx.execute("SELECT portal, numero, estado FROM decision")}
    finally:
        cx.close()
    ahora, salida = datetime.now(timezone.utc), []
    for op in map(dict, db.oportunidades()):
        decision, limite = marcadas.get((op["portal"], op["numero"])), limite_de(op)
        if decision in INTERESAN and not (limite and limite < ahora):
            salida.append((op, decision, limite))
    return sorted(salida, key=lambda x: (x[2] is None, x[2] or ahora))


def partes(t: Texto) -> list[str]:
    """Corta entre páginas; una página enorme (o un Word, que no tiene páginas) se corta donde toque."""
    trozos = []
    for i, p in enumerate(t.paginas, 1):
        cab = f"[Página {i}]\n" if t.con_paginas else ""
        trozos += [cab + p[a:a + PARTE] for a in range(0, len(p), PARTE)] or [cab + "(sin texto)"]
    salida = [""]
    for x in trozos:
        if salida[-1] and len(salida[-1]) + len(x) > PARTE:
            salida.append("")
        salida[-1] += x + "\n\n"
    return salida


def _nombres(docs: list[dict]) -> None:
    """Un nombre distinto por documento, el mismo en cada pasada."""
    usados = set()
    for d in docs:
        nombre = nombre_seguro(d["nombre"])
        if not PurePosixPath(nombre).suffix:
            nombre = f"{nombre}.{d['tipo']}"
        ruta, n = PurePosixPath(nombre), 2
        while nombre.lower() in usados:
            nombre, n = f"{ruta.stem} ({n}){ruta.suffix}", n + 1
        usados.add(nombre.lower())
        d["archivo"] = nombre


def ficha(op: dict, decision: str, limite: datetime | None, requisitos: dict | None, docs: list[dict],
          sin_texto: list[str]) -> str:
    from .fechas import aviso_hora

    meta = json.loads(op["metadatos"] or "{}")
    lineas = [f"LICITACIÓN {op['numero']}", op["titulo"] or "", ""]
    for nombre, valor in (("Portal", op["portal"]), ("Dependencia", op["dependencia"]), ("Estado", op["estado"]),
                          ("Tipo", op["tipo_procedimiento"]), ("Publicada", op["fecha_publicacion"]),
                          ("Fecha límite", f"{limite:%d/%m/%Y %H:%M} (centro de México). {aviso_hora(op) or 'Confirma la hora en las bases.'}" if limite else "no detectada"),
                          ("Decisión en el visor", decision.replace("_", " ").capitalize()),
                          ("Página oficial", meta.get("url_oficial") or op["url"])):
        if valor:
            lineas.append(f"{nombre}: {valor}")
    lineas += ["", "REQUISITOS (lectura automática: confirma siempre en el documento citado)"]
    for i in (requisitos or {}).get("items", []):
        if not i["encontrado"]:
            lineas.append(f"- {i['nombre']}: no encontrado; puede estar en las bases con otras palabras")
            continue
        lineas.append(f"- {i['nombre']}: {i['valor'] or 'sí se menciona'}")
        for c in i["citas"]:
            pagina = f", página {c['pagina']}" if c.get("pagina") else ""
            lineas.append(f"    \"{c['texto']}\" ({c['documento']}{pagina})")
    if not (requisitos or {}).get("items"):
        lineas.append("- Todavía no hay lectura de requisitos.")
    lineas += ["", f"DOCUMENTOS ({len(docs)})"] + [f"- {d['archivo']}" for d in docs]
    if sin_texto:
        lineas += ["", "SIN TEXTO COMPLETO EN LA CARPETA TEXTO (hay que abrir el original)"] + [f"- {x}" for x in sin_texto]
    return "\n".join(lineas) + "\n"


# ---------------------------------------------------------------------- sincronización
class _Parar(Exception):
    pass


class _Sincronizador:
    def __init__(self, settings: Settings, db: BaseDatos, drive: Drive, hasta: datetime | None, avance):
        self.settings, self.db, self.drive, self.hasta, self.avance = settings, db, drive, hasta, avance
        self.res = ResumenDrive()
        self.hay: dict[str, dict] = {}
        for f in drive.listar():
            self.hay.setdefault(f["appProperties"].get("clave", ""), f)

    def carpeta(self, clave: str, nombre: str, padre: str | None, renombrar: bool = False) -> str:
        f = self.hay.get(clave)
        if not f:
            f = self.hay[clave] = {"id": self.drive.carpeta(nombre, clave, padre), "name": nombre}
        elif renombrar and f["name"] != nombre:
            self.drive.renombrar(f["id"], nombre)
            f["name"] = nombre
        return f["id"]

    def poner(self, clave: str, padre: str, nombre: str, mime: str, sha: str, abrir, tamaño: int, md5=None) -> None:
        if self.hasta and datetime.now(timezone.utc) >= self.hasta:
            self.res.cortado = True
            raise _Parar
        f = self.hay.get(clave)
        if f and f["appProperties"].get("sha") == sha:
            if f["name"].startswith(RETIRADO):  # lo volvieron a publicar
                self.drive.renombrar(f["id"], nombre)
            self.res.iguales += 1
            return
        try:
            self.drive.subir(abrir, tamaño, md5() if md5 else hashlib.md5(abrir().read(), usedforsecurity=False).hexdigest(),
                             nombre, mime, {"cmrg": "1", "clave": clave, "sha": sha}, padre, f["id"] if f else None)
        except (ErrorDrive, OSError) as e:
            motivo = "no está en esta PC" if isinstance(e, FileNotFoundError) else str(e)
            log.warning("Drive: %s: %s", nombre, motivo)
            self.res.errores.append(f"{nombre}: {motivo}")
            if len(self.res.errores) >= FALLOS_MAX:
                self.res.errores.append(f"Se detuvo tras {FALLOS_MAX} fallos; lo que falta se reintenta en la próxima pasada.")
                raise _Parar from None
            return
        self.res.subidos += 1
        self.res.bytes += tamaño
        if self.avance:
            self.avance(nombre, self.res)

    def poner_texto(self, clave: str, padre: str, nombre: str, texto: str) -> None:
        datos = texto.encode("utf-8")
        self.poner(clave, padre, nombre, "text/plain", hashlib.sha256(datos).hexdigest(), lambda: io.BytesIO(datos), len(datos))

    def original(self, d: dict, clave: str, padre: str) -> None:
        ruta = Path(d["ruta"])

        def md5() -> str:
            sha, m = hashlib.sha256(), hashlib.md5(usedforsecurity=False)
            with open(ruta, "rb") as f:
                while trozo := f.read(1 << 20):
                    sha.update(trozo)
                    m.update(trozo)
            if sha.hexdigest() != d["sha256"]:
                raise ErrorDrive("el archivo de esta PC está dañado (SHA-256 distinto); no se subió")
            return m.hexdigest()

        self.poner(clave, padre, d["archivo"], d["mime"] or "application/octet-stream", d["sha256"],
                   lambda: open(ruta, "rb"), d["bytes"], md5)

    def licitacion(self, op: dict, decision: str, limite: datetime | None, raiz: str) -> None:
        # Por número de documento y no por nombre: una versión nueva reemplaza a la anterior.
        docs = [dict(f) for f in self.db.cx.execute(
            """SELECT d.id, d.nombre, b.sha256, b.tipo, b.mime, b.bytes, b.ruta
               FROM documento d JOIN blob b ON b.sha256 = d.sha256
               WHERE d.oportunidad_id = ? AND d.estado = 'VERIFICADO' ORDER BY d.id""", (op["id"],))
                if not (f["tipo"] == "zip" and self.db.tiene_hijos(f["id"])) and not f["nombre"].startswith("~$")]
        vistos: set[str] = set()
        docs = [d for d in docs if not (d["sha256"] in vistos or vistos.add(d["sha256"]))]
        _nombres(docs)
        clave = f"op{op['id']}"
        cierra = f" - cierra {limite:%Y-%m-%d}" if limite else ""
        casa = self.carpeta(clave, f"[{op['numero']}] {nombre_seguro(op['titulo'] or 'sin título', 70)}{cierra}", raiz, True)
        originales = self.carpeta(f"{clave}/docs", "Documentos", casa)
        for d in docs:
            self.original(d, f"d{d['id']}", originales)
        textos, sin_texto = self.carpeta(f"{clave}/txt", "Texto", casa), []
        for d in docs:
            if self.hasta and datetime.now(timezone.utc) >= self.hasta:  # el OCR puede tardar
                self.res.cortado = True
                raise _Parar
            try:
                if d["tipo"] not in LEGIBLES:
                    raise NoLegible(f"no se leen archivos .{d['tipo']}")
                t = leer(Path(d["ruta"]), d["tipo"], d["sha256"], self.settings.datos / "textos")
            except Exception as e:  # noqa: BLE001 - el original ya está en Drive
                sin_texto.append(f"{d['archivo']}: {e if isinstance(e, NoLegible) else 'no se pudo leer'}")
                continue
            if t.sin_leer:
                sin_texto.append(f"{d['archivo']}: {t.sin_leer} página(s) escaneadas sin leer")
            trozos = partes(t)
            for clave_t, f in self.hay.items():  # la versión anterior tenía más partes
                if clave_t.startswith(f"t{d['id']}/") and int(clave_t.split("/")[1]) > len(trozos):
                    self._retirar(f)
            for i, x in enumerate(trozos, 1):
                de = f" (parte {i} de {len(trozos)})" if len(trozos) > 1 else ""
                aviso = " - leído con OCR, puede traer errores" if t.ocr else ""
                self.poner_texto(f"t{d['id']}/{i}", textos, f"{d['archivo']}{de}.txt", f"{d['archivo']}{de}{aviso}\n\n{x}")
        fila = self.db.cx.execute("SELECT datos FROM requisitos WHERE oportunidad_id = ?", (op["id"],)).fetchone()
        self.poner_texto(f"{clave}/ficha", casa, "00 Ficha.txt",
                         ficha(op, decision, limite, json.loads(fila["datos"]) if fila else None, docs, sin_texto))
        self._apartar(op["id"], {d["id"] for d in docs})

    def _apartar(self, op_id: int, vigentes: set[int]) -> None:
        """Lo que la dependencia retiró no se borra: se marca en el nombre para no analizarlo por error."""
        for (id_,) in self.db.cx.execute("SELECT id FROM documento WHERE oportunidad_id = ?", (op_id,)).fetchall():
            if id_ in vigentes:
                continue
            for clave, f in self.hay.items():
                if clave == f"d{id_}" or clave.startswith(f"t{id_}/"):
                    self._retirar(f)

    def _retirar(self, f: dict) -> None:
        if not f["name"].startswith(RETIRADO):
            self.drive.renombrar(f["id"], RETIRADO + f["name"])


def sincronizar(settings: Settings, db: BaseDatos, hasta: datetime | None = None, avance=None) -> ResumenDrive:
    llaves = leer_estado_sesion(ruta_llaves(settings))
    if not llaves:
        raise ErrorConfiguracion("Google Drive no está configurado en esta PC. Abre scripts\\configurar_drive.cmd.")
    with CandadoProceso(settings.datos / ".drive.lock"):
        lista = elegidas(settings, db)
        if not lista:
            return ResumenDrive()
        s = _Sincronizador(settings, db, Drive(llaves), hasta, avance)
        try:
            raiz = s.carpeta("raiz", RAIZ, None)
            for op, decision, limite in lista:
                try:
                    s.licitacion(op, decision, limite, raiz)
                except ErrorDrive as e:  # carpetas y nombres; los archivos se cuentan en poner()
                    s.res.errores.append(f"{op['numero']}: {e}")
                    continue
                s.res.licitaciones += 1
        except _Parar:
            pass
    log.info("%s; errores: %d", s.res.texto(), len(s.res.errores))
    return s.res
