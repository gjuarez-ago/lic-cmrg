"""Copia en Google Drive: contra un Drive mínimo local (OAuth, listas por páginas y subidas reanudables)."""
from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
import threading
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlparse

import pytest

from cmrg_bases import autopiloto as ap
from cmrg_bases import drive as dr
from cmrg_bases.cli import main
from cmrg_bases.db import BaseDatos
from cmrg_bases.errores import ErrorConfiguracion
from cmrg_bases.navegador import escribir_estado_sesion, leer_estado_sesion
from cmrg_bases.textos import Texto

from .conftest import pdf_bytes, zip_bytes


class Manejador(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def _r(self, codigo, d, **cab):
        cuerpo = json.dumps(d).encode()
        self.send_response(codigo)
        for k, v in cab.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def _todo(self):
        s, u = self.server, urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        datos = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if u.path == "/token":
            f = {k: v[0] for k, v in parse_qs(datos.decode()).items()}
            s.tokens.append(f)
            if s.revocado:
                return self._r(400, {"error": "invalid_grant"})
            return self._r(200, {"access_token": "AT", "expires_in": 3600, "scope": s.permiso,
                                 **({"refresh_token": "RT"} if f["grant_type"] == "authorization_code" else {})})
        if u.path.startswith("/sesion/"):
            meta, id_ = s.sesiones[u.path]
            if s.fallas_put:
                return self._r(s.fallas_put.pop(0), {})
            s.puts.append(meta["name"])
            if id_:
                s.archivos[id_].update(meta, datos=datos)
            else:
                id_ = f"id{len(s.archivos)}"
                s.archivos[id_] = {**meta, "datos": datos}
            md5 = "0" * 32 if s.dañar else hashlib.md5(datos).hexdigest()
            return self._r(200, {"id": id_, "md5Checksum": md5})
        assert self.headers["Authorization"] == "Bearer AT"
        if s.fallas:
            codigo, razon = s.fallas.pop(0)
            return self._r(codigo, {"error": {"errors": [{"reason": razon}]}})
        if u.path == "/about":
            return self._r(200, {"user": {"emailAddress": "a@ejemplo.test"}, "storageQuota": {}})
        if self.command == "GET":  # lista en páginas de 2
            todo = [{"id": k, "name": v["name"], "appProperties": v["appProperties"]} for k, v in s.archivos.items()]
            i = int(q.get("pageToken", 0))
            return self._r(200, {"files": todo[i:i + 2], **({"nextPageToken": str(i + 2)} if i + 2 < len(todo) else {})})
        meta, id_ = json.loads(datos), (u.path.split("/files/") + [None])[1]
        if q.get("uploadType"):
            ruta = f"/sesion/{len(s.sesiones)}"
            s.sesiones[ruta] = (meta, id_)
            return self._r(200, {}, Location=f"http://127.0.0.1:{s.server_port}{ruta}")
        if id_:
            s.archivos[id_].update(meta)
        else:
            id_ = f"id{len(s.archivos)}"
            s.archivos[id_] = meta
        self._r(200, {"id": id_})

    do_GET = do_POST = do_PATCH = do_PUT = _todo


@pytest.fixture
def nube(monkeypatch):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Manejador)
    srv.archivos, srv.sesiones, srv.puts, srv.tokens, srv.fallas, srv.fallas_put = {}, {}, [], [], [], []
    srv.revocado, srv.dañar, srv.permiso = False, False, dr.PERMISO
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    monkeypatch.setattr(dr, "TOKEN", base + "/token")
    monkeypatch.setattr(dr, "API", base)
    monkeypatch.setattr(dr, "SUBIDA", base)
    monkeypatch.setattr(dr.time, "sleep", lambda _: None)
    monkeypatch.setattr(dr, "leer", lambda ruta, *_: Texto([ruta.read_bytes().decode("latin-1")]))
    yield srv
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def db(settings):
    escribir_estado_sesion(dr.ruta_llaves(settings), {"id": "c", "secreto": "s", "refresco": "RT"})
    base = BaseDatos(settings.db_path)
    yield base
    base.cerrar()


def en(dias):
    return f"{datetime.now(ap.CDMX) + timedelta(days=dias):%d/%m/%Y %H:%M} hrs"


def blob(settings, db, datos, tipo="pdf"):
    sha = hashlib.sha256(datos).hexdigest()
    ruta = settings.datos / "blobs" / sha[:2] / f"{sha}.{tipo}"
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_bytes(datos)
    db.registrar_blob(sha, len(datos), tipo, "application/pdf", str(ruta))
    return sha


