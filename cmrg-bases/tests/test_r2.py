"""Copia en R2: contra un servidor S3 mínimo local, con boto3 de verdad."""
from __future__ import annotations

import base64
import gzip
import hashlib
import sys
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

import pytest

from cmrg_bases import autopiloto as ap
from cmrg_bases import r2
from cmrg_bases.db import BaseDatos, ahora
from cmrg_bases.errores import ErrorBases, ErrorConfiguracion

CUENTA = "a" * 32


class Manejador(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def _r(self, codigo, cuerpo=b"", **cab):
        self.send_response(codigo)
        for k, v in cab.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def _error(self, codigo, nombre):
        self._r(codigo, f"<Error><Code>{nombre}</Code><Message>x</Message></Error>".encode())

    def do_PUT(self):
        s, clave = self.server, unquote(urlparse(self.path).path).split("/", 2)[2]
        if self.headers.get("Expect"):
            pass  # http.server ya respondió 100
        datos = self.rfile.read(int(self.headers["Content-Length"]))
        s.puts.append(clave)
        if s.negar:
            return self._error(403, "AccessDenied")
        if clave in s.dañar:
            datos = datos[:-1] + b"?"
        md5 = hashlib.md5(datos)
        if base64.b64encode(md5.digest()).decode() != self.headers.get("Content-MD5"):
            return self._error(400, "BadDigest")
        s.objetos[clave] = datos
        self._r(200, ETag=f'"{md5.hexdigest()}"')

    def do_DELETE(self):
        self.server.objetos.pop(unquote(urlparse(self.path).path).split("/", 2)[2], None)
        self._r(204)

    def do_GET(self):  # list-objects-v2 en páginas de 2
        s, q = self.server, parse_qs(urlparse(self.path).query)
        if s.negar:
            return self._error(403, "AccessDenied")
        claves = sorted(k for k in s.objetos if k.startswith(q.get("prefix", [""])[0]))
        i = int(q.get("continuation-token", ["0"])[0])
        cuerpo = "".join(f"<Contents><Key>{k}</Key><Size>{len(s.objetos[k])}</Size></Contents>" for k in claves[i:i + 2])
        mas = i + 2 < len(claves)
        sig = f"<NextContinuationToken>{i + 2}</NextContinuationToken>" if mas else ""
        self._r(200, f"<ListBucketResult><IsTruncated>{str(mas).lower()}</IsTruncated>{sig}{cuerpo}</ListBucketResult>".encode())


@pytest.fixture
def nube(monkeypatch):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Manejador)
    srv.objetos, srv.puts, srv.dañar, srv.negar = {}, [], set(), False
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    real = r2.crear_cliente
    monkeypatch.setattr(r2, "crear_cliente",
                        lambda ll: real({**ll, "extremo": f"http://127.0.0.1:{srv.server_port}"}))
    yield srv
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def listo(settings, nube):
    db = BaseDatos(settings.db_path)
    claves = []
    for i in range(5):
        datos = f"archivo {i}".encode() * 1000
        sha = hashlib.sha256(datos).hexdigest()
        ruta = settings.datos / "blobs" / sha[:2] / f"{sha}.pdf"
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_bytes(datos)
        db.cx.execute("INSERT INTO blob VALUES (?,?,?,?,?,?)", (sha, len(datos), "pdf", "application/pdf", str(ruta), ahora()))
        claves.append(f"blobs/{sha[:2]}/{sha}.pdf")
    r2.configurar(settings, CUENTA, "cmrg-bases", "ID-LLAVE", "SECRETO-LLAVE")
    nube.puts.clear()
    return settings, claves


def test_sube_todo_una_vez_y_respalda(listo, nube):
    s, claves = listo
    res = r2.subir(s)
    assert res.completo and (res.subidos, res.en_r2, res.respaldos) == (5, 5, 1)
    assert set(claves) <= set(nube.objetos)
    respaldo = next(k for k in nube.objetos if k.startswith("respaldos/"))
    assert gzip.decompress(nube.objetos[respaldo]).startswith(b"SQLite format 3")
    nube.puts.clear()
    otra = r2.subir(s)
    assert otra.completo and otra.subidos == 0 and not [k for k in nube.puts if k.startswith("blobs/")]


def test_reanuda_y_repone_lo_incompleto(listo, nube):
    s, claves = listo
    r2.subir(s)
    del nube.objetos[claves[0]]
    nube.objetos[claves[1]] = b"corto"
    res = r2.subir(s)
    assert res.subidos == 2 and res.completo


def test_dañado_en_camino_o_en_la_pc_no_cuenta(listo, nube):
    s, claves = listo
    nube.dañar.add(claves[0])
    local = s.datos / claves[1]
    local.write_bytes(b"x" * local.stat().st_size)  # mismo tamaño, otro contenido
    (s.datos / claves[2]).unlink()
    res = r2.subir(s)
    assert not res.completo and res.en_r2 == 2 and len(res.errores) == 3
    assert not {claves[0], claves[1], claves[2]} & set(nube.objetos)


def test_llaves_cifradas_y_solo_si_sirven(settings, nube):
    nube.negar = True
    with pytest.raises(ErrorBases, match="rechazó las llaves"):
        r2.configurar(settings, CUENTA, "cmrg-bases", "ID", "SECRETO-LLAVE")
    assert not r2.ruta_llaves(settings).exists()
    nube.negar = False
    r2.configurar(settings, CUENTA, "cmrg-bases", "ID-LLAVE", "SECRETO-LLAVE")
    assert not nube.objetos  # la prueba no deja basura
    if sys.platform == "win32":
        assert "LLAVE" not in r2.ruta_llaves(settings).read_text(encoding="utf-8")
    assert r2.leer_llaves(settings)["secreto"] == "SECRETO-LLAVE"


def test_extremo():
    esperado = f"https://{CUENTA}.r2.cloudflarestorage.com"
    assert r2.extremo(CUENTA) == r2.extremo(f" {esperado}/cmrg-bases ") == esperado
    for malo in ("https://malo.test", f"http://{CUENTA}.r2.cloudflarestorage.com", "abc",
                 f"https://{CUENTA}.r2.cloudflarestorage.com.malo.test"):
        with pytest.raises(ErrorConfiguracion):
            r2.extremo(malo)


def test_se_acaba_el_tiempo(listo):
    s, _ = listo
    res = r2.subir(s, hasta=datetime(2020, 1, 1, tzinfo=timezone.utc))
    assert res.cortado and res.subidos == 0 and not res.completo


def test_autopiloto_informa(listo, nube, settings):
    s, _ = listo
    inf, limite = ap.Informe(), datetime(2999, 1, 1, tzinfo=timezone.utc)
    ap._copiar_a_r2(s, inf, limite)
    assert "5 de 5" in inf.notas[0] and not inf.errores
    nube.negar = True
    ap._copiar_a_r2(s, inf, limite)
    assert "rechazó las llaves" in inf.errores[0] and "SECRETO" not in inf.texto()
    r2.ruta_llaves(s).unlink()
    ap._copiar_a_r2(s, inf, limite)
    assert "sin configurar" in inf.notas[-1]
