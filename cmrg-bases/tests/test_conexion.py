"""Conectar un portal: cifrado, detección de entrada y arranque del autopiloto."""
from __future__ import annotations

import asyncio
import json
import sys

import pytest

from cmrg_bases import autopiloto as ap
from cmrg_bases import conexion as cx
from cmrg_bases.config import cargar
from cmrg_bases.db import BaseDatos
from cmrg_bases.errores import ErrorBases
from cmrg_bases.guardia import Guardia
from cmrg_bases.motor import CandadoProceso
from cmrg_bases.navegador import escribir_estado_sesion, leer_estado_sesion

from .conftest import escribir_config

ESTADO = {"storage_state": {"cookies": [{"name": "t", "value": "SECRETO-ñ"}], "origins": []},
          "session_storage": {}, "guardado": "2026-12-25T00:00:00+00:00"}


@pytest.fixture
def s(tmp_path):
    return cargar(escribir_config(tmp_path, {"falso_a": {"sesion_guardada": True}, "falso_b": {}}))


@pytest.fixture
def entrar(monkeypatch):
    respuesta = {"estado": ESTADO}

    async def falso(*_a, **_k):
        return respuesta["estado"]

    monkeypatch.setattr(cx, "_entrar", falso)
    return respuesta


def fase(s):
    return json.loads(s.ruta_sesion("falso_a").with_suffix(".conexion").read_text(encoding="utf-8"))["fase"]


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI es de Windows")
def test_la_sesion_se_guarda_cifrada(tmp_path):
    ruta = tmp_path / "s.json"
    escribir_estado_sesion(ruta, ESTADO)
    crudo = ruta.read_text(encoding="utf-8")
    assert "SECRETO" not in crudo and "cookies" not in crudo
    assert leer_estado_sesion(ruta) == ESTADO
    d = json.loads(crudo)
    d["cifrado"] = "AAAA" + d["cifrado"][4:]
    ruta.write_text(json.dumps(d), encoding="utf-8")
    assert leer_estado_sesion(ruta) is None  # alterada o de otro usuario: no se usa y no truena


def test_sesion_anterior_sin_cifrar_sigue_sirviendo(tmp_path):
    ruta = tmp_path / "s.json"
    ruta.write_text(json.dumps(ESTADO), encoding="utf-8")
    assert leer_estado_sesion(ruta) == ESTADO


def test_conectar_guarda_libera_el_freno_y_lanza(s, entrar, monkeypatch):
    lanzadas = []
    monkeypatch.setattr(cx, "_lanzar_tarea", lambda: lanzadas.append(1))
    guardia = Guardia(BaseDatos(s.db_path), {})
    guardia.db.cx.execute("INSERT INTO freno (portal, hasta, motivo, creado) VALUES ('falso_a', '2999-01-01T00:00:00.000+00:00', 'SESION: x', '2026-01-01')")
    guardia.db.cx.commit()
    assert guardia.freno_vigente("falso_a")
    assert cx.conectar(s, s.portal("falso_a"), continuar=True)
    assert lanzadas == [1] and fase(s) == "LISTO"
    assert not Guardia(BaseDatos(s.db_path), {}).freno_vigente("falso_a")
    assert ap._iniciada(s, "falso_a")


def test_cerrar_sin_entrar_no_cambia_nada(s, entrar, monkeypatch):
    monkeypatch.setattr(cx, "_lanzar_tarea", lambda: pytest.fail("no debe lanzar"))
    ruta = s.ruta_sesion("falso_a")
    escribir_estado_sesion(ruta, ESTADO)
    antes = ruta.read_bytes()
    entrar["estado"] = None
    assert not cx.conectar(s, s.portal("falso_a"), continuar=True)
    assert fase(s) == "SIN_SESION" and ruta.read_bytes() == antes and not ap._iniciada(s, "falso_a")


def test_espera_a_la_pasada_en_marcha(s, monkeypatch):
    marca = s.datos / "autopiloto_en_curso.txt"
    marca.parent.mkdir(parents=True, exist_ok=True)
    marca.write_text("x", encoding="utf-8")
    assert not cx.pasada_en_marcha(s)  # marca de una pasada cortada: no se espera
    pasos = []
    candado = CandadoProceso(s.datos / ".autopiloto.lock").__enter__()

    def dormir(_):
        pasos.append(fase(s))
        if len(pasos) == 2:
            candado.__exit__()
            marca.unlink()

    monkeypatch.setattr(cx.time, "sleep", dormir)
    monkeypatch.setattr(cx, "_lanzar_tarea", lambda: pasos.append("LANZADA"))
    cx._continuar(s, s.portal("falso_a"))
    assert pasos == ["ESPERANDO_PASADA"] * 3 + ["LANZADA"]


def test_dos_ventanas_a_la_vez_no(s, entrar):
    with CandadoProceso(s.ruta_sesion("falso_a").with_suffix(".conexion.lock")):
        with pytest.raises(ErrorBases):
            cx.conectar(s, s.portal("falso_a"))


def test_un_fallo_queda_anotado(s, entrar, monkeypatch):
    def falla():
        raise ErrorBases("sin tarea")

    monkeypatch.setattr(cx, "_lanzar_tarea", falla)
    with pytest.raises(ErrorBases):
        cx.conectar(s, s.portal("falso_a"), continuar=True)
    assert fase(s) == "ERROR"


def test_reconoce_si_ya_entro():
    class Texto:
        def __init__(self, n):
            self.n = n

        async def count(self):
            return self.n

    class Pagina:
        def __init__(self, url, n):
            self.url, self.n = url, n

        def get_by_text(self, *_a, **_k):
            return Texto(self.n)

    class P:
        conector = "comprasmx"

    base = "https://comprasmx.buengobierno.gob.mx"
    casos = [(f"{base}/contrataciones/#/", 1, True), (f"{base}/contrataciones/#/", 0, False),
             (f"{base}/auth/realms/x?redirect=/contrataciones/", 1, False), (f"{base}/sitiopublico/#/", 1, False)]
    for url, n, esperado in casos:
        assert asyncio.run(cx.dentro(P, [Pagina(url, n)])) is esperado, url