def alta(settings, db, numero, estado, dias=5, docs=("Bases.pdf",)):
    op = db.asegurar_oportunidad("falso_a", numero, None)
    db.actualizar_oportunidad(op, titulo=f"Obra {numero}", fecha_limite=en(dias))
    for n in docs:
        db.registrar_version(db.asegurar_documento(op, "g", n), blob(settings, db, pdf_bytes(numero + n)))
    cx = sqlite3.connect(settings.datos / "visor_decisiones.db")
    cx.execute("CREATE TABLE IF NOT EXISTS decision(portal, numero, estado)")
    cx.execute("INSERT INTO decision VALUES ('falso_a', ?, ?)", (numero, estado))
    cx.commit()
    cx.close()
    return op


def nombres(nube):
    return sorted(a["name"] for a in nube.archivos.values())


def test_solo_vigentes_marcadas_y_la_segunda_vez_no_sube_nada(settings, db, nube):
    alta(settings, db, "A-1", "EN_ANALISIS")
    alta(settings, db, "A-2", "PARTICIPAMOS", dias=2)
    alta(settings, db, "A-3", "NO_PARTICIPAMOS")
    alta(settings, db, "A-4", "PARTICIPAMOS", dias=-1)
    r = dr.sincronizar(settings, db)
    assert (r.licitaciones, r.subidos, r.errores) == (2, 6, [])
    assert "A-2" in nube.puts[0] or nube.puts[0] == "Bases.pdf"
    juntos = " ".join(nombres(nube))
    assert "[A-1] Obra A-1 - cierra " in juntos and "A-3" not in juntos and "A-4" not in juntos
    ficha = next(a["datos"].decode() for a in nube.archivos.values() if a["name"] == "00 Ficha.txt")
    assert "LICITACIÓN A-2" in ficha and "- Bases.pdf" in ficha
    r = dr.sincronizar(settings, db)
    assert (r.licitaciones, r.subidos, r.iguales) == (2, 0, 6) and len(nube.puts) == 6


def test_zip_abierto_no_se_repite_y_nombres_iguales_se_distinguen(settings, db, nube):
    op = alta(settings, db, "A-1", "EN_ANALISIS", docs=("Bases.pdf",))
    padre = db.asegurar_documento(op, "g", "todo.zip")
    db.registrar_version(padre, blob(settings, db, zip_bytes({"x": b"1"}), "zip"))
    hijo = db.asegurar_documento(op, "g", "Bases.pdf", ruta_en_zip="x/Bases.pdf", padre_id=padre)
    db.registrar_version(hijo, blob(settings, db, pdf_bytes("otra")))
    dr.sincronizar(settings, db)
    assert "Bases.pdf" in nombres(nube) and "Bases (2).pdf" in nombres(nube) and "todo.zip" not in nombres(nube)


def test_version_nueva_reemplaza_y_lo_retirado_se_marca_sin_borrar(settings, db, nube):
    op = alta(settings, db, "A-1", "EN_ANALISIS", docs=("Bases.pdf", "Anexo.pdf"))
    dr.sincronizar(settings, db)
    n = len(nube.archivos)
    bases, anexo = (db.buscar_documento(op, "g", x)["id"] for x in ("Bases.pdf", "Anexo.pdf"))
    db.registrar_version(bases, blob(settings, db, pdf_bytes("version 2")))
    db.marcar_no_publicados(op, {bases})
    dr.sincronizar(settings, db)
    assert len(nube.archivos) == n
    assert b"version 2" in next(a["datos"] for a in nube.archivos.values() if a["name"] == "Bases.pdf")
    assert {"[RETIRADO] Anexo.pdf", "[RETIRADO] Anexo.pdf.txt"} <= set(nombres(nube))
    db.registrar_version(anexo, blob(settings, db, pdf_bytes("A-1Anexo.pdf")))
    dr.sincronizar(settings, db)
    assert not [x for x in nombres(nube) if x.startswith("[RETIRADO]")]


def test_cambio_de_fecha_renombra_la_carpeta(settings, db, nube):
    op = alta(settings, db, "A-1", "EN_ANALISIS")
    dr.sincronizar(settings, db)
    db.actualizar_oportunidad(op, fecha_limite="05/01/2090 10:00 hrs")
    dr.sincronizar(settings, db)
    assert [x for x in nombres(nube) if x.startswith("[A-1]")] == ["[A-1] Obra A-1 - cierra 2090-01-05"]


def test_reintenta_lo_pasajero(settings, db, nube):
    alta(settings, db, "A-1", "EN_ANALISIS")
    nube.fallas = [(403, "userRateLimitExceeded"), (503, "x")]
    nube.fallas_put = [503]
    assert dr.sincronizar(settings, db).errores == []
    assert len(nube.archivos) == 7  # raíz, licitación, 2 carpetas, original, texto y ficha


def test_errores_claros(settings, db, nube):
    alta(settings, db, "A-1", "EN_ANALISIS")
    nube.dañar = True
    assert "distinto a lo enviado" in dr.sincronizar(settings, db).errores[0]
    nube.dañar, nube.fallas = False, [(403, "accessNotConfigured")]
    with pytest.raises(dr.ErrorDrive, match="falta activar"):
        dr.sincronizar(settings, db)
    nube.revocado = True
    with pytest.raises(ErrorConfiguracion, match="ya no acepta"):
        dr.sincronizar(settings, db)


def test_archivo_local_alterado_no_se_sube(settings, db, nube):
    alta(settings, db, "A-1", "EN_ANALISIS")
    next((settings.datos / "blobs").rglob("*.pdf")).write_bytes(b"otra cosa")
    r = dr.sincronizar(settings, db)
    assert "dañado" in r.errores[0] and "Bases.pdf" not in nube.puts


def test_se_corta_por_tiempo_y_reanuda(settings, db, nube):
    alta(settings, db, "A-1", "EN_ANALISIS")
    r = dr.sincronizar(settings, db, datetime.now(timezone.utc))
    assert r.cortado and not nube.puts
    r = dr.sincronizar(settings, db)
    assert r.subidos == 3 and len(nube.archivos) == 7


def test_partes():
    p = dr.partes(Texto(["a" * 40000, "b" * 40000, "c" * 130000]))
    assert all(len(x) <= dr.PARTE + 20 for x in p) and "".join(p).count("c") == 130000
    assert p[0].startswith("[Página 1]") and p[1].startswith("[Página 2]")


def test_autorizar_con_pkce_y_guardar_cifrado(settings, nube, tmp_path):
    archivo = tmp_path / "client_secret.json"
    archivo.write_text(json.dumps({"installed": {"client_id": "cid", "client_secret": "cs"}}), encoding="utf-8")
    reto = {}

    def navegador(url):
        q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
        reto.update(q)

        def ir():
            try:  # una respuesta ajena no se acepta
                urllib.request.urlopen(f"{q['redirect_uri']}/?code=malo&state=x")
            except urllib.error.HTTPError as e:
                assert e.code == 400
            urllib.request.urlopen(f"{q['redirect_uri']}/?" + urlencode({"code": "bueno", "state": q["state"]}))
        threading.Thread(target=ir, daemon=True).start()

    assert dr.configurar(settings, archivo, navegador) == "a@ejemplo.test"
    pedido = nube.tokens[0]
    assert pedido["code"] == "bueno" and reto["scope"] == dr.PERMISO
    assert base64.urlsafe_b64encode(hashlib.sha256(pedido["code_verifier"].encode()).digest()).rstrip(b"=").decode() \
        == reto["code_challenge"]
    ruta = dr.ruta_llaves(settings)
    assert leer_estado_sesion(ruta)["refresco"] == "RT" and '"RT"' not in ruta.read_text(encoding="utf-8")


def test_archivo_de_cliente_equivocado(settings, tmp_path):
    (tmp_path / "x.json").write_text('{"web": {}}', encoding="utf-8")
    with pytest.raises(ErrorConfiguracion, match="App de escritorio"):
        dr.leer_cliente(tmp_path / "x.json")


def test_autopiloto_sin_configurar_no_dice_nada_y_con_fallo_avisa(settings, db, monkeypatch):
    luego = datetime.now(timezone.utc) + timedelta(hours=1)
    monkeypatch.setattr(ap, "_aparte", lambda *a: ap.subprocess.CompletedProcess(a, 1, "  ERROR x: sin espacio\nCopia", ""))
    inf = ap.Informe()
    ap._copiar_a_drive(settings, inf, luego)
    assert inf.errores == ["Copia en Drive: x: sin espacio"]
    dr.ruta_llaves(settings).unlink()
    inf = ap.Informe()
    ap._copiar_a_drive(settings, inf, luego)
    assert not inf.errores and not inf.notas


def test_comando_sin_nada_marcado(settings, db, nube, capsys):
    assert main(["--config", str(settings.base / "settings.yaml"), "drive-subir", "--minutos", "5"]) == 0
    assert "ninguna licitación vigente" in capsys.readouterr().out
